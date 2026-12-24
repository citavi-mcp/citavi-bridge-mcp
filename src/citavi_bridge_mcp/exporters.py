"""Deterministic BibTeX and CSL-JSON 1.0 exporters from indexed Citavi references (B2).

Pure Python stdlib, zero external dependencies, 100% offline-capable.
All exported bibliographic strings are untrusted project data and must be returned
exclusively under `data`.
"""
from __future__ import annotations

from collections.abc import Collection
from itertools import accumulate
import re
import unicodedata

BIBTEX_TYPE_MAP: dict[str, str] = {
    "JournalArticle": "article",
    "NewspaperArticle": "article",
    "Book": "book",
    "BookEdited": "book",
    "CollectedWorks": "book",
    "LegalCommentary": "book",
    "SpecialIssue": "book",
    "Contribution": "incollection",
    "ContributionInLegalCommentary": "incollection",
    "ConferenceProceedings": "proceedings",
    "Thesis": "phdthesis",
    "UnpublishedWork": "unpublished",
    "InternetDocument": "misc",
    "PressRelease": "misc",
    "StatuteOrRegulation": "misc",
    "CourtDecision": "misc",
}

CSL_TYPE_MAP: dict[str, str] = {
    "JournalArticle": "article-journal",
    "NewspaperArticle": "article-newspaper",
    "Book": "book",
    "BookEdited": "book",
    "CollectedWorks": "book",
    "LegalCommentary": "book",
    "SpecialIssue": "book",
    "Contribution": "chapter",
    "ContributionInLegalCommentary": "chapter",
    "ConferenceProceedings": "book",
    "Thesis": "thesis",
    "UnpublishedWork": "manuscript",
    "InternetDocument": "webpage",
    # Neither BibTeX nor CSL knows a type for press releases; "misc" and "document" are the documented fallbacks.
    "PressRelease": "document",
    "StatuteOrRegulation": "legislation",
    "CourtDecision": "legal_case",
}

# For these types the institution is the court or issuing body, never the author.
_AUTHORITY_TYPES = frozenset({"CourtDecision", "StatuteOrRegulation"})

_YEAR_4_RE = re.compile(r"\b((?:1[5-9]|20|21)\d{2})\b")
_KEY_CLEAN_RE = re.compile(r"[^A-Za-z0-9_:-]+")

_BIBTEX_ESCAPE_TABLE = str.maketrans({
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "%": r"\%",
    "&": r"\&",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
})


