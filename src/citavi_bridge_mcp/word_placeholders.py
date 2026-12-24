"""Read-only Word CitaviPlaceholder inspector & chapter-category delta planner (v0.6.0).

Never mutates Word documents or Citavi projects. Extracts every Citavi placeholder
from body, footnotes, and endnotes with its chapter heading path, reference ID,
Prefix, PageRange, and Suffix, and can compute a category-assignment delta against
the current Citavi category tree.
"""
from __future__ import annotations

import io
from collections import Counter
import re
import xml.etree.ElementTree as ET
import zipfile

from .safety import BridgeError, xml
from .vendor.plan_word_chapters import W, own_nodes, paragraphs, payload_entries, visible_paragraphs_deep, visible_text

_HEADING_STYLE_RE = re.compile(r"^(?:Heading|berschrift|Überschrift)\s*([1-9])$", re.IGNORECASE)


def _extract_page_range(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        for key in ("OriginalString", "Text", "Value"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        start = raw.get("StartPage")
        end = raw.get("EndPage")
        if isinstance(start, dict):
            start = start.get("OriginalString") or start.get("PrettyString") or ""
        if isinstance(end, dict):
            end = end.get("OriginalString") or end.get("PrettyString") or ""
        parts = [str(x).strip() for x in (start, end) if x]
        return "-".join(parts)
    return str(raw).strip()


def _paragraph_visible_text(p: ET.Element, max_chars: int = 300) -> str:
    text = visible_text(p)
    if len(text) > max_chars:
        return text[: max_chars - 3] + "..."
    return text


def _has_citation(nodes) -> bool:
    """Word may split a field code over several runs, so the parts are joined first."""
    return "CitaviPlaceholder" in "".join(
        (n.text or "") + n.get(W + "instr", "") for n in nodes if n.tag in (W + "instrText", W + "fldSimple"))


def _is_body_text(source: ET.Element) -> bool:
    """Value 9 is Word's explicit "body text", 6 to 8 lie below the six chapter levels. The style does not matter then."""
    level = source.find(W + "pPr/" + W + "outlineLvl")
    return level is not None and level.get(W + "val") in ("6", "7", "8", "9")


def _detect_heading_level(p: ET.Element, styles_by_id: dict[str, ET.Element]) -> int | None:
    ppr = p.find(W + "pPr")
    if ppr is not None:
        if _is_body_text(p):
            return None
        ol = ppr.find(W + "outlineLvl")
        if ol is not None:
            val = ol.get(W + "val", "")
            if val.isdigit():
                lvl = int(val) + 1
                if 1 <= lvl <= 6:
                    return lvl
        st = ppr.find(W + "pStyle")
        if st is not None:
            sid = (st.get(W + "val") or "").strip()
            if sid in styles_by_id and _is_body_text(styles_by_id[sid]):
                return None
            m = _HEADING_STYLE_RE.match(sid)
            if m:
                lvl = int(m.group(1))
                return lvl if lvl <= 6 else None
            # Walk style chain for outlineLvl or name
            seen: set[str] = set()
            cur_id = sid
            while cur_id and cur_id not in seen:
                seen.add(cur_id)
                st_el = styles_by_id.get(cur_id)
                if st_el is None or _is_body_text(st_el):
                    break
                name_el = st_el.find(W + "name")
                if name_el is not None:
                    nm = (name_el.get(W + "val") or "").strip()
                    m2 = _HEADING_STYLE_RE.match(nm)
                    if m2:
                        lvl = int(m2.group(1))
                        return lvl if lvl <= 6 else None
                st_ppr = st_el.find(W + "pPr")
                if st_ppr is not None:
                    st_ol = st_ppr.find(W + "outlineLvl")
                    if st_ol is not None:
                        val = st_ol.get(W + "val", "")
                        if val.isdigit():
                            lvl = int(val) + 1
                            if 1 <= lvl <= 6:
                                return lvl
                based = st_el.find(W + "basedOn")
                cur_id = (based.get(W + "val") or "").strip() if based is not None else ""
    return None


def _footnote_numbers(body, settings):
    """Follow anchors, including footnotes without a Citavi field. XML IDs are not page numbers."""
    defaults = settings.find(W + "footnotePr") if settings is not None else None
    result, pending = {}, []
    counter = None

    def finish_section(section):
        nonlocal counter
        props = section.find(W + "footnotePr") if section is not None else None

        def get(key, fallback):
            for source in (props, defaults):
                node = source.find(W + key) if source is not None else None
                if node is not None:
                    return node.get(W + "val", fallback)
            return fallback

        restart = get("numRestart", "continuous")
        start = get("numStart", "1")
        if counter is None or restart == "eachSect":
            counter = int(start) if re.fullmatch(r"[0-9]{1,7}", start) else 1
        reliable = restart in ("continuous", "eachSect") and get("numFmt", "decimal") == "decimal"
        for anchor in pending:
            fid = anchor.get(W + "id", "").strip()
            custom = anchor.get(W + "customMarkFollows", "0") not in ("0", "false", "off")
            if not fid or fid in result or custom:
                result[fid] = None
                continue
            result[fid] = counter if reliable else None
            counter += 1
        pending.clear()

    for paragraph in paragraphs(body):
        pending.extend(n for n in own_nodes(paragraph) if n.tag == W + "footnoteReference")
        section = paragraph.find(W + "pPr/" + W + "sectPr")
        if section is not None:
            finish_section(section)
    finish_section(body.find(W + "sectPr"))
    return result


def extract_word_placeholders_bytes(
    word_bytes: bytes,
    *,
    max_level: int = 3,
    only_with_suffix_or_prefix: bool = False,
) -> dict:
    """Parse a .docx byte buffer read-only and return all Citavi placeholders and outline paths."""
    if type(max_level) is not int or not 1 <= max_level <= 6:
        raise BridgeError("invalid-max-level")
    try:
        with zipfile.ZipFile(io.BytesIO(word_bytes)) as archive:
            entries = archive.infolist()
            if (
                len(entries) > 2000
                or len({e.filename for e in entries}) != len(entries)
                or sum(e.file_size for e in entries) > 512 * 1024 * 1024
                or any(e.file_size > 64 * 1024 * 1024 for e in entries if e.filename.endswith(".xml"))
            ):
                raise BridgeError("word-archive-limits")
            parts: dict[str, ET.Element] = {}
            uncovered_citations: list[dict] = []
            for entry in entries:
                if entry.filename in (
                    "word/document.xml",
                    "word/styles.xml",
                    "word/settings.xml",
                    "word/footnotes.xml",
                    "word/endnotes.xml",
                ):
                    parts[entry.filename] = xml(archive.read(entry), 64 * 1024 * 1024)
                elif (entry.filename.startswith("word/") and entry.filename.endswith(".xml")
                        and _has_citation(xml(archive.read(entry), 64 * 1024 * 1024).iter())):
                    uncovered_citations.append({"location": entry.filename, "note_id": "", "chapter_path": []})
    except BridgeError:
        raise
    except Exception as exc:
        raise BridgeError("invalid-word-archive") from exc

    doc = parts.get("word/document.xml")
    if doc is None:
        raise BridgeError("invalid-word-archive")
    body = doc.find(W + "body")
    if body is None:
        raise BridgeError("invalid-word-archive")

    styles_by_id: dict[str, ET.Element] = {}
    styles_doc = parts.get("word/styles.xml")
    if styles_doc is not None:
        for st in styles_doc.findall(W + "style"):
            sid = st.get(W + "styleId")
            if sid:
                styles_by_id[sid] = st

    numbers = _footnote_numbers(body, parts.get("word/settings.xml"))
    current_headings: list[str] = []
    outline_paths: list[list[str]] = []
    seen_paths: set[tuple[str, ...]] = set()
    footnote_chapters: dict[str, list[str] | None] = {}
    endnote_chapters: dict[str, list[str] | None] = {}
    placeholders: list[dict] = []

    def _record_entries(p: ET.Element, location: str, note_id: str, chapter_path: list[str]) -> None:
        vis = _paragraph_visible_text(p)
        # Paragraphs nested in p are text boxes. Their citations are not evaluated, but must not go unnoticed.
        if any(_has_citation(own_nodes(box)) for box in visible_paragraphs_deep(p) if box is not p):
            uncovered_citations.append({"location": "textbox", "note_id": note_id, "chapter_path": list(chapter_path)})
        try:
            items = list(payload_entries(p))
        except Exception as exc:
            raise BridgeError("malformed-citavi-placeholder") from exc
        for item, cached in items:
            if not isinstance(item, dict):
                raise BridgeError("malformed-citavi-placeholder")
            raw_ref_id = item.get("ReferenceId")
            if raw_ref_id is not None and not isinstance(raw_ref_id, str):
                raise BridgeError("malformed-citavi-placeholder")
            raw_title = cached.get("Title") if isinstance(cached, dict) else None
            if raw_title is not None and not isinstance(raw_title, str):
                raise BridgeError("malformed-citavi-placeholder")
            # The cached title can carry the current ID when ReferenceId is outdated.
            static_ids = cached.get("StaticIds") if isinstance(cached, dict) else None
            if static_ids is not None and not isinstance(static_ids, list):
                raise BridgeError("malformed-citavi-placeholder")
            other_ids = [cached.get("Id"), *(static_ids or [])] if isinstance(cached, dict) else []
            if any(other is not None and not isinstance(other, str) for other in other_ids):
                raise BridgeError("malformed-citavi-placeholder")
            raw_prefix = item.get("Prefix")
            if raw_prefix is not None and not isinstance(raw_prefix, str):
                raise BridgeError("malformed-citavi-placeholder")
            raw_suffix = item.get("Suffix")
            if raw_suffix is not None and not isinstance(raw_suffix, str):
                raise BridgeError("malformed-citavi-placeholder")
            prefix = (raw_prefix or "").strip()
            suffix = (raw_suffix or "").strip()
            page_range = _extract_page_range(item.get("PageRange"))
            if only_with_suffix_or_prefix and not (prefix or suffix):
                continue
            placeholders.append({
                "location": location,
                "note_id": note_id,
                "footnote_number": numbers.get(note_id) if location == "footnote" else None,
                "chapter_path": list(chapter_path),
                "reference_id": (raw_ref_id or "").strip(),
                "other_reference_ids": sorted({o.strip() for o in other_ids if o} - {(raw_ref_id or "").strip(), ""}),
                "title": (raw_title or "").strip(),
                "prefix": prefix,
                "page_range": page_range,
                "suffix": suffix,
                "visible_text": vis,
            })

    for p in paragraphs(body):
        lvl = _detect_heading_level(p, styles_by_id)
        if lvl is not None:
            heading_text = _paragraph_visible_text(p, max_chars=200)
            if heading_text:
                if lvl <= max_level:
                    current_headings = current_headings[: lvl - 1]
                    while len(current_headings) < lvl - 1:
                        current_headings.append("(Ohne Ueberschrift)")
                    current_headings.append(heading_text)
                    key = tuple(current_headings)
                    if key not in seen_paths:
                        seen_paths.add(key)
                        outline_paths.append(list(current_headings))
        # Match the accepted-revisions view used for numbering and citation fields.
        for anchor in own_nodes(p):
            if anchor.tag not in (W + "footnoteReference", W + "endnoteReference"):
                continue
            nid = anchor.get(W + "id", "").strip()
            if nid:
                chapters = footnote_chapters if anchor.tag == W + "footnoteReference" else endnote_chapters
                chapters[nid] = list(current_headings) if nid not in chapters else None
        _record_entries(p, "body", "", current_headings)

    ignored_notes = {"unanchored": 0, "ambiguous": 0}
    for part_name, tag_name, loc_label, chapter_map in (
        ("word/footnotes.xml", "footnote", "footnote", footnote_chapters),
        ("word/endnotes.xml", "endnote", "endnote", endnote_chapters),
    ):
        part_el = parts.get(part_name)
        if part_el is None:
            continue
        notes = part_el.findall(W + tag_name)
        definitions = Counter(n.get(W + "id", "").strip() for n in notes
                              if n.get(W + "type", "normal") == "normal")
        if loc_label == "footnote":
            positions = {fid: i for i, fid in enumerate(numbers)}
            notes.sort(key=lambda n: positions.get(n.get(W + "id"), len(positions)))
        for note in notes:
            nid = (note.get(W + "id") or "").strip()
            if not nid or note.get(W + "type", "normal") != "normal":
                continue
            if nid not in chapter_map:
                if nid not in ("-1", "0"):
                    ignored_notes["unanchored"] += 1
                continue
            ch_path = chapter_map[nid]
            if ch_path is None or definitions[nid] != 1:
                ignored_notes["ambiguous"] += 1
                continue
            for p in paragraphs(note):
                _record_entries(p, loc_label, nid, ch_path)

    return {
        "max_level": max_level,
        "outline_paths": outline_paths,
        "placeholder_count": len(placeholders),
        "ignored_notes": ignored_notes,
        "uncovered_citations": uncovered_citations,
        "placeholders": placeholders,
    }


def compute_chapter_category_diff(
    extracted: dict,
    existing_categories_by_path: dict[tuple[str, ...], str],
    current_ref_category_ids: dict[str, list[str]],
    known_reference_ids: set[str] | None = None,
) -> dict:
    """Compute categories to create and per-reference category add/remove diff.

    With known_reference_ids every citation must lead to exactly one title of the project. Others are only named.
    """
    outline_paths: list[list[str]] = extracted.get("outline_paths", [])
    placeholders: list[dict] = extracted.get("placeholders", [])

    # Categories needed by outline_paths (and any placeholder chapter_path)
    needed_paths: list[list[str]] = []
    seen_needed: set[tuple[str, ...]] = set()
    for path in outline_paths:
        if path:
            t = tuple(path)
            if t not in seen_needed:
                seen_needed.add(t)
                needed_paths.append(list(path))

    desired_paths_by_ref: dict[str, set[tuple[str, ...]]] = {}
    unresolved_references: list[dict] = []
    for ph in placeholders:
        rid = ph.get("reference_id", "")
        cpath = ph.get("chapter_path") or []
        if known_reference_ids is not None:
            found = {rid, *ph.get("other_reference_ids", ())} & known_reference_ids
            if len(found) != 1:
                row = {"reference_id": rid, "title": ph.get("title", ""),
                       "chapter_path": list(cpath), "candidates": sorted(found)}
                if row not in unresolved_references:
                    unresolved_references.append(row)
                continue
            rid = found.pop()
        if not rid or not cpath:
            continue
        t = tuple(cpath)
        if t not in seen_needed:
            seen_needed.add(t)
            needed_paths.append(list(cpath))
        desired_paths_by_ref.setdefault(rid, set()).add(t)

    categories_to_create = [p for p in needed_paths if tuple(p) not in existing_categories_by_path]
    managed_cat_ids = {
        existing_categories_by_path[t]
        for t in seen_needed
        if t in existing_categories_by_path
    }

    # A removal needs proof that the title is no longer cited in the chapter. One overlooked citation defeats it.
    removals_withheld = bool(unresolved_references or extracted.get("uncovered_citations")
                             or extracted.get("ignored_notes", {}).get("ambiguous"))

    assignments_diff: list[dict] = []
    all_ref_ids = sorted(set(desired_paths_by_ref.keys()) | set(current_ref_category_ids.keys()))
    for rid in all_ref_ids:
        current_ids = list(current_ref_category_ids.get(rid, []))
        current_set = set(current_ids)
        desired_paths = desired_paths_by_ref.get(rid, set())
        desired_existing_ids = {
            existing_categories_by_path[t]
            for t in desired_paths
            if t in existing_categories_by_path
        }
        desired_missing_paths = [
            list(t) for t in sorted(desired_paths) if t not in existing_categories_by_path
        ]
        to_add = sorted(desired_existing_ids - current_set)
        to_remove = [] if removals_withheld else sorted((current_set & managed_cat_ids) - desired_existing_ids)
        if to_add or to_remove or desired_missing_paths:
            # Keep unmanaged categories intact; update only managed outline categories
            target_ids = [cid for cid in current_ids if cid not in to_remove]
            for cid in to_add:
                if cid not in target_ids:
                    target_ids.append(cid)
            assignments_diff.append({
                "reference_id": rid,
                "expected_category_ids": current_ids,
                "target_category_ids": target_ids,
                "add_category_ids": to_add,
                "remove_category_ids": to_remove,
                "pending_new_category_paths": desired_missing_paths,
            })

    return {
        "categories_to_create_count": len(categories_to_create),
        "categories_to_create": categories_to_create,
        "assignments_diff_count": len(assignments_diff),
        "assignments_diff": assignments_diff,
        "removals_withheld": removals_withheld,
        "unresolved_references": unresolved_references,
    }
