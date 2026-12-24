"""Offline/index-based project quality check (read-only findings without raw data dumps).

Checks:
1. duplicate         - Duplicate reference candidates via vendor/analyze_duplicates.py
                       (same DOI, same ISBN on independent works, same normalized title + parent).
2. duplicate_person  - Duplicate persons (exact normalized name & initial vs. full given name).
                       Names that differ in "von" or "sen." are only reported as similar.
3. invisible_chars   - Invisible Unicode characters (U+200B, U+200C, U+200D, U+2060, U+FEFF) in names.
4. missing_required  - Missing required bibliographic fields (title, creators, effective year incl.
                       parent inheritance, periodical for articles, publisher/place for books).
5. unused_entity     - Unassigned persons, publishers, periodicals, and keywords.
"""
from __future__ import annotations

import collections
import json
import re
import unicodedata

from .index import MAX_UNREADABLE_IDENTIFIERS, SnapshotIndex, read_identifiers
from .safety import BridgeError
from .vendor.analyze_duplicates import classify_pair, normalize

PROJECT_CHECK_CATEGORIES: tuple[str, ...] = (
    "duplicate",
    "duplicate_person",
    "invisible_chars",
    "missing_required",
    "unused_entity",
)

INVISIBLE_CHARS: dict[str, str] = {
    "\u200b": "U+200B",
    "\u200c": "U+200C",
    "\u200d": "U+200D",
    "\u2060": "U+2060",
    "\ufeff": "U+FEFF",
}
_INVISIBLE_RE = re.compile("[" + "".join(INVISIBLE_CHARS) + "]")
_GIVEN_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

_DEPENDENT_REF_TYPES: frozenset[str] = frozenset({
    "Contribution",
    "ContributionInLegalCommentary",
    "ContributionInConferenceProceedings",
    "ContributionInCollectedWorks",
    "BookSection",
})
_ARTICLE_REF_TYPES: frozenset[str] = frozenset({
    "JournalArticle",
    "NewspaperArticle",
})
_BOOK_REF_TYPES: frozenset[str] = frozenset({
    "Book",
    "BookEdited",
    "LegalCommentary",
    "CollectedWorks",
    "ConferenceProceedings",
    "Thesis",
})
_NO_CREATOR_REQUIRED_TYPES: frozenset[str] = frozenset({
    "StatuteOrRegulation",
    "CourtDecision",
})
_ENTITY_KIND_LABELS: dict[str, str] = {
    "persons": "Personen",
    "publishers": "Verlage",
    "periodicals": "Zeitschriften",
    "keywords": "Schlagwoerter",
    "seriesTitles": "Reihen",
    "groups": "Gruppen",
    "categories": "Kategorien",
}

MAX_DUPLICATE_BUCKET = 256
MAX_PERSON_INITIAL_PAIRS = 5000
MAX_UNUSED_IDS_PER_KIND = 500


def _strip_invisible(text: str) -> str:
    return _INVISIBLE_RE.sub("", text or "")


def _find_invisible_codes(text: str) -> list[str]:
    found: list[str] = []
    for ch, label in INVISIBLE_CHARS.items():
        if ch in text:
            found.append(label)
    return found


def _norm_clean(text: str) -> str:
    return normalize(_strip_invisible(text))


def _given_tokens(first: str, middle: str) -> tuple[str, ...]:
    combined = _strip_invisible(f"{first} {middle}")
    folded = unicodedata.normalize("NFKC", combined).casefold()
    return tuple(_GIVEN_TOKEN_RE.findall(folded))


def _is_initial_vs_full_match(toks_a: tuple[str, ...], toks_b: tuple[str, ...]) -> bool:
    """Return True if two non-empty given-name token lists match via initial-vs-full expansion."""
    if not toks_a or not toks_b or toks_a == toks_b:
        return False
    # Compare overlapping positions; allow a single initial ("a") to match full name ("anna")
    # or exact prefix with middle name when an initial is involved.
    n = min(len(toks_a), len(toks_b))
    saw_initial_match = False
    for i in range(n):
        a, b = toks_a[i], toks_b[i]
        if a == b:
            continue
        if len(a) == 1 and len(b) > 1 and b.startswith(a):
            saw_initial_match = True
            continue
        if len(b) == 1 and len(a) > 1 and a.startswith(b):
            saw_initial_match = True
            continue
        return False
    # Require that the first token itself matched (either exact or initial-prefix) and at least one
    # initial expansion occurred; also reject mismatched extra tokens if neither side had initials.
    return saw_initial_match