def _escape_bibtex(value: str) -> str:
    """Single-pass BibTeX/LaTeX escaping without re-escaping generated command braces."""
    text = (value or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ").strip()
    escaped = text.translate(_BIBTEX_ESCAPE_TABLE)
    # BibTeX counts escaped braces as well. A single one would end the field too early or too late.
    depths = list(accumulate({"{": 1, "}": -1}.get(char, 0) for char in text))
    if depths and (depths[-1] or min(depths) < 0):
        escaped = escaped.replace(r"\{", r"\textbraceleft{}").replace(r"\}", r"\textbraceright{}")
    return escaped


def _sanitize_bibtex_verbatim(value: str) -> str:
    """Preserve DOI/URL characters verbatim while keeping BibTeX field braces balanced."""
    text = (value or "").replace("\r\n", "").replace("\r", "").replace("\n", "").strip()
    return text.replace("{", "%7B").replace("}", "%7D")


def _ascii_slug(value: str) -> str:
    norm = unicodedata.normalize("NFKD", value or "")
    ascii_only = norm.encode("ascii", "ignore").decode("ascii")
    return _KEY_CLEAN_RE.sub("", ascii_only)


def _split_persons(raw: str, organizations: Collection[str] = ()) -> list[dict[str, str]]:
    """Parse semicolon-separated 'Last, First' strings stored in references_tbl.

    Names without a comma and names listed in organizations are corporate names and stay in one piece.
    """
    out: list[dict[str, str]] = []
    for part in (raw or "").split(";"):
        name = part.strip()
        if not name:
            continue
        if "," in name and name not in organizations:
            family, given = (seg.strip() for seg in name.split(",", 1))
            entry: dict[str, str] = {}
            if family:
                entry["family"] = family
            if given:
                entry["given"] = given
            if entry:
                out.append(entry)
        else:
            out.append({"literal": name})
    return out


def _bibtex_person_list(raw: str, organizations: Collection[str] = ()) -> str:
    """Join names with ' and '. Extra braces keep BibTeX from splitting a corporate name."""
    parts = [p.strip() for p in (raw or "").split(";") if p.strip()]
    return " and ".join(
        _escape_bibtex(p) if "," in p and p not in organizations else "{" + _escape_bibtex(p) + "}" for p in parts
    )


def _institution(rec: dict) -> tuple[str, bool]:
    """Return the institution and whether it stands in for missing authors and editors."""
    names = "; ".join(filter(None, map(str.strip, (rec.get("organizations") or "").split(";"))))
    creators = rec.get("authors") or rec.get("editors") or rec.get("parent_editors")
    return names, bool(names) and not creators and rec.get("reference_type") not in _AUTHORITY_TYPES


def _make_cite_key(rec: dict, used: set[str]) -> str:
    existing = _ascii_slug(rec.get("citation_key", ""))
    if existing:
        base = existing
    else:
        institution, _ = _institution(rec)
        persons = (_split_persons(rec.get("authors") or rec.get("editors") or "")
                   or _split_persons(institution, institution.split("; ")))
        surname = ""
        if persons:
            surname = _ascii_slug(persons[0].get("family") or persons[0].get("literal") or "")
        if not surname:
            surname = "ref"
        m = _YEAR_4_RE.search(rec.get("year", "") or "")
        yr = m.group(1) if m else "nd"
        base = f"{surname}{yr}"
    key = base
    idx = 0
    while key.lower() in used:
        suffix = chr(ord("a") + (idx % 26)) if idx < 26 else f"_{idx}"
        key = f"{base}{suffix}"
        idx += 1
    used.add(key.lower())
    return key


def format_bibtex(records: list[dict]) -> str:
    """Render Citavi reference rows as deterministic BibTeX text."""
    used_keys: set[str] = set()
    entries: list[str] = []
    for rec in records:
        rtype = rec.get("reference_type", "")
        btype = BIBTEX_TYPE_MAP.get(rtype, "misc")
        key = _make_cite_key(rec, used_keys)
        fields: list[tuple[str, str]] = []
        corporate = rec.get("organization_names") or ()
        institution, is_author = _institution(rec)

        if rec.get("authors"):
            fields.append(("author", _bibtex_person_list(rec["authors"], corporate)))
        elif is_author:
            fields.append(("author", _bibtex_person_list(institution, institution.split("; "))))
        editors_val = (rec.get("editors") or rec.get("parent_editors") or "").strip()
        if editors_val:
            fields.append(("editor", _bibtex_person_list(editors_val, corporate)))
        if institution and not is_author:
            fields.append(("school" if btype == "phdthesis" else "organization", _escape_bibtex(institution)))
        title = rec.get("title", "").strip()
        subtitle = rec.get("subtitle", "").strip()
        if title:
            full_title = f"{title}: {subtitle}" if subtitle else title
            fields.append(("title", "{" + _escape_bibtex(full_title) + "}"))
        parent_title = (rec.get("parent_title") or "").strip()
        if parent_title:
            fields.append(("booktitle", "{" + _escape_bibtex(parent_title) + "}"))
        year_val = (rec.get("year") or rec.get("parent_year") or "").strip()
        if year_val:
            fields.append(("year", _escape_bibtex(year_val)))
        if rec.get("periodical", "").strip():
            fields.append(("journal", _escape_bibtex(rec["periodical"])))
        if rec.get("volume", "").strip():
            fields.append(("volume", _escape_bibtex(rec["volume"])))
        if rec.get("number", "").strip():
            fields.append(("number", _escape_bibtex(rec["number"])))
        if rec.get("page_range", "").strip():
            fields.append(("pages", _escape_bibtex(rec["page_range"])))
        if rec.get("edition", "").strip():
            fields.append(("edition", _escape_bibtex(rec["edition"])))
        publishers_val = (rec.get("publishers") or rec.get("parent_publishers") or "").strip()
        if publishers_val:
            fields.append(("publisher", _escape_bibtex(publishers_val)))
        place_val = (rec.get("place") or rec.get("parent_place") or "").strip()
        if place_val:
            fields.append(("address", _escape_bibtex(place_val)))
        if rec.get("doi", "").strip():
            fields.append(("doi", _sanitize_bibtex_verbatim(rec["doi"])))
        isbn_val = (rec.get("isbn") or rec.get("parent_isbn") or "").strip()
        if isbn_val:
            fields.append(("isbn", _escape_bibtex(isbn_val)))
        if rec.get("online_address", "").strip():
            fields.append(("url", _sanitize_bibtex_verbatim(rec["online_address"])))
        if rec.get("keywords", "").strip():
            fields.append(("keywords", _escape_bibtex(rec["keywords"])))
        if rec.get("abstract", "").strip():
            fields.append(("abstract", _escape_bibtex(rec["abstract"])))

        lines = [f"@{btype}{{{key},"]
        for i, (fname, fval) in enumerate(fields):
            comma = "," if i < len(fields) - 1 else ""
            lines.append(f"  {fname} = {{{fval}}}{comma}")
        lines.append("}")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def format_csl_json(records: list[dict]) -> list[dict]:
    """Render Citavi reference rows as a CSL-JSON 1.0 item list."""
    items: list[dict] = []
    for rec in records:
        rtype = rec.get("reference_type", "")
        item: dict = {
            "id": rec.get("id", ""),
            "type": CSL_TYPE_MAP.get(rtype, "document"),
        }
        title = rec.get("title", "").strip()
        subtitle = rec.get("subtitle", "").strip()
        if title:
            item["title"] = f"{title}: {subtitle}" if subtitle else title
        corporate = rec.get("organization_names") or ()
        institution, is_author = _institution(rec)
        authors = (_split_persons(institution, institution.split("; ")) if is_author
                   else _split_persons(rec.get("authors", ""), corporate))
        if authors:
            item["author"] = authors
        editors = _split_persons(rec.get("editors") or rec.get("parent_editors") or "", corporate)
        if editors:
            item["editor"] = editors
        year_raw = (rec.get("year") or rec.get("parent_year") or "").strip()
        if year_raw:
            m = _YEAR_4_RE.search(year_raw)
            if m:
                item["issued"] = {"date-parts": [[int(m.group(1))]]}
            else:
                item["issued"] = {"raw": year_raw}
        container = (rec.get("periodical") or rec.get("parent_title") or "").strip()
        if container:
            item["container-title"] = container
        if rec.get("volume", "").strip():
            item["volume"] = rec["volume"].strip()
        if rec.get("number", "").strip():
            item["issue"] = rec["number"].strip()
        if rec.get("page_range", "").strip():
            item["page"] = rec["page_range"].strip()
        if rec.get("edition", "").strip():
            item["edition"] = rec["edition"].strip()
        publisher = (rec.get("publishers") or rec.get("parent_publishers") or "").strip()
        if institution and not is_author:
            # CSL names the university as publisher of a thesis, every other issuing body as authority.
            if item["type"] == "thesis" and not publisher:
                publisher = institution
            else:
                item["authority"] = institution
        if publisher:
            item["publisher"] = publisher
        place = (rec.get("place") or rec.get("parent_place") or "").strip()
        if place:
            item["publisher-place"] = place
        if rec.get("doi", "").strip():
            item["DOI"] = rec["doi"].strip()
        isbn = (rec.get("isbn") or rec.get("parent_isbn") or "").strip()
        if isbn:
            item["ISBN"] = isbn
        if rec.get("online_address", "").strip():
            item["URL"] = rec["online_address"].strip()
        if rec.get("abstract", "").strip():
            item["abstract"] = rec["abstract"].strip()
        if rec.get("keywords", "").strip():
            item["keyword"] = rec["keywords"].strip()
        if rec.get("citation_key", "").strip():
            item["citation-key"] = rec["citation_key"].strip()
        items.append(item)
    return items