def _short_label(title: str, limit: int = 72) -> str:
    clean = " ".join(_strip_invisible(title).split())
    if not clean:
        return "(ohne Titel)"
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _check_duplicates(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Bucketed duplicate analysis powered by vendor/analyze_duplicates.classify_pair.

    Returns ``(findings, incomplete_checks)``. Any bucket exceeding ``MAX_DUPLICATE_BUCKET``
    and any unreadable DOI or ISBN is reported explicitly in ``incomplete_checks`` so partial coverage
    is never silent.
    """
    records: list[dict] = []
    unreadable: list[dict] = []
    by_doi: dict[str, list[int]] = collections.defaultdict(list)
    by_isbn_independent: dict[str, list[int]] = collections.defaultdict(list)
    by_title_parent: dict[tuple[str, str], list[int]] = collections.defaultdict(list)

    for row in rows:
        fields = json.loads(row["fields_json"]) if row.get("fields_json") else {}
        rels = json.loads(row["relations_json"]) if row.get("relations_json") else {}
        doi, isbns, gaps = read_identifiers(row["id"], row.get("doi") or fields.get("DOI") or "",
                                            row.get("isbn") or fields.get("ISBN") or "")
        unreadable += gaps
        title = row.get("title") or fields.get("Title") or ""
        title_key = _norm_clean(title)
        parent_id = (row.get("parent_id") or "").strip()
        parents = (parent_id,) if parent_id else ()
        rtype = fields.get("ReferenceType", "") or row.get("reference_type") or ""
        independent = (not parents) and (rtype not in _DEPENDENT_REF_TYPES)
        rec = {
            "id": row["id"],
            "title": title,
            "fields": fields,
            "title_key": title_key,
            "doi": doi,
            "isbns": isbns,
            "parents": parents,
            "independent": independent,
            "authors": tuple(_norm_clean(x) for x in (rels.get("authors") or []) if x),
            "editors": tuple(_norm_clean(x) for x in (rels.get("editors") or []) if x),
            "organizations": tuple(_norm_clean(x) for x in (rels.get("organizations") or []) if x),
        }
        idx = len(records)
        records.append(rec)
        if doi:
            by_doi[doi].append(idx)
        if independent:
            for ib in isbns:
                by_isbn_independent[ib].append(idx)
        if title_key:
            by_title_parent[(title_key, parent_id)].append(idx)

    candidate_pairs: set[tuple[int, int]] = set()
    incomplete: list[dict] = []
    for bucket_kind, bucket_map in (
        ("doi", by_doi),
        ("isbn_independent", by_isbn_independent),
        ("title_parent", by_title_parent),
    ):
        for indices in bucket_map.values():
            if len(indices) < 2:
                continue
            if len(indices) > MAX_DUPLICATE_BUCKET:
                incomplete.append({
                    "category": "duplicate",
                    "bucket_kind": bucket_kind,
                    "bucket_size": len(indices),
                    "compared_items": MAX_DUPLICATE_BUCKET,
                    "omitted_items": len(indices) - MAX_DUPLICATE_BUCKET,
                })
                capped = indices[:MAX_DUPLICATE_BUCKET]
            else:
                capped = indices
            for pos_i in range(len(capped)):
                i = capped[pos_i]
                for pos_j in range(pos_i + 1, len(capped)):
                    j = capped[pos_j]
                    pair = (i, j) if i < j else (j, i)
                    candidate_pairs.add(pair)
    if unreadable:
        incomplete.append({
            "category": "duplicate",
            "bucket_kind": "unreadable_identifier",
            "count": len(unreadable),
            "items": unreadable[:MAX_UNREADABLE_IDENTIFIERS],
        })

    findings: list[dict] = []
    for i, j in sorted(candidate_pairs):
        a, b = records[i], records[j]
        # Never flag direct parent-child links (book and its own chapter sharing ISBN)
        if a["id"] in b["parents"] or b["id"] in a["parents"]:
            continue
        classified = classify_pair(a, b)
        if classified is None:
            continue
        label = classified["classification"]
        if label == "different-editions":
            continue

        evidence = set(classified["evidence"])
        same_doi = "same-valid-doi" in evidence
        same_isbn = "same-valid-isbn13" in evidence
        same_title = "same-normalized-title" in evidence

        # Same ISBN without same DOI/title: only flag independent works
        if same_isbn and not same_doi and not same_title:
            if not (a["independent"] and b["independent"]):
                continue

        # Same title only (without DOI/ISBN): require matching parent (both empty or identical parent)
        if same_title and not same_doi and not same_isbn:
            if a["parents"] != b["parents"]:
                continue

        reasons: list[str] = []
        if same_doi:
            reasons.append(f"gleiche DOI ({a['doi']})")
        if same_isbn:
            shared_ib = sorted(a["isbns"] & b["isbns"])[0]
            reasons.append(f"gleiche ISBN ({shared_ib})")
        if same_title:
            reasons.append("gleicher Titel" + (" + gleiches uebergeordnetes Werk" if a["parents"] else ""))
        reason_s = ", ".join(reasons)
        left_s = _short_label(a["title"], 55)
        right_s = _short_label(b["title"], 55)
        title_part = f"«{left_s}»" if left_s == right_s else f"«{left_s}» vs. «{right_s}»"
        findings.append({
            "category": "duplicate",
            "subcategory": label,
            "ids": [a["id"], b["id"]],
            "description": f"{reason_s}: {title_part}",
        })
    return findings, incomplete


def _check_duplicate_persons(person_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Detect exact normalized person duplicates and initial-vs-full given-name pairs in O(N) memory.

    Collapses identical normalized signatures first (avoiding quadratic pair sets) and
    matches initial-bearing signatures against same-(surname, first-initial) groups
    without any 64-item cap. Prefix and suffix belong to the signature: "Meier sen." is not "Meier jun.".
    """
    by_exact: dict[tuple, list[dict]] = collections.defaultdict(list)

    for p in person_rows:
        last_norm = _norm_clean(p.get("lastName") or "")
        first_raw = p.get("firstName") or ""
        middle_raw = p.get("middleName") or ""
        given_toks = _given_tokens(first_raw, middle_raw)
        disp_clean = " ".join(_strip_invisible(p.get("name") or "").split())
        if not last_norm and not given_toks:
            if not disp_clean:
                continue
            last_norm = _norm_clean(disp_clean)
        entry = {
            "id": p["id"],
            "display": disp_clean or "(ohne Name)",
            "last_norm": last_norm,
            "given_toks": given_toks,
        }
        affixes = (_given_tokens(p.get("prefix") or "", ""), _given_tokens(p.get("suffix") or "", ""))
        by_exact[(last_norm, given_toks, affixes)].append(entry)

    findings: list[dict] = []

    def _similar(ids: list[str], names: list[str]) -> None:
        findings.append({
            "category": "duplicate_person",
            "subcategory": "different-affix",
            "ids": ids,
            "description": "Ähnliche Personen (Namenszusatz verschieden, nicht identisch): "
                           + " / ".join(f"«{name}»" for name in names[:4]),
        })

    by_name: dict[tuple, list[dict]] = collections.defaultdict(list)
    # Map (last_norm, first_letter_of_given) -> list of unique signature representatives
    by_last_first_char: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)

    for sig in sorted(by_exact.keys()):
        last_norm, given_toks, affixes = sig
        members_sorted = sorted(by_exact[sig], key=lambda x: x["id"])
        ids = [m["id"] for m in members_sorted]
        if len(members_sorted) >= 2:
            names_preview = " / ".join(dict.fromkeys(f"«{m['display']}»" for m in members_sorted[:4]))
            findings.append({
                "category": "duplicate_person",
                "subcategory": "exact-normalized",
                "ids": ids,
                "description": f"Doppelte Person (identischer normalisierter Name): {names_preview}",
            })
        by_name[(last_norm, given_toks)].append({"ids": ids, "display": members_sorted[0]["display"]})
        if last_norm and given_toks:
            rep = {
                "sig": sig,
                "ids": ids,
                "display": members_sorted[0]["display"],
                "given_toks": given_toks,
                "affixes": affixes,
                "has_initial": any(len(tok) == 1 for tok in given_toks),
            }
            by_last_first_char[(last_norm, given_toks[0][0])].append(rep)

    for same_name in by_name.values():
        if len(same_name) >= 2:
            _similar(sorted(i for m in same_name for i in m["ids"]), [m["display"] for m in same_name])

    incomplete: list[dict] = []
    for (last_norm, first_ch), reps in sorted(by_last_first_char.items()):
        if len(reps) < 2:
            continue
        initial_reps = [r for r in reps if r["has_initial"]]
        if not initial_reps:
            continue
        comparisons = 0
        bucket_truncated = False
        for a in initial_reps:
            for b in reps:
                if a is b:
                    continue
                if b["has_initial"] and a["sig"] >= b["sig"]:
                    continue
                comparisons += 1
                if comparisons > MAX_PERSON_INITIAL_PAIRS:
                    bucket_truncated = True
                    break
                if _is_initial_vs_full_match(a["given_toks"], b["given_toks"]):
                    pair_ids = sorted([*a["ids"], *b["ids"]])
                    if a["affixes"] != b["affixes"]:
                        _similar(pair_ids, [a["display"], b["display"]])
                        continue
                    findings.append({
                        "category": "duplicate_person",
                        "subcategory": "initial-vs-full",
                        "ids": pair_ids,
                        "description": f"Moegliche Personen-Dublette (Initiale vs. Vorname): «{a['display']}» vs. «{b['display']}»",
                    })
            if bucket_truncated:
                incomplete.append({
                    "category": "duplicate_person",
                    "bucket_kind": "surname_initial",
                    "bucket_size": len(reps),
                    "compared_pairs": MAX_PERSON_INITIAL_PAIRS,
                })
                break
    return findings, incomplete


def _check_invisible_chars(
    ref_rows: list[dict],
    entities_by_kind: dict[str, list[dict]],
    categories: list[dict],
) -> list[dict]:
    """Detect U+200B, U+200C, U+200D, U+2060, U+FEFF in entity names, categories, and reference titles."""
    findings: list[dict] = []
    for p in entities_by_kind.get("persons", []):
        raw_fields = p.get("rawFields") or {}
        if not raw_fields and p.get("name"):
            raw_fields = {"Name": p["name"]}
        hits: list[str] = []
        codes: list[str] = []
        for fname, val in raw_fields.items():
            fcodes = _find_invisible_codes(val)
            if fcodes:
                hits.append(fname)
                for c in fcodes:
                    if c not in codes:
                        codes.append(c)
        if codes:
            clean_name = " ".join(_strip_invisible(p.get("name") or "").split()) or "(ohne Name)"
            findings.append({
                "category": "invisible_chars",
                "subcategory": "persons",
                "ids": [p["id"]],
                "description": f"Unsichtbare Zeichen ({', '.join(codes)}) in Person «{clean_name}» (Feld: {', '.join(hits)})",
            })

    for kind in ("publishers", "periodicals", "seriesTitles", "keywords", "groups"):
        label = _ENTITY_KIND_LABELS.get(kind, kind)
        for ent in entities_by_kind.get(kind, []):
            raw_name = ent.get("rawName") if "rawName" in ent else (ent.get("name") or "")
            codes = _find_invisible_codes(raw_name)
            if codes:
                clean_name = " ".join(_strip_invisible(raw_name).split()) or "(ohne Name)"
                findings.append({
                    "category": "invisible_chars",
                    "subcategory": kind,
                    "ids": [ent["id"]],
                    "description": f"Unsichtbare Zeichen ({', '.join(codes)}) in {label}-Eintrag «{clean_name}»",
                })

    for cat in categories:
        raw_name = cat.get("name") or ""
        codes = _find_invisible_codes(raw_name)
        if codes:
            clean_name = " ".join(_strip_invisible(raw_name).split()) or "(ohne Name)"
            findings.append({
                "category": "invisible_chars",
                "subcategory": "categories",
                "ids": [cat["id"]],
                "description": f"Unsichtbare Zeichen ({', '.join(codes)}) in Kategorie «{clean_name}»",
            })

    for r in ref_rows:
        hits_ref: list[str] = []
        codes_ref: list[str] = []
        for fname, val in (("Title", r.get("title") or ""), ("Subtitle", r.get("subtitle") or "")):
            fcodes = _find_invisible_codes(val)
            if fcodes:
                hits_ref.append(fname)
                for c in fcodes:
                    if c not in codes_ref:
                        codes_ref.append(c)
        if codes_ref:
            findings.append({
                "category": "invisible_chars",
                "subcategory": "references",
                "ids": [r["id"]],
                "description": f"Unsichtbare Zeichen ({', '.join(codes_ref)}) in Titel «{_short_label(r.get('title') or '')}» (Feld: {', '.join(hits_ref)})",
            })
    return findings


def required_gaps(rows: list[dict]) -> dict[str, list[str]]:
    """Check missing core bibliographic metadata, inheriting year from parent references."""
    by_id = {r["id"]: r for r in rows}

    def _has_effective_year(row: dict) -> bool:
        seen: set[str] = set()
        cur: dict | None = row
        for _ in range(4):
            if cur is None:
                return False
            if (cur.get("year") or "").strip() or (cur.get("date") or "").strip():
                return True
            pid = (cur.get("parent_id") or "").strip()
            if not pid or pid in seen:
                return False
            seen.add(pid)
            cur = by_id.get(pid)
        return False

    gaps: dict[str, list[str]] = {}
    for r in rows:
        rtype = (r.get("reference_type") or "").strip() or "Unknown"
        missing: list[str] = []
        if not (r.get("title") or "").strip():
            missing.append("Titel")
        if rtype not in _NO_CREATOR_REQUIRED_TYPES:
            has_creator = bool(
                (r.get("authors") or "").strip()
                or (r.get("editors") or "").strip()
                or (r.get("organizations") or "").strip()
            )
            if not has_creator:
                missing.append("Verfasser/Hrsg.")
        if not _has_effective_year(r):
            missing.append("Jahr")
        if rtype in _ARTICLE_REF_TYPES and not (r.get("periodical") or "").strip():
            missing.append("Zeitschrift")
        if rtype in _BOOK_REF_TYPES:
            if not (r.get("publishers") or "").strip() and not (r.get("place") or "").strip():
                missing.append("Verlag/Ort")
        if missing:
            gaps[r["id"]] = missing
    return gaps


def _check_missing_required(rows: list[dict]) -> list[dict]:
    gaps = required_gaps(rows)
    findings = []
    for r in rows:
        missing = gaps.get(r["id"])
        if missing:
            rtype = (r.get("reference_type") or "").strip() or "Unknown"
            findings.append({
                "category": "missing_required",
                "subcategory": rtype,
                "ids": [r["id"]],
                "description": f"Fehlende Pflichtangaben ({', '.join(missing)}): «{_short_label(r.get('title') or '')}»",
            })
    return findings


def _check_unused_entities(entities_by_kind: dict[str, list[dict]]) -> tuple[list[dict], dict[str, int]]:
    """Find persons, publishers, periodicals, and keywords not assigned to any reference/item."""
    findings: list[dict] = []
    counts: dict[str, int] = {}
    for kind in ("persons", "publishers", "periodicals", "keywords"):
        unused = [
            e for e in entities_by_kind.get(kind, [])
            if int(e.get("usage_count", 0)) == 0
        ]
        counts[kind] = len(unused)
        if not unused:
            continue
        unused_sorted = sorted(unused, key=lambda e: (_norm_clean(e.get("name") or ""), e["id"]))
        sample_names = [
            " ".join(_strip_invisible(e.get("name") or "").split()) or "(ohne Name)"
            for e in unused_sorted[:20]
        ]
        suffix = f" (+{len(unused_sorted) - 20} weitere)" if len(unused_sorted) > 20 else ""
        label = _ENTITY_KIND_LABELS[kind]
        entry_finding: dict = {
            "category": "unused_entity",
            "subcategory": kind,
            "ids": [e["id"] for e in unused_sorted[:MAX_UNUSED_IDS_PER_KIND]],
            "description": f"{len(unused_sorted)} nicht zugeordnete {label}: {', '.join(sample_names)}{suffix}",
        }
        if len(unused_sorted) > MAX_UNUSED_IDS_PER_KIND:
            entry_finding["ids_truncated"] = True
            entry_finding["total_unused"] = len(unused_sorted)
        findings.append(entry_finding)
    return findings, counts


def run_project_check(
    index: SnapshotIndex,
    *,
    categories: list[str] | None = None,
    limit: int = 200,
) -> tuple[dict, dict]:
    """Run all (or selected) project quality checks against SnapshotIndex; return findings only."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise BridgeError("invalid-limit")
    if categories is None:
        selected = set(PROJECT_CHECK_CATEGORIES)
    else:
        if not isinstance(categories, list) or not categories:
            raise BridgeError("invalid-categories")
        if any(type(c) is not str or c not in PROJECT_CHECK_CATEGORIES for c in categories):
            raise BridgeError("invalid-categories")
        selected = set(categories)

    with index._connect() as conn:
        meta = index._read_meta(conn)
        ref_rows = [
            dict(r)
            for r in conn.execute(
                """SELECT id, reference_type, title, subtitle, year, date, edition, place,
                          page_range, volume, number, doi, isbn, periodical, series,
                          publishers, authors, editors, organizations, parent_id,
                          relations_json, fields_json
                   FROM references_tbl ORDER BY id ASC"""
            ).fetchall()
        ]
        entity_rows = conn.execute(
            "SELECT kind, id, name, extra_json FROM entities WHERE kind IN ('persons','publishers','periodicals','seriesTitles','keywords','groups') ORDER BY kind ASC, id ASC"
        ).fetchall()
        cat_rows = [
            dict(r)
            for r in conn.execute("SELECT id, name FROM categories ORDER BY position ASC").fetchall()
        ]

    entities_by_kind: dict[str, list[dict]] = collections.defaultdict(list)
    for er in entity_rows:
        extra = json.loads(er["extra_json"]) if er["extra_json"] else {}
        extra.setdefault("id", er["id"])
        extra.setdefault("name", er["name"])
        entities_by_kind[er["kind"]].append(extra)

    # Run checks in high-signal priority order so duplicates & invisible chars are never truncated first.
    findings_by_cat: dict[str, list[dict]] = {}
    unused_counts: dict[str, int] = {}
    incomplete_checks: list[dict] = []

    if "duplicate" in selected:
        dup_findings, dup_inc = _check_duplicates(ref_rows)
        findings_by_cat["duplicate"] = dup_findings
        incomplete_checks.extend(dup_inc)
    if "invisible_chars" in selected:
        findings_by_cat["invisible_chars"] = _check_invisible_chars(ref_rows, entities_by_kind, cat_rows)
    if "duplicate_person" in selected:
        dp_findings, dp_inc = _check_duplicate_persons(entities_by_kind.get("persons", []))
        findings_by_cat["duplicate_person"] = dp_findings
        incomplete_checks.extend(dp_inc)
    if "unused_entity" in selected:
        unused_findings, unused_counts = _check_unused_entities(entities_by_kind)
        findings_by_cat["unused_entity"] = unused_findings
    if "missing_required" in selected:
        findings_by_cat["missing_required"] = _check_missing_required(ref_rows)

    all_findings: list[dict] = []
    for cat in ("duplicate", "invisible_chars", "duplicate_person", "unused_entity", "missing_required"):
        if cat in findings_by_cat:
            all_findings.extend(findings_by_cat[cat])

    by_category_counts = {cat: len(findings_by_cat[cat]) for cat in PROJECT_CHECK_CATEGORIES if cat in findings_by_cat}
    total_findings = len(all_findings)
    returned = all_findings[:limit]
    any_ids_truncated = any(f.get("ids_truncated") for f in returned)
    coverage_complete = not incomplete_checks
    # An unreadable identifier is a gap in the data. A higher limit would not reveal more.
    capped = any(check["bucket_kind"] != "unreadable_identifier" for check in incomplete_checks)
    truncated = (total_findings > limit) or capped or any_ids_truncated

    ctrl = index.freshness_control(meta)
    ctrl.update({
        "total_references": len(ref_rows),
        "total_findings": total_findings,
        "returned_findings": len(returned),
        "truncated": truncated,
        "coverage_complete": coverage_complete,
    })
    summary: dict = {
        "total_references": len(ref_rows),
        "total_findings": total_findings,
        "by_category": by_category_counts,
        "coverage_complete": coverage_complete,
    }
    if incomplete_checks:
        summary["incomplete_checks"] = incomplete_checks
    if unused_counts:
        summary["unused_entity_counts"] = unused_counts
    return ctrl, {"summary": summary, "findings": returned}
