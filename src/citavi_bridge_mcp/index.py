"""Local SQLite-FTS5 + TF-IDF semantic snapshot index for offline Citavi queries (Stufe 2b-2 / 2c).

Built atomically from a validated CitaviExchangeData XML snapshot.
Supports full-text search (FTS5), structured filters, category trees,
uncategorized audit, E18 citation-readiness audit, O(N) duplicate candidate
detection, and deterministic local TF-IDF + char-ngram semantic similarity
search — 100% offline with zero third-party dependencies.
"""
from __future__ import annotations

import collections
import contextlib
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid

from .exporters import format_bibtex, format_csl_json
from .safety import BridgeError, ClientLock, confined, exact_confined, publish_new, xml
from .vendor.analyze_duplicates import isbn_values, normalize, normalize_doi, normalize_isbn

INDEX_SCHEMA_VERSION = "5"
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024

LIST_REFERENCES_FULL_FIELDS: tuple[str, ...] = (
    "id",
    "reference_type",
    "authors",
    "editors",
    "organizations",
    "title",
    "subtitle",
    "year",
    "date",
    "edition",
    "place",
    "publishers",
    "series",
    "volume",
    "number",
    "isbn",
    "doi",
    "periodical",
    "page_range",
    "parent",
)

ALLOWED_LIST_FULL_FILTERS: dict[str, type] = {
    "reference_type": str,
    "year": str,
    "query": str,
    "missing_year": bool,
    "has_isbn": bool,
    "has_doi": bool,
    "has_parent": bool,
    "missing_authors": bool,
    "missing_place": bool,
}

_WORD_RE = re.compile(r"[^\W_]+")


def _unicode_fold(value: str | None) -> str:
    """Normalize (NFC) and Unicode-casefold text for SQLite filters (ä/Ä, ö/Ö, ü/Ü, ß/ss, etc.)."""
    if not value:
        return ""
    return unicodedata.normalize("NFC", value).casefold()


def _fts_normalize(value: str | None) -> str:
    """Normalize (NFKC + Unicode casefold) text for FTS5 indexing & queries so ß/ss matches field filters."""
    if not value:
        return ""
    return unicodedata.normalize("NFKC", value).casefold()


def _unicode_contains(haystack: str | None, needle: str | None) -> int:
    """Unicode-aware, LIKE-wildcard-free substring predicate registered as SQLite UDF."""
    folded_needle = _unicode_fold(needle)
    if not folded_needle:
        return 1
    if not haystack:
        return 0
    return 1 if folded_needle in _unicode_fold(haystack) else 0

INDEX_ENTITY_KINDS = frozenset({
    "persons", "periodicals", "publishers", "seriesTitles",
    "groups", "keywords", "tasks", "referenceLinks",
})

MAX_UNREADABLE_IDENTIFIERS = 100
_ISBN_RE = re.compile(r"(?<![\dX])(?<![\dX]-)(?:97[89][\s-]?)?(?:\d[\s-]?){9}[\dX](?!-?[\dX])", re.IGNORECASE)
_DOI_LABEL_RE = re.compile(r"^\s*(?:doi(?!\.org)[\s:]*)?(?:(?:https?://)?(?:dx\.|www\.)?doi\.org/)?", re.IGNORECASE)


def _read_isbns(raw: str) -> tuple[set[str], bool]:
    """Valid ISBNs, also beside additions such as "(Print)", and whether a number stayed unread."""
    valid, rest = isbn_values(re.sub("[\u2010-\u2015]", "-", raw))
    unread = False
    for part in rest:
        found = [normalize_isbn(number) for number in _ISBN_RE.findall(part)]
        valid.update(filter(None, found))
        unread |= "" in found or re.search(r"\d(?:[\s-]?\d){6}", _ISBN_RE.sub("", part)) is not None
    return valid, unread or bool(rest) and not valid


def read_identifiers(reference_id: str, doi: str, isbn: str) -> tuple[str, set[str], list[dict]]:
    """DOI, ISBNs and the values that could not be read. Those are missing from every comparison and must be named."""
    key = normalize_doi(_DOI_LABEL_RE.sub("", doi, count=1))
    isbns, unread = _read_isbns(isbn)
    gaps = [("DOI", doi)] if doi.strip() and not key else []
    if unread:
        gaps.append(("ISBN", isbn))
    return key, isbns, [{"id": reference_id, "field": field, "value": value.strip()[:200]} for field, value in gaps]


def _sanitize_fts_query(raw: str) -> str:
    tokens = _WORD_RE.findall(_fts_normalize(raw))
    if not tokens:
        return ""
    # Quote every token as an FTS5 phrase + prefix wildcard to prevent syntax injection.
    return " ".join(f'"{tok}"*' for tok in tokens[:24])


def _semantic_features(text: str) -> collections.Counter[str]:
    norm_text = unicodedata.normalize("NFKC", text or "").casefold()
    words = [w for w in _WORD_RE.findall(norm_text) if len(w) >= 2]
    counts: collections.Counter[str] = collections.Counter()
    for w in words[:400]:
        counts["w:" + w] += 1
        if len(w) >= 5:
            # Character 4-grams capture German compounds and inflection offline.
            limit = min(len(w) - 3, 12)
            for i in range(limit):
                counts["g:" + w[i:i + 4]] += 1
    for i in range(min(len(words) - 1, 200)):
        counts["b:" + words[i] + "_" + words[i + 1]] += 1
    return counts


def _parse_one_to_n(root, section_name: str, *, strip_position: bool = False) -> dict[str, list[str]]:
    links: dict[str, list[str]] = collections.defaultdict(list)
    for row in root.findall(f"./{section_name}/*"):
        parts = [p.strip() for p in (row.text or "").split(";") if p.strip()]
        if len(parts) >= 2:
            left = parts[0]
            if strip_position:
                for raw_target in parts[1:]:
                    target = raw_target.split(":", 1)[0].strip()
                    if target:
                        links[left].append(target)
            else:
                links[left].extend(parts[1:])
    return links


def _person_display(el) -> str:
    last = (el.findtext("LastName") or "").strip()
    first = (el.findtext("FirstName") or "").strip()
    middle = (el.findtext("MiddleName") or "").strip()
    prefix = (el.findtext("Prefix") or "").strip()
    suffix = (el.findtext("Suffix") or "").strip()
    given = " ".join(p for p in (first, middle) if p)
    family = " ".join(p for p in (prefix, last, suffix) if p)
    if family and given:
        return f"{family}, {given}"
    return family or given


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE references_tbl (
            id TEXT PRIMARY KEY,
            reference_type TEXT NOT NULL,
            title TEXT NOT NULL,
            subtitle TEXT NOT NULL,
            year TEXT NOT NULL,
            edition TEXT NOT NULL,
            place TEXT NOT NULL,
            page_range TEXT NOT NULL,
            volume TEXT NOT NULL,
            number TEXT NOT NULL,
            doi TEXT NOT NULL,
            isbn TEXT NOT NULL,
            online_address TEXT NOT NULL,
            citation_key TEXT NOT NULL,
            abstract TEXT NOT NULL,
            notes TEXT NOT NULL,
            periodical TEXT NOT NULL,
            publishers TEXT NOT NULL,
            authors TEXT NOT NULL,
            editors TEXT NOT NULL,
            organizations TEXT NOT NULL,
            series TEXT NOT NULL,
            date TEXT NOT NULL,
            short_title TEXT NOT NULL,
            categories TEXT NOT NULL,
            keywords TEXT NOT NULL,
            groups TEXT NOT NULL,
            parent_id TEXT NOT NULL,
            relations_json TEXT NOT NULL,
            fields_json TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE references_fts USING fts5(
            ref_id UNINDEXED,
            title,
            subtitle,
            authors,
            editors,
            abstract,
            notes,
            keywords,
            categories,
            doi,
            isbn,
            year,
            periodical,
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TABLE knowledge_items (
            id TEXT PRIMARY KEY,
            reference_id TEXT NOT NULL,
            reference_title TEXT NOT NULL,
            item_type TEXT NOT NULL,
            quotation_type TEXT NOT NULL,
            page_range TEXT NOT NULL,
            core_statement TEXT NOT NULL,
            text TEXT NOT NULL,
            categories TEXT NOT NULL,
            keywords TEXT NOT NULL,
            groups TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE knowledge_items_fts USING fts5(
            ki_id UNINDEXED,
            reference_id UNINDEXED,
            core_statement,
            text,
            categories,
            keywords,
            page_range,
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TABLE categories (
            id TEXT PRIMARY KEY,
            parent_id TEXT NOT NULL,
            name TEXT NOT NULL,
            classification TEXT NOT NULL,
            position INTEGER NOT NULL,
            reference_count INTEGER NOT NULL,
            knowledge_item_count INTEGER NOT NULL
        );

        CREATE TABLE entities (
            kind TEXT NOT NULL,
            id TEXT NOT NULL,
            name TEXT NOT NULL,
            extra_json TEXT NOT NULL,
            PRIMARY KEY (kind, id)
        );
        CREATE INDEX idx_entities_kind_name ON entities(kind, name);

        CREATE TABLE semantic_docs (
            doc_id TEXT PRIMARY KEY,
            doc_type TEXT NOT NULL,
            ref_id TEXT NOT NULL,
            title TEXT NOT NULL,
            snippet TEXT NOT NULL
        );

        CREATE TABLE semantic_idf (
            term TEXT PRIMARY KEY,
            idf REAL NOT NULL
        );

        CREATE TABLE semantic_terms (
            term TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            weight REAL NOT NULL,
            PRIMARY KEY (term, doc_id)
        );
        CREATE INDEX idx_semantic_terms_term ON semantic_terms(term);
        """
    )


def build_index_from_snapshot(
    db_path: Path,
    snapshot_bytes: bytes,
    *,
    allowed_roots: tuple[Path, ...] | None = None,
    same_project=None,
    project_name: str = "",
    snapshot_source: str = "bridge-snapshot",
    publish_lock_path: Path | None = None,
    recheck_project=None,
) -> dict:
    """Parse validated CitaviExchangeData XML bytes and atomically build SQLite-FTS5 + semantic index."""
    if not isinstance(db_path, Path) or not db_path.is_absolute():
        raise BridgeError("absolute-index-path-required")
    roots = allowed_roots if allowed_roots is not None else (db_path.parent.resolve(),)
    # Pre-check confinement read-only; defer directory creation & staging until inside publish_lock_path.
    exact_confined(db_path, roots, exists=False)

    root = xml(snapshot_bytes, MAX_SNAPSHOT_BYTES)
    if root.tag != "CitaviExchangeData" or root.find("References") is None:
        raise BridgeError("invalid-snapshot-xml")
    conn_id = root.get("ConnectionIdentifier", "")
    if same_project is not None and not same_project(conn_id):
        raise BridgeError("snapshot-project-mismatch")

    snapshot_sha = hashlib.sha256(snapshot_bytes).hexdigest()
    indexed_utc = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    # 1. Lookup tables (preserve raw text so invisible characters remain detectable)
    persons: dict[str, dict] = {}
    for p in root.findall("./Persons/*"):
        pid = (p.get("id") or "").strip()
        if not pid:
            continue
        disp = _person_display(p)
        raw_first = p.findtext("FirstName") or ""
        raw_last = p.findtext("LastName") or ""
        raw_middle = p.findtext("MiddleName") or ""
        raw_prefix = p.findtext("Prefix") or ""
        raw_suffix = p.findtext("Suffix") or ""
        persons[pid] = {
            "id": pid,
            "name": disp,
            "firstName": raw_first.strip(),
            "abbreviation": p.findtext("Abbreviation") or "",
            "sex": {"0": "Unknown", "1": "Female", "2": "Male", "3": "Neutral"}.get(p.findtext("Sex") or "0", p.findtext("Sex")),
            "isOrganization": (p.findtext("IsOrganization") or str(not raw_first.strip())).lower() in ("true", "1"),
            "lastName": raw_last.strip(),
            "middleName": raw_middle.strip(),
            "prefix": raw_prefix.strip(),
            "suffix": raw_suffix.strip(),
            "rawFields": {
                k: v for k, v in (
                    ("FirstName", raw_first),
                    ("LastName", raw_last),
                    ("MiddleName", raw_middle),
                    ("Prefix", raw_prefix),
                    ("Suffix", raw_suffix),
                ) if v
            },
            "usage_count": 0,
        }

    periodicals: dict[str, dict] = {}
    for per in root.findall("./Periodicals/*"):
        pid = (per.get("id") or "").strip()
        if not pid:
            continue
        raw_name = per.findtext("Name") or ""
        periodicals[pid] = {
            "id": pid,
            "name": raw_name.strip(),
            "rawName": raw_name,
            "issn": (per.findtext("Issn") or per.findtext("ISSN") or "").strip(),
            "eissn": per.findtext("eISSN") or per.findtext("Eissn") or "",
            "standardAbbreviation": per.findtext("StandardAbbreviation") or "",
            "userAbbreviation1": per.findtext("UserAbbreviation1") or "",
            "userAbbreviation2": per.findtext("UserAbbreviation2") or "",
            "pagination": {"0": "Unknown", "1": "InFascicles", "2": "Annually"}.get(per.findtext("Pagination") or "0", per.findtext("Pagination")),
            "protected": (per.findtext("Protected") or "").lower() in ("true", "1"),
            "referenceCount": 0,
            "usage_count": 0,
        }

    publishers: dict[str, dict] = {}
    for pub in root.findall("./Publishers/*"):
        pid = (pub.get("id") or "").strip()
        if not pid:
            continue
        raw_name = pub.findtext("Name") or ""
        publishers[pid] = {
            "id": pid,
            "name": raw_name.strip(),
            "rawName": raw_name,
            "usage_count": 0,
        }

    series_titles: dict[str, dict] = {}
    for st in root.findall("./SeriesTitles/*"):
        sid = (st.get("id") or "").strip()
        if not sid:
            continue
        raw_name = st.findtext("Name") or ""
        series_titles[sid] = {
            "id": sid,
            "name": raw_name.strip(),
            "rawName": raw_name,
            "usage_count": 0,
        }

    keywords: dict[str, dict] = {}
    for kw in root.findall("./Keywords/*"):
        kid = (kw.get("id") or "").strip()
        if not kid:
            continue
        raw_name = kw.findtext("Name") or ""
        keywords[kid] = {
            "id": kid,
            "name": raw_name.strip(),
            "rawName": raw_name,
            "usage_count": 0,
        }

    groups: dict[str, dict] = {}
    for grp in root.findall("./Groups/*"):
        gid = (grp.get("id") or "").strip()
        if not gid:
            continue
        raw_name = grp.findtext("Name") or ""
        groups[gid] = {
            "id": gid,
            "name": raw_name.strip(),
            "rawName": raw_name,
            "usage_count": 0,
        }

    # Categories + parent hierarchy (supports ParentCategoryID and CategoryCategories OnetoN)
    cat_parent_map: dict[str, str] = {}
    for parent_id, children in _parse_one_to_n(root, "CategoryCategories").items():
        for cid in children:
            cat_parent_map[cid] = parent_id
    categories_raw: list[dict] = []
    categories_by_id: dict[str, dict] = {}
    for pos, cat in enumerate(root.findall("./Categories/*")):
        cid = (cat.get("id") or "").strip()
        if not cid:
            continue
        pid = (cat.findtext("ParentCategoryID") or cat_parent_map.get(cid, "")).strip()
        entry = {
            "id": cid,
            "parent_id": pid,
            "name": (cat.findtext("Name") or "").strip(),
            "classification": (cat.findtext("Classification") or "").strip(),
            "position": pos,
            "reference_count": 0,
            "knowledge_item_count": 0,
        }
        categories_raw.append(entry)
        categories_by_id[cid] = entry

    # Relationship maps
    ref_authors = _parse_one_to_n(root, "ReferenceAuthors")
    ref_editors = _parse_one_to_n(root, "ReferenceEditors")
    ref_organizations = _parse_one_to_n(root, "ReferenceOrganizations")
    ref_collaborators = _parse_one_to_n(root, "ReferenceCollaborators")
    ref_others_involved = _parse_one_to_n(root, "ReferenceOthersInvolved")
    ref_translators = _parse_one_to_n(root, "ReferenceTranslators")
    series_editors = _parse_one_to_n(root, "SeriesTitleEditors")
    series_publishers = _parse_one_to_n(root, "SeriesTitlePublishers")
    ref_publishers = _parse_one_to_n(root, "ReferencePublishers")
    ref_periodicals = _parse_one_to_n(root, "ReferencePeriodicals")
    ref_series_titles = _parse_one_to_n(root, "ReferenceSeriesTitles")
    ref_categories = _parse_one_to_n(root, "ReferenceCategories")
    ref_keywords = _parse_one_to_n(root, "ReferenceKeywords")
    ref_groups = _parse_one_to_n(root, "ReferenceGroups")
    ref_parents: dict[str, str] = {}
    for parent_id, children in _parse_one_to_n(root, "ReferenceReferences").items():
        for child_id in children:
            if child_id not in ref_parents:
                ref_parents[child_id] = parent_id

    for person_map in (
        ref_authors, ref_editors, ref_organizations,
        ref_collaborators, ref_others_involved, ref_translators, series_editors,
    ):
        for target_ids in person_map.values():
            for pid in target_ids:
                if pid in persons:
                    persons[pid]["usage_count"] += 1
    for pub_map in (ref_publishers, series_publishers):
        for target_ids in pub_map.values():
            for pid in target_ids:
                if pid in publishers:
                    publishers[pid]["usage_count"] += 1

    ki_ref_map: dict[str, str] = {}
    for rid, ki_ids in _parse_one_to_n(root, "ReferenceKnowledgeItems").items():
        for ki_id in ki_ids:
            ki_ref_map[ki_id] = rid
    # Citavi KnowledgeItemCategories encodes ordered category links as "categoryId:position" (or bare "categoryId").
    ki_categories = _parse_one_to_n(root, "KnowledgeItemCategories", strip_position=True)
    ki_keywords = _parse_one_to_n(root, "KnowledgeItemKeywords")
    ki_groups = _parse_one_to_n(root, "KnowledgeItemGroups")

    # 2. References
    ref_rows = []
    ref_titles: dict[str, str] = {}
    semantic_raw_docs: list[tuple[str, str, str, str, str, collections.Counter[str]]] = []

    for ref in root.find("References"):
        rid = (ref.get("id") or "").strip()
        if not rid:
            continue
        fields = {child.tag: (child.text or "") for child in ref}
        title = fields.get("Title", "")
        ref_titles[rid] = title
        subtitle = fields.get("Subtitle", "")
        year = fields.get("Year", "") or fields.get("YearResolved", "")
        date = fields.get("Date", "")
        short_title = fields.get("ShortTitle", "")
        edition = fields.get("Edition", "")
        place = fields.get("PlaceOfPublication", "")
        page_range = fields.get("PageRange", "")
        volume = fields.get("Volume", "")
        number = fields.get("Number", "")
        doi = fields.get("DOI", "") or fields.get("Doi", "")
        isbn = fields.get("ISBN", "") or fields.get("Isbn", "")
        online = fields.get("OnlineAddress", "")
        cite_key = fields.get("CitationKey", "")
        abstract = fields.get("Abstract", "")
        notes = fields.get("Notes", "") or fields.get("Evaluation", "")
        parent_id = fields.get("ParentReferenceID", "") or ref_parents.get(rid, "")

        per_id = fields.get("PeriodicalID", "") or (ref_periodicals.get(rid, [""])[0] if ref_periodicals.get(rid) else "")
        if per_id and per_id in periodicals:
            periodicals[per_id]["usage_count"] += 1
            periodicals[per_id]["referenceCount"] += 1
        per_name = periodicals.get(per_id, {}).get("name", "") if per_id else ""

        ser_id = fields.get("SeriesTitleID", "") or (ref_series_titles.get(rid, [""])[0] if ref_series_titles.get(rid) else "")
        if ser_id and ser_id in series_titles:
            series_titles[ser_id]["usage_count"] += 1
        ser_name = series_titles.get(ser_id, {}).get("name", "") if ser_id else ""

        pub_names = [publishers[i]["name"] for i in ref_publishers.get(rid, []) if i in publishers and publishers[i]["name"]]
        auth_names = [persons[i]["name"] for i in ref_authors.get(rid, []) if i in persons and persons[i]["name"]]
        ed_names = [persons[i]["name"] for i in ref_editors.get(rid, []) if i in persons and persons[i]["name"]]
        org_names = [persons[i]["name"] for i in ref_organizations.get(rid, []) if i in persons and persons[i]["name"]]

        cat_ids = list(dict.fromkeys(ref_categories.get(rid, [])))
        for cid in cat_ids:
            if cid in categories_by_id:
                categories_by_id[cid]["reference_count"] += 1
        cat_names = [categories_by_id[i]["name"] for i in cat_ids if i in categories_by_id and categories_by_id[i]["name"]]
        for kid in ref_keywords.get(rid, []):
            if kid in keywords:
                keywords[kid]["usage_count"] += 1
        for gid in ref_groups.get(rid, []):
            if gid in groups:
                groups[gid]["usage_count"] += 1
        kw_names = [keywords[i]["name"] for i in ref_keywords.get(rid, []) if i in keywords and keywords[i]["name"]]
        grp_names = [groups[i]["name"] for i in ref_groups.get(rid, []) if i in groups and groups[i]["name"]]

        authors_s = "; ".join(auth_names)
        editors_s = "; ".join(ed_names)
        orgs_s = "; ".join(org_names)
        publishers_s = "; ".join(pub_names)
        cats_s = "; ".join(cat_names)
        kws_s = "; ".join(kw_names)
        grps_s = "; ".join(grp_names)

        relations_json = json.dumps(
            {
                "authors": auth_names,
                "editors": ed_names,
                "organizations": org_names,
                "publishers": pub_names,
                "category_ids": cat_ids,
            },
            ensure_ascii=False,
            sort_keys=True,
        )

        ref_rows.append((
            rid, fields.get("ReferenceType", ""), title, subtitle, year, edition, place, page_range,
            volume, number, doi, isbn, online, cite_key, abstract, notes, per_name, publishers_s,
            authors_s, editors_s, orgs_s, ser_name, date, short_title,
            cats_s, kws_s, grps_s, parent_id, relations_json,
            json.dumps(fields, ensure_ascii=False, sort_keys=True),
        ))
        sem_text = " ".join(p for p in (title, subtitle, authors_s, orgs_s, abstract, notes, kws_s, cats_s, per_name, ser_name) if p)
        snippet = (abstract or subtitle or title)[:240]
        semantic_raw_docs.append((f"ref:{rid}", "reference", rid, title, snippet, _semantic_features(sem_text)))

    # 3. Knowledge items
    ki_rows = []
    for ki in root.findall("./KnowledgeItems/*"):
        kid = (ki.get("id") or "").strip()
        if not kid:
            continue
        rid = (ki.findtext("ReferenceID") or ki_ref_map.get(kid, "")).strip()
        core = ki.findtext("CoreStatement") or ""
        text = ki.findtext("Text") or ""
        itype = ki.findtext("KnowledgeItemType") or ""
        qtype = ki.findtext("QuotationType") or ""
        prange = ki.findtext("PageRange") or ""
        cat_ids = list(dict.fromkeys(ki_categories.get(kid, [])))
        for cid in cat_ids:
            if cid in categories_by_id:
                categories_by_id[cid]["knowledge_item_count"] += 1
        cat_names = [categories_by_id[i]["name"] for i in cat_ids if i in categories_by_id and categories_by_id[i]["name"]]
        for kid_kw in ki_keywords.get(kid, []):
            if kid_kw in keywords:
                keywords[kid_kw]["usage_count"] += 1
        for gid_grp in ki_groups.get(kid, []):
            if gid_grp in groups:
                groups[gid_grp]["usage_count"] += 1
        kw_names = [keywords[i]["name"] for i in ki_keywords.get(kid, []) if i in keywords and keywords[i]["name"]]
        grp_names = [groups[i]["name"] for i in ki_groups.get(kid, []) if i in groups and groups[i]["name"]]
        cats_s = "; ".join(cat_names)
        kws_s = "; ".join(kw_names)
        grps_s = "; ".join(grp_names)
        ki_rows.append((
            kid, rid, ref_titles.get(rid, ""), itype, qtype, prange, core, text, cats_s, kws_s, grps_s
        ))
        sem_text = " ".join(p for p in (core, text, cats_s, kws_s) if p)
        snippet = (text or core)[:240]
        semantic_raw_docs.append((f"ki:{kid}", "knowledge_item", rid, core or "(Wissenselement)", snippet, _semantic_features(sem_text)))

    # 4. Tasks & ReferenceLinks
    tasks_rows = []
    for section in ("Tasks", "TaskItems"):
        for t in root.findall(f"./{section}/*"):
            tid = (t.get("id") or "").strip()
            if not tid:
                continue
            tasks_rows.append((
                "tasks", tid, (t.findtext("Name") or "").strip(),
                json.dumps({
                    "reference_id": (t.findtext("ReferenceID") or "").strip(),
                    "state": (t.findtext("TaskState") or t.findtext("State") or "").strip(),
                    "importance": (t.findtext("Importance") or "").strip(),
                    "due_date": (t.findtext("DueDate") or "").strip(),
                    "assigned_to": (t.findtext("AssignedTo") or "").strip(),
                    "notes": t.findtext("Notes") or "",
                }, ensure_ascii=False, sort_keys=True),
            ))

    link_rows = []
    for lk in root.findall("./EntityLinks/*"):
        lid = (lk.get("id") or "").strip()
        if not lid:
            continue
        indication = (lk.findtext("Indication") or "").strip()
        src_id = (lk.findtext("SourceID") or "").strip()
        tgt_id = (lk.findtext("TargetID") or "").strip()
        if indication == "ReferenceLink" or (src_id in ref_titles and tgt_id in ref_titles):
            link_rows.append((
                "referenceLinks", lid, f"{src_id}->{tgt_id}",
                json.dumps({
                    "source_id": src_id,
                    "target_id": tgt_id,
                    "source_title": ref_titles.get(src_id, ""),
                    "target_title": ref_titles.get(tgt_id, ""),
                    "indication": indication,
                    "notes": lk.findtext("Notes") or "",
                }, ensure_ascii=False, sort_keys=True),
            ))

    # 5. Compute deterministic TF-IDF vectors for semantic search
    num_docs = max(len(semantic_raw_docs), 1)
    df: collections.Counter[str] = collections.Counter()
    for _, _, _, _, _, feats in semantic_raw_docs:
        for term in feats:
            df[term] += 1
    idf_map = {term: math.log((num_docs + 1.0) / (freq + 1.0)) + 1.0 for term, freq in df.items()}

    semantic_term_rows: list[tuple[str, str, float]] = []
    for doc_id, _, _, _, _, feats in semantic_raw_docs:
        raw_weights = {term: (1.0 + math.log(cnt)) * idf_map[term] for term, cnt in feats.items()}
        norm = math.sqrt(sum(w * w for w in raw_weights.values()))
        if norm > 0.0:
            # Keep top 120 highest-weight features per document to keep index compact & fast.
            top_items = sorted(raw_weights.items(), key=lambda kv: (-kv[1], kv[0]))[:120]
            top_norm = math.sqrt(sum(w * w for _, w in top_items))
            for term, w in top_items:
                semantic_term_rows.append((term, doc_id, w / top_norm))

    # 6. Build the SQLite index completely in-memory (:memory:) and serialize its immutable byte image BEFORE
    #    touching the Index directory, eliminating any SQLite-open pathname TOCTOU window.
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        _init_schema(conn)

        meta_items = {
            "schema_version": INDEX_SCHEMA_VERSION,
            "snapshot_sha256": snapshot_sha,
            "indexed_utc": indexed_utc,
            "connection_identifier": conn_id,
            "project_name": project_name,
            "snapshot_source": snapshot_source,
            "reference_count": str(len(ref_rows)),
            "knowledge_item_count": str(len(ki_rows)),
            "category_count": str(len(categories_raw)),
            "person_count": str(len(persons)),
            "task_count": str(len(tasks_rows)),
            "reference_link_count": str(len(link_rows)),
        }
        conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", list(meta_items.items()))
        conn.executemany(
            """INSERT INTO references_tbl VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
            )""",
            ref_rows,
        )
        conn.executemany(
            """INSERT INTO references_fts(
                ref_id, title, subtitle, authors, editors, abstract, notes,
                keywords, categories, doi, isbn, year, periodical
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r[0],
                    _fts_normalize(r[2]), _fts_normalize(r[3]), _fts_normalize(r[18]),
                    _fts_normalize(r[19]), _fts_normalize(r[14]), _fts_normalize(r[15]),
                    _fts_normalize(r[25]), _fts_normalize(r[24]), _fts_normalize(r[10]),
                    _fts_normalize(r[11]), _fts_normalize(r[4]), _fts_normalize(r[16]),
                )
                for r in ref_rows
            ],
        )
        conn.executemany("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?)", ki_rows)
        conn.executemany(
            """INSERT INTO knowledge_items_fts(
                ki_id, reference_id, core_statement, text, categories, keywords, page_range
            ) VALUES (?,?,?,?,?,?,?)""",
            [
                (
                    k[0], k[1],
                    _fts_normalize(k[6]), _fts_normalize(k[7]),
                    _fts_normalize(k[8]), _fts_normalize(k[9]), _fts_normalize(k[5]),
                )
                for k in ki_rows
            ],
        )
        conn.executemany(
            "INSERT INTO categories VALUES (?,?,?,?,?,?,?)",
            [(c["id"], c["parent_id"], c["name"], c["classification"], c["position"],
              c["reference_count"], c["knowledge_item_count"]) for c in categories_raw],
        )

        entity_rows = []
        for p in persons.values():
            entity_rows.append(("persons", p["id"], p["name"], json.dumps(p, ensure_ascii=False, sort_keys=True)))
        for per in periodicals.values():
            entity_rows.append(("periodicals", per["id"], per["name"], json.dumps(per, ensure_ascii=False, sort_keys=True)))
        for pub in publishers.values():
            entity_rows.append(("publishers", pub["id"], pub["name"], json.dumps(pub, ensure_ascii=False, sort_keys=True)))
        for st in series_titles.values():
            entity_rows.append(("seriesTitles", st["id"], st["name"], json.dumps(st, ensure_ascii=False, sort_keys=True)))
        for grp in groups.values():
            entity_rows.append(("groups", grp["id"], grp["name"], json.dumps(grp, ensure_ascii=False, sort_keys=True)))
        for kw in keywords.values():
            entity_rows.append(("keywords", kw["id"], kw["name"], json.dumps(kw, ensure_ascii=False, sort_keys=True)))
        entity_rows.extend(tasks_rows)
        entity_rows.extend(link_rows)
        conn.executemany("INSERT OR REPLACE INTO entities VALUES (?,?,?,?)", entity_rows)

        conn.executemany(
            "INSERT INTO semantic_docs VALUES (?,?,?,?,?)",
            [(d[0], d[1], d[2], d[3], d[4]) for d in semantic_raw_docs],
        )
        conn.executemany("INSERT INTO semantic_idf VALUES (?,?)", list(idf_map.items()))
        conn.executemany("INSERT INTO semantic_terms VALUES (?,?,?)", semantic_term_rows)
        conn.commit()
        db_bytes = conn.serialize()
        conn.close()
        conn = None
        lock_cm = ClientLock(publish_lock_path) if publish_lock_path is not None else contextlib.nullcontext()
        tmp: Path | None = None
        tmp_id: tuple[int, int] | None = None
        with lock_cm:
            final_check = recheck_project if callable(recheck_project) else same_project
            if final_check is not None and not final_check(conn_id):
                raise BridgeError("snapshot-project-mismatch")
            target = exact_confined(db_path, roots, exists=False)
            target.parent.mkdir(parents=True, exist_ok=True)
            target = exact_confined(db_path, roots, exists=False)
            tmp_name = f".{target.name}.{uuid.uuid4().hex}.tmp"
            tmp = exact_confined(target.with_name(tmp_name), roots, exists=False)
            try:
                with tmp.open("xb") as out_f:
                    st_tmp = os.fstat(out_f.fileno())
                    tmp_id = (st_tmp.st_dev, st_tmp.st_ino)
                    out_f.write(db_bytes)
                    out_f.flush()
                    os.fsync(out_f.fileno())
                verified_tmp = exact_confined(tmp, roots, exists=True)
                st_pub = os.lstat(verified_tmp)
                if (st_pub.st_dev, st_pub.st_ino) != tmp_id:
                    raise BridgeError("path-outside-allowed-roots")
                target = exact_confined(db_path, roots, exists=False)
                os.replace(verified_tmp, target)
                tmp_id = None
            finally:
                if tmp is not None and tmp_id is not None:
                    try:
                        verified_cleanup = exact_confined(tmp, roots, exists=True)
                        st_clean = os.lstat(verified_cleanup)
                        if (st_clean.st_dev, st_clean.st_ino) == tmp_id:
                            verified_cleanup.unlink(missing_ok=True)
                    except (BridgeError, FileNotFoundError, OSError):
                        pass
    except BaseException:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        raise

    return {
        "index_path": str(target),
        **schema_fields(meta_items["schema_version"]),
        "snapshot_sha256": snapshot_sha,
        "indexed_utc": indexed_utc,
        "reference_count": len(ref_rows),
        "knowledge_item_count": len(ki_rows),
        "category_count": len(categories_raw),
        "person_count": len(persons),
        "task_count": len(tasks_rows),
        "reference_link_count": len(link_rows),
    }


def schema_fields(version: str | None) -> dict:
    """Only return bounded numeric versions. Never echo arbitrary meta values."""
    actual = int(version) if isinstance(version, str) and re.fullmatch(r"0|[1-9][0-9]{0,8}", version) else None
    return {"index_schema_version": actual, "index_expected_schema_version": int(INDEX_SCHEMA_VERSION),
            "index_schema_current": version == INDEX_SCHEMA_VERSION}


def missing_index() -> dict:
    return {**schema_fields(None), "index_present": False, "index_stale": True,
            "index_stale_warning": "Kein nutzbarer Literaturindex. Projektbindung prüfen und sync_index aufrufen."}


class SnapshotIndex:
    """Read-only query interface over a local citavi-index.sqlite3 database."""

    def __init__(
        self,
        db_path: Path,
        *,
        allowed_roots: tuple[Path, ...] | None = None,
        expected_project_matcher=None,
    ):
        if not isinstance(db_path, Path) or not db_path.is_absolute():
            raise BridgeError("absolute-index-path-required")
        self.db_path = db_path
        self.allowed_roots = allowed_roots if allowed_roots is not None else (db_path.parent.resolve(),)
        self.expected_project_matcher = expected_project_matcher

    def _resolved_existing(self) -> Path:
        try:
            path = exact_confined(self.db_path, self.allowed_roots, exists=True)
        except FileNotFoundError as exc:
            raise BridgeError("index-not-built") from exc
        if not path.is_file():
            raise BridgeError("index-not-built")
        return path

    def exists(self) -> bool:
        try:
            self._resolved_existing()
            return True
        except BridgeError:
            return False

    def needs_sync(self) -> bool:
        """Return True if the index file is absent or uses an older schema version."""
        try:
            with self._connect() as conn:
                self._read_meta(conn)
            return False
        except BridgeError as exc:
            if exc.code in ("index-not-built", "index-schema-mismatch"):
                return True
            raise

    @contextlib.contextmanager
    def _connect(self):
        path = self._resolved_existing()
        # Open strictly read-only via SQLite URI and always close handle on exit (Windows-safe).
        uri = path.as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.create_function("py_casefold", 1, _unicode_fold, deterministic=True)
            conn.create_function("py_contains", 2, _unicode_contains, deterministic=True)
        except sqlite3.Error as exc:
            raise BridgeError("index-corrupt-or-unreadable") from exc
        try:
            yield conn
        finally:
            conn.close()

    def _read_meta(self, conn: sqlite3.Connection, *, report_schema: bool = False) -> dict[str, str]:
        try:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
        except sqlite3.Error as exc:
            raise BridgeError("index-corrupt-or-unreadable") from exc
        meta = {r["key"]: r["value"] for r in rows}
        if len(meta) != len(rows):
            raise BridgeError("index-corrupt-or-unreadable")
        if meta.get("schema_version") != INDEX_SCHEMA_VERSION and not report_schema:
            raise BridgeError("index-schema-mismatch")
        if meta.get("schema_version") == INDEX_SCHEMA_VERSION and not meta.get("snapshot_sha256"):
            raise BridgeError("index-schema-mismatch")
        if self.expected_project_matcher is not None:
            conn_id = (meta.get("connection_identifier") or "").strip()
            if not conn_id or not self.expected_project_matcher(conn_id):
                raise BridgeError("index-project-mismatch")
        return meta

    def freshness_control(self, meta: dict[str, str] | None = None) -> dict:
        if meta is None:
            with self._connect() as conn:
                meta = self._read_meta(conn)
        indexed_utc = meta.get("indexed_utc", "")
        age_seconds: int | None = None
        if indexed_utc:
            try:
                ts = datetime.fromisoformat(indexed_utc.replace("Z", "+00:00"))
                age_seconds = max(0, int((datetime.now(timezone.utc) - ts).total_seconds()))
            except ValueError:
                age_seconds = None
        ctrl = {
            "readScope": "local-sqlite-index",
            "data_freshness": "snapshot-index-not-live",
            "remoteVerified": False,
            "index_snapshot_sha256": meta.get("snapshot_sha256", ""),
            "index_indexed_utc": indexed_utc,
            "index_age_seconds": age_seconds,
        }
        if age_seconds is not None and age_seconds >= 4 * 3600:
            hours = round(age_seconds / 3600.0, 1)
            ctrl["index_stale"] = True
            ctrl["index_stale_warning"] = (
                f"Der lokale Snapshot-Index ist ca. {hours} Stunden alt. "
                "Neu in Citavi angelegte oder geaenderte Titel fehlen moeglicherweise; "
                "bei Zweifeln zuerst sync_index ausfuehren."
            )
        return ctrl

    def index_status(self) -> dict:
        """Non-throwing index age summary for bridge_status."""
        try:
            info, _ = self.status(report_schema=True)
            return {k: v for k, v in info.items() if k.startswith("index_")}
        except (BridgeError, OSError, ValueError, TypeError, sqlite3.Error):
            return missing_index()

    def audit_dissertation_checklist(self) -> tuple[dict, dict]:
        """Dissertation checklist: CourtDecision, StatuteOrRegulation, and titles missing author/year/place."""
        with self._connect() as conn:
            meta = self._read_meta(conn)
            rows = conn.execute(
                """SELECT id, reference_type, title, year, date, place, parent_id,
                          authors, editors, organizations
                   FROM references_tbl
                   ORDER BY title ASC, id ASC"""
            ).fetchall()

        by_id = {r["id"]: r for r in rows}

        def _has_effective_year(row) -> bool:
            seen: set[str] = set()
            cur = row
            for _ in range(4):
                if cur is None:
                    return False
                if (cur["year"] or "").strip() or (cur["date"] or "").strip():
                    return True
                pid = (cur["parent_id"] or "").strip()
                if not pid or pid in seen:
                    return False
                seen.add(pid)
                cur = by_id.get(pid)
            return False

        def _brief(r) -> dict:
            return {
                "id": r["id"],
                "reference_type": r["reference_type"] or "",
                "title": r["title"] or "",
                "year": (r["year"] or r["date"] or "").strip(),
                "place": (r["place"] or "").strip(),
                "authors": (r["authors"] or "").strip(),
                "editors": (r["editors"] or "").strip(),
                "organizations": (r["organizations"] or "").strip(),
            }

        court_decisions: list[dict] = []
        statutes: list[dict] = []
        missing_author: list[dict] = []
        missing_year: list[dict] = []
        missing_place: list[dict] = []

        for r in rows:
            rtype = (r["reference_type"] or "").strip()
            brief = _brief(r)
            if rtype == "CourtDecision":
                court_decisions.append(brief)
                if not _has_effective_year(r):
                    missing_year.append(brief)
                continue
            if rtype == "StatuteOrRegulation":
                statutes.append(brief)
                if not _has_effective_year(r):
                    missing_year.append(brief)
                continue
            has_creator = bool(brief["authors"] or brief["editors"] or brief["organizations"])
            if not has_creator:
                missing_author.append(brief)
            if not _has_effective_year(r):
                missing_year.append(brief)
            if not brief["place"]:
                missing_place.append(brief)

        data = {
            "total_references": len(rows),
            "counts": {
                "court_decisions": len(court_decisions),
                "statutes_or_regulations": len(statutes),
                "missing_author": len(missing_author),
                "missing_year": len(missing_year),
                "missing_place": len(missing_place),
            },
            "court_decisions": court_decisions,
            "statutes_or_regulations": statutes,
            "missing_author": missing_author,
            "missing_year": missing_year,
            "missing_place": missing_place,
        }
        return self.freshness_control(meta), data

    def find_import_duplicates(self, records: list[dict]) -> list[dict]:
        """Check candidate import records (title/doi/isbn/year) against local snapshot index."""
        if not self.exists():
            return []
        with self._connect() as conn:
            self._read_meta(conn)  # Enforce project binding & schema version (fail closed!)
            rows = conn.execute(
                "SELECT id, reference_type, title, year, doi, isbn FROM references_tbl"
            ).fetchall()

        def identifiers(doi: str, isbn: str) -> tuple[set[str], set[str]]:
            # Read as in find_duplicates. The plain spelling stays a key, so an unreadable value still finds its equal.
            key, isbns, _ = read_identifiers("", doi, isbn)
            return ({key, doi.strip().lower()} - {""},
                    (isbns | {re.sub(r"[^0-9Xx]", "", isbn).upper()}) - {""})

        by_doi: dict[str, list[dict]] = {}
        by_isbn: dict[str, list[dict]] = {}
        by_title: dict[str, list[dict]] = {}
        for r in rows:
            item = {"id": r["id"], "title": r["title"] or "", "year": r["year"] or "", "reference_type": r["reference_type"] or ""}
            dois, isbns = identifiers(r["doi"] or "", r["isbn"] or "")
            for doi in dois:
                by_doi.setdefault(doi, []).append(item)
            for isbn in isbns:
                by_isbn.setdefault(isbn, []).append(item)
            tkey = _unicode_fold(re.sub(r"\s+", " ", (r["title"] or "").strip()))
            if tkey:
                by_title.setdefault(tkey, []).append(item)
        hits: list[dict] = []
        for idx, rec in enumerate(records):
            fields = rec.get("fields") or {}
            matches: list[dict] = []
            seen_ids: set[str] = set()
            dois, isbns = identifiers(fields.get("Doi") or "", fields.get("Isbn") or "")
            for doi in sorted(dois):
                for m in by_doi.get(doi, ()):
                    if m["id"] not in seen_ids:
                        seen_ids.add(m["id"])
                        matches.append({**m, "match_by": "doi"})
            for isbn in sorted(isbns):
                for m in by_isbn.get(isbn, ()):
                    if m["id"] not in seen_ids:
                        seen_ids.add(m["id"])
                        matches.append({**m, "match_by": "isbn"})
            tkey = _unicode_fold(re.sub(r"\s+", " ", (fields.get("Title") or "").strip()))
            if tkey and tkey in by_title:
                for m in by_title[tkey]:
                    if m["id"] not in seen_ids:
                        seen_ids.add(m["id"])
                        matches.append({**m, "match_by": "title"})
            if matches:
                hits.append({
                    "entry_index": idx,
                    "candidate_title": fields.get("Title", ""),
                    "matches": matches,
                })
        return hits

    def status(self, *, report_schema: bool = False) -> tuple[dict, dict]:
        if not self.exists():
            return (
                {"readScope": "local-sqlite-index", "data_freshness": "index-not-built",
                 "remoteVerified": False, **missing_index()},
                {"exists": False, "index_path": str(self.db_path), **schema_fields(None)},
            )
        with self._connect() as conn:
            meta = self._read_meta(conn, report_schema=report_schema)
        schema = schema_fields(meta.get("schema_version"))
        if not schema["index_schema_current"]:
            # This is a diagnostic only. No counts, hashes or rows from an unknown schema.
            expected = schema["index_expected_schema_version"]
            actual = schema["index_schema_version"]
            warning = (f"Der Literaturindex hat Schema {actual}, erwartet wird {expected}."
                       if actual is not None else f"Unbekanntes Indexschema, erwartet wird {expected}.")
            if actual is not None and actual > expected:
                warning += " Prüfe zuerst die Version der Erweiterung."
            else:
                warning += " Rufe sync_index mit der verbundenen Brücke auf."
            return ({"readScope": "local-sqlite-index", "data_freshness": "index-schema-mismatch",
                     "remoteVerified": False, "index_present": True, "index_stale": True,
                     "index_stale_warning": warning, **schema},
                    {"exists": True, "index_path": str(self.db_path), **schema})
        ctrl = self.freshness_control(meta)
        ctrl.update(index_present=True, **schema)
        ctrl.setdefault("index_stale", False)
        data = {
            **schema,
            "exists": True,
            "index_path": str(self.db_path),
            "snapshot_sha256": meta.get("snapshot_sha256", ""),
            "indexed_utc": meta.get("indexed_utc", ""),
            "snapshot_source": meta.get("snapshot_source", ""),
            "reference_count": int(meta.get("reference_count", "0")),
            "knowledge_item_count": int(meta.get("knowledge_item_count", "0")),
            "category_count": int(meta.get("category_count", "0")),
            "person_count": int(meta.get("person_count", "0")),
            "task_count": int(meta.get("task_count", "0")),
            "reference_link_count": int(meta.get("reference_link_count", "0")),
        }
        return ctrl, data

    def search_references(
        self,
        query: str = "",
        *,
        author: str = "",
        year: str = "",
        reference_type: str = "",
        category: str = "",
        keyword: str = "",
        group: str = "",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[dict, dict]:
        if type(limit) is not int or not 1 <= limit <= 200:
            raise BridgeError("invalid-limit")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            where: list[str] = []
            params: list = []
            fts = _sanitize_fts_query(query)
            if fts:
                sql_from = "references_tbl r JOIN references_fts f ON f.ref_id = r.id"
                where.append("references_fts MATCH ?")
                params.append(fts)
                order_by = "bm25(references_fts), r.year DESC, r.title ASC"
            else:
                sql_from = "references_tbl r"
                order_by = "r.year DESC, r.title ASC"
            if author.strip():
                where.append("(py_contains(r.authors, ?) OR py_contains(r.editors, ?))")
                needle = author.strip()
                params.extend([needle, needle])
            if year.strip():
                where.append("r.year = ?")
                params.append(year.strip())
            if reference_type.strip():
                where.append("py_casefold(r.reference_type) = ?")
                params.append(_unicode_fold(reference_type.strip()))
            if category.strip():
                where.append("py_contains(r.categories, ?)")
                params.append(category.strip())
            if keyword.strip():
                where.append("py_contains(r.keywords, ?)")
                params.append(keyword.strip())
            if group.strip():
                where.append("py_contains(r.groups, ?)")
                params.append(group.strip())

            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute(f"SELECT COUNT(*) FROM {sql_from}{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"""SELECT r.id, r.reference_type, r.title, r.subtitle, r.year, r.authors, r.editors,
                           r.periodical, r.doi, r.isbn, r.categories, r.keywords, r.groups, r.citation_key
                    FROM {sql_from}{where_sql}
                    ORDER BY {order_by}
                    LIMIT ? OFFSET ?""",
                [*params, limit, offset],
            ).fetchall()
            items = [dict(r) for r in rows]
        ctrl = self.freshness_control(meta)
        ctrl.update({"offset": offset, "limit": limit, "total": total})
        return ctrl, {"references": items}

    def list_references_full(
        self,
        *,
        fields: list[str] | None = None,
        filter: dict | None = None,
        limit: int = 250,
        offset: int = 0,
    ) -> tuple[dict, dict]:
        """Return compact full-metadata reference objects with resolved names and empty fields omitted."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise BridgeError("invalid-limit")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        if fields is None:
            selected_fields = LIST_REFERENCES_FULL_FIELDS
        else:
            if not isinstance(fields, list) or not fields:
                raise BridgeError("invalid-fields")
            if any(type(f) is not str or f not in LIST_REFERENCES_FULL_FIELDS for f in fields):
                raise BridgeError("invalid-fields")
            ordered = list(dict.fromkeys(["id", *fields]))
            selected_fields = tuple(ordered)

        active_filter: dict = {}
        if filter is not None:
            if not isinstance(filter, dict):
                raise BridgeError("invalid-filter")
            for k, v in filter.items():
                expected_type = ALLOWED_LIST_FULL_FILTERS.get(k)
                if expected_type is None or type(v) is not expected_type:
                    raise BridgeError("invalid-filter")
                active_filter[k] = v

        with self._connect() as conn:
            meta = self._read_meta(conn)
            rows = conn.execute(
                """SELECT id, reference_type, title, subtitle, year, date, edition, place,
                          page_range, volume, number, doi, isbn, periodical, series,
                          short_title, parent_id, authors, editors, organizations, publishers,
                          relations_json
                   FROM references_tbl
                   ORDER BY year DESC, title ASC, id ASC"""
            ).fetchall()

        by_id = {r["id"]: r for r in rows}

        def _has_effective_year(row) -> bool:
            seen: set[str] = set()
            cur = row
            for _ in range(4):
                if cur is None:
                    return False
                if (cur["year"] or "").strip() or (cur["date"] or "").strip():
                    return True
                pid = (cur["parent_id"] or "").strip()
                if not pid or pid in seen:
                    return False
                seen.add(pid)
                cur = by_id.get(pid)
            return False

        # Pre-parse reference_type filter (supports single or comma-separated values)
        want_types: set[str] | None = None
        if "reference_type" in active_filter and active_filter["reference_type"].strip():
            want_types = {
                _unicode_fold(tok.strip())
                for tok in active_filter["reference_type"].split(",")
                if tok.strip()
            }
        want_year = active_filter.get("year", "").strip() if "year" in active_filter else ""
        want_query = _unicode_fold(active_filter.get("query", "").strip()) if "query" in active_filter else ""

        matched_rows = []
        for r in rows:
            if want_types is not None and _unicode_fold(r["reference_type"]) not in want_types:
                continue
            if want_year and (r["year"] or "").strip() != want_year:
                continue
            if "missing_year" in active_filter:
                if (not _has_effective_year(r)) != active_filter["missing_year"]:
                    continue
            if "has_isbn" in active_filter:
                if bool((r["isbn"] or "").strip()) != active_filter["has_isbn"]:
                    continue
            if "has_doi" in active_filter:
                if bool((r["doi"] or "").strip()) != active_filter["has_doi"]:
                    continue
            if "has_parent" in active_filter:
                if bool((r["parent_id"] or "").strip()) != active_filter["has_parent"]:
                    continue
            if "missing_authors" in active_filter:
                no_creator = not (
                    (r["authors"] or "").strip()
                    or (r["editors"] or "").strip()
                    or (r["organizations"] or "").strip()
                )
                if no_creator != active_filter["missing_authors"]:
                    continue
            if "missing_place" in active_filter:
                no_place = not (r["place"] or "").strip()
                if no_place != active_filter["missing_place"]:
                    continue
            if want_query:
                haystack = " ".join(
                    (
                        r["title"] or "",
                        r["subtitle"] or "",
                        r["authors"] or "",
                        r["editors"] or "",
                        r["organizations"] or "",
                        r["periodical"] or "",
                        r["series"] or "",
                        r["publishers"] or "",
                        r["isbn"] or "",
                        r["doi"] or "",
                        r["year"] or "",
                    )
                )
                if want_query not in _unicode_fold(haystack):
                    continue
            matched_rows.append(r)

        total = len(matched_rows)
        page = matched_rows[offset : offset + limit]
        items: list[dict] = []
        for r in page:
            rels = json.loads(r["relations_json"]) if r["relations_json"] else {}
            pid = (r["parent_id"] or "").strip()
            parent_obj: dict | None = None
            if pid:
                prow = by_id.get(pid)
                parent_short = ""
                if prow is not None:
                    parent_short = (prow["short_title"] or "").strip() or (prow["title"] or "").strip()
                parent_obj = {"id": pid, **({"short_title": parent_short} if parent_short else {})}

            full_values: dict[str, object] = {
                "id": r["id"],
                "reference_type": (r["reference_type"] or "").strip(),
                "authors": rels.get("authors") or [],
                "editors": rels.get("editors") or [],
                "organizations": rels.get("organizations") or [],
                "title": (r["title"] or "").strip(),
                "subtitle": (r["subtitle"] or "").strip(),
                "year": (r["year"] or "").strip(),
                "date": (r["date"] or "").strip(),
                "edition": (r["edition"] or "").strip(),
                "place": (r["place"] or "").strip(),
                "publishers": rels.get("publishers") or [],
                "series": (r["series"] or "").strip(),
                "volume": (r["volume"] or "").strip(),
                "number": (r["number"] or "").strip(),
                "isbn": (r["isbn"] or "").strip(),
                "doi": (r["doi"] or "").strip(),
                "periodical": (r["periodical"] or "").strip(),
                "page_range": (r["page_range"] or "").strip(),
                "parent": parent_obj,
            }
            compact: dict[str, object] = {"id": r["id"]}
            for fname in selected_fields:
                if fname == "id":
                    continue
                val = full_values[fname]
                if val is None or val == "" or val == []:
                    continue
                compact[fname] = val
            items.append(compact)

        ctrl = self.freshness_control(meta)
        ctrl.update({
            "total": total,
            "offset": offset,
            "limit": limit,
            "returned": len(items),
            "has_more": (offset + len(items)) < total,
        })
        return ctrl, {"references": items}

    def get_reference_detail(self, reference_id: str) -> tuple[dict, dict]:
        if type(reference_id) is not str or not reference_id.strip():
            raise BridgeError("invalid-reference-id")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            row = conn.execute("SELECT * FROM references_tbl WHERE id = ?", (reference_id.strip(),)).fetchone()
            if row is None:
                raise BridgeError("reference-not-found")
            ki_rows = conn.execute(
                """SELECT id, item_type, quotation_type, page_range, core_statement, text, categories, keywords
                   FROM knowledge_items WHERE reference_id = ?""",
                (row["id"],),
            ).fetchall()
            detail = dict(row)
            detail.pop("relations_json", None)
            detail["fields"] = json.loads(detail.pop("fields_json"))
            detail["knowledge_items"] = [dict(k) for k in ki_rows]
        return self.freshness_control(meta), detail

    def search_knowledge_items(
        self,
        query: str = "",
        *,
        reference_id: str = "",
        category: str = "",
        quotation_type: str = "",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[dict, dict]:
        if type(limit) is not int or not 1 <= limit <= 200:
            raise BridgeError("invalid-limit")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            where: list[str] = []
            params: list = []
            fts = _sanitize_fts_query(query)
            if fts:
                sql_from = "knowledge_items k JOIN knowledge_items_fts f ON f.ki_id = k.id"
                where.append("knowledge_items_fts MATCH ?")
                params.append(fts)
                order_by = "bm25(knowledge_items_fts), k.core_statement ASC"
            else:
                sql_from = "knowledge_items k"
                order_by = "k.reference_title ASC, k.page_range ASC"
            if reference_id.strip():
                where.append("k.reference_id = ?")
                params.append(reference_id.strip())
            if category.strip():
                where.append("py_contains(k.categories, ?)")
                params.append(category.strip())
            if quotation_type.strip():
                where.append("py_casefold(k.quotation_type) = ?")
                params.append(_unicode_fold(quotation_type.strip()))
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute(f"SELECT COUNT(*) FROM {sql_from}{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"""SELECT k.id, k.reference_id, k.reference_title, k.item_type, k.quotation_type,
                           k.page_range, k.core_statement, k.text, k.categories, k.keywords, k.groups
                    FROM {sql_from}{where_sql}
                    ORDER BY {order_by}
                    LIMIT ? OFFSET ?""",
                [*params, limit, offset],
            ).fetchall()
            items = [dict(r) for r in rows]
        ctrl = self.freshness_control(meta)
        ctrl.update({"offset": offset, "limit": limit, "total": total})
        return ctrl, {"knowledge_items": items}

    def list_categories_tree(self) -> tuple[dict, dict]:
        with self._connect() as conn:
            meta = self._read_meta(conn)
            rows = conn.execute("SELECT * FROM categories ORDER BY position ASC").fetchall()
        nodes = {
            r["id"]: {
                "id": r["id"],
                "name": r["name"],
                "classification": r["classification"],
                "reference_count": r["reference_count"],
                "knowledge_item_count": r["knowledge_item_count"],
                "children": [],
            }
            for r in rows
        }
        roots = []
        for r in rows:
            pid = r["parent_id"]
            if pid and pid in nodes and pid != r["id"]:
                nodes[pid]["children"].append(nodes[r["id"]])
            else:
                roots.append(nodes[r["id"]])
        ctrl = self.freshness_control(meta)
        ctrl["total_categories"] = len(rows)
        return ctrl, {"categories": roots}

    def list_uncategorized(self, *, kind: str = "references", limit: int = 50, offset: int = 0) -> tuple[dict, dict]:
        if kind not in ("references", "knowledge_items"):
            raise BridgeError("invalid-uncategorized-kind")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise BridgeError("invalid-limit")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            if kind == "references":
                total = conn.execute("SELECT COUNT(*) FROM references_tbl WHERE trim(categories) = ''").fetchone()[0]
                rows = conn.execute(
                    """SELECT id, reference_type, title, year, authors
                       FROM references_tbl WHERE trim(categories) = ''
                       ORDER BY year DESC, title ASC LIMIT ? OFFSET ?""",
                    (limit, offset),
                ).fetchall()
            else:
                total = conn.execute("SELECT COUNT(*) FROM knowledge_items WHERE trim(categories) = ''").fetchone()[0]
                rows = conn.execute(
                    """SELECT id, reference_id, reference_title, item_type, quotation_type, page_range, core_statement
                       FROM knowledge_items WHERE trim(categories) = ''
                       ORDER BY reference_title ASC, page_range ASC LIMIT ? OFFSET ?""",
                    (limit, offset),
                ).fetchall()
            items = [dict(r) for r in rows]
        ctrl = self.freshness_control(meta)
        ctrl.update({"kind": kind, "offset": offset, "limit": limit, "total": total})
        return ctrl, {"items": items}

    def list_entities(self, kind: str, *, query: str = "", limit: int = 50, offset: int = 0) -> tuple[dict, dict]:
        if kind not in INDEX_ENTITY_KINDS:
            raise BridgeError("saved-searches-live-only" if kind == "savedSearches" else "invalid-entity-kind")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise BridgeError("invalid-limit")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            where = ["kind = ?"]
            params: list = [kind]
            if query.strip():
                where.append("(py_contains(name, ?) OR py_contains(extra_json, ?))")
                needle = query.strip()
                params.extend([needle, needle])
            where_sql = " WHERE " + " AND ".join(where)
            total = conn.execute(f"SELECT COUNT(*) FROM entities{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT id, name, extra_json FROM entities{where_sql} ORDER BY name ASC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            items = [{"id": r["id"], "name": r["name"], **json.loads(r["extra_json"])} for r in rows]
        ctrl = self.freshness_control(meta)
        ctrl.update({"kind": kind, "offset": offset, "limit": limit, "total": total})
        return ctrl, {"entities": items}

    def audit_citation_readiness(self, *, limit: int = 100) -> tuple[dict, dict]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise BridgeError("invalid-limit")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            rows = [dict(r) for r in conn.execute(
                """SELECT id, reference_type, title, year, date, place, periodical, publishers,
                          authors, editors, organizations, parent_id
                   FROM references_tbl ORDER BY title ASC, id ASC"""
            )]
        from .project_check import required_gaps

        fields = {"Titel": "Title", "Jahr": "Year", "Zeitschrift": "Periodical",
                  "Verfasser/Hrsg.": "Authors/Editors/Organizations", "Verlag/Ort": "Publishers/PlaceOfPublication"}
        gaps = required_gaps(rows)
        incomplete = [
            {"id": r["id"], "reference_type": r["reference_type"], "title": r["title"], "year": r["year"],
             "missing_fields": [fields[k] for k in gaps[r["id"]]]}
            for r in rows if r["id"] in gaps
        ][:limit]
        ready_count = len(rows) - len(gaps)
        total = len(rows)
        ctrl = self.freshness_control(meta)
        ctrl.update({"total_references": total, "ready_count": ready_count, "incomplete_count": total - ready_count})
        return ctrl, {
            "total_references": total,
            "ready_count": ready_count,
            "incomplete_count": total - ready_count,
            "readiness_ratio": round(ready_count / total, 4) if total else 1.0,
            "incomplete": incomplete,
        }

    def find_duplicates_in_index(self, *, limit: int = 100) -> tuple[dict, dict]:
        """Bounded-memory bucketed duplicate candidate detection (DOI, ISBN-13, normalized title).

        Streams the exact top-`limit` (L) candidate pairs ordered by `(-len(evidence), left_id, right_id)`
        via per-tier min-heaps without materializing O(K^2) pairs inside large buckets.
        Structural auxiliary memory is O(N + M + L) (plus text payload), where N is the number of
        references, M is the total count of valid ISBN assignments across references, and L = limit
        (collapsing to O(N + L) for bounded ISBNs per reference). Exact multi-ISBN pair counting via
        signature compression avoids pair materialization; in the pathological worst case of many
        distinct multi-ISBN signatures sharing a common ISBN, counting time can grow quadratically in
        the number of those distinct signatures.
        """
        if type(limit) is not int or not 1 <= limit <= 500:
            raise BridgeError("invalid-limit")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            rows = conn.execute(
                "SELECT id, title, doi, isbn FROM references_tbl ORDER BY id ASC"
            ).fetchall()

        by_doi: dict[str, list[dict]] = collections.defaultdict(list)
        by_isbn: dict[str, list[dict]] = collections.defaultdict(list)
        by_title: dict[str, list[dict]] = collections.defaultdict(list)
        by_doi_isbn: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        by_doi_title: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        by_isbn_title: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        by_doi_isbn_title: dict[tuple[str, str, str], list[dict]] = collections.defaultdict(list)
        isbn_records: list[dict] = []
        unreadable: list[dict] = []

        for r in rows:
            d, valid_isbns_raw, gaps = read_identifiers(r["id"], r["doi"], r["isbn"])
            unreadable += gaps
            isbns = frozenset(valid_isbns_raw)
            tk = normalize(r["title"]) or ""
            if not d and not isbns and not tk:
                continue
            rec = {"id": r["id"], "title": r["title"], "doi_key": d, "isbn_keys": isbns, "title_key": tk}
            if d:
                by_doi[d].append(rec)
            if isbns:
                isbn_records.append(rec)
                for ib in isbns:
                    by_isbn[ib].append(rec)
            if tk:
                by_title[tk].append(rec)
            if d and tk:
                by_doi_title[(d, tk)].append(rec)
            if d and isbns:
                for ib in isbns:
                    by_doi_isbn[(d, ib)].append(rec)
            if isbns and tk:
                for ib in isbns:
                    by_isbn_title[(ib, tk)].append(rec)
            if d and isbns and tk:
                for ib in isbns:
                    by_doi_isbn_title[(d, ib, tk)].append(rec)

        def _pair_evidence(a: dict, b: dict) -> list[str]:
            ev: list[str] = []
            if a["doi_key"] and a["doi_key"] == b["doi_key"]:
                ev.append("same-valid-doi")
            if a["isbn_keys"] and b["isbn_keys"] and (a["isbn_keys"] & b["isbn_keys"]):
                ev.append("same-valid-isbn")
            if a["title_key"] and a["title_key"] == b["title_key"]:
                ev.append("same-normalized-title")
            return ev

        candidates: list[dict] = []
        seen_pairs: set[tuple[str, str]] = set()
        target_collect = limit + 1  # collect at most 1 extra pair to detect truncation exactly

        tiers: tuple[tuple[dict, ...], ...] = (
            (by_doi_isbn_title,),
            (by_doi_isbn, by_doi_title, by_isbn_title),
            (by_doi, by_isbn, by_title),
        )
        for tier_dicts in tiers:
            if len(candidates) >= target_collect:
                break
            active_buckets: list[list[dict]] = []
            for bucket_map in tier_dicts:
                for members in bucket_map.values():
                    if len(members) >= 2:
                        active_buckets.append(members)
            if not active_buckets:
                continue
            # Each bucket is already sorted by id ASC (from SQL ORDER BY id ASC).
            # Two-child DAG over upper triangle (0 <= i < j < m) emits every pair in exact
            # lexicographical (left_id, right_id) order with O(buckets + popped) heap memory.
            heap: list[tuple[str, str, int, int, int]] = []
            for b_idx, members in enumerate(active_buckets):
                heap.append((members[0]["id"], members[1]["id"], b_idx, 0, 1))
            heapq.heapify(heap)

            while heap and len(candidates) < target_collect:
                left_id, right_id, b_idx, i, j = heapq.heappop(heap)
                members = active_buckets[b_idx]
                m = len(members)
                if j + 1 < m:
                    heapq.heappush(heap, (members[i]["id"], members[j + 1]["id"], b_idx, i, j + 1))
                if j == i + 1 and i + 2 < m:
                    heapq.heappush(heap, (members[i + 1]["id"], members[i + 2]["id"], b_idx, i + 1, i + 2))

                pair = (left_id, right_id)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                a, b = members[i], members[j]
                candidates.append({
                    "left_id": left_id,
                    "right_id": right_id,
                    "left_title": a["title"],
                    "right_title": b["title"],
                    "evidence": _pair_evidence(a, b),
                })

        truncated = len(candidates) > limit
        returned_candidates = candidates[:limit]
        if not truncated:
            candidate_count = len(returned_candidates)
        else:
            def _bucket_pairs(bucket_map: dict) -> int:
                return sum(len(m) * (len(m) - 1) // 2 for m in bucket_map.values() if len(m) >= 2)

            def _count_shared_isbn_pairs(subset: list[dict]) -> int:
                """Exact count of unordered pairs in `subset` sharing >= 1 ISBN without pair materialization."""
                single_counts: collections.Counter[str] = collections.Counter()
                multi_sig_counts: collections.Counter[frozenset[str]] = collections.Counter()
                for item in subset:
                    ik = item["isbn_keys"]
                    if not ik:
                        continue
                    if len(ik) == 1:
                        single_counts[next(iter(ik))] += 1
                    else:
                        multi_sig_counts[ik] += 1
                total = sum(c * (c - 1) // 2 for c in single_counts.values())
                if not multi_sig_counts:
                    return total
                multi_sigs = list(multi_sig_counts.items())
                multi_by_isbn: dict[str, list[int]] = collections.defaultdict(list)
                for idx_m, (sig, _) in enumerate(multi_sigs):
                    for ib in sig:
                        multi_by_isbn[ib].append(idx_m)
                for ib, sc in single_counts.items():
                    m_indices = multi_by_isbn.get(ib)
                    if m_indices:
                        total += sc * sum(multi_sigs[idx_m][1] for idx_m in m_indices)
                for idx_1, (sig1, c1) in enumerate(multi_sigs):
                    total += c1 * (c1 - 1) // 2
                    neighbors: set[int] = set()
                    for ib in sig1:
                        for idx_2 in multi_by_isbn[ib]:
                            if idx_2 > idx_1:
                                neighbors.add(idx_2)
                    if neighbors:
                        total += c1 * sum(multi_sigs[idx_2][1] for idx_2 in neighbors)
                return total

            pairs_d = _bucket_pairs(by_doi)
            pairs_i = _count_shared_isbn_pairs(isbn_records)
            pairs_t = _bucket_pairs(by_title)
            pairs_di = sum(_count_shared_isbn_pairs(m) for m in by_doi.values() if len(m) >= 2)
            pairs_dt = _bucket_pairs(by_doi_title)
            pairs_it = sum(_count_shared_isbn_pairs(m) for m in by_title.values() if len(m) >= 2)
            pairs_dit = sum(_count_shared_isbn_pairs(m) for m in by_doi_title.values() if len(m) >= 2)
            candidate_count = pairs_d + pairs_i + pairs_t - pairs_di - pairs_dt - pairs_it + pairs_dit

        ctrl = self.freshness_control(meta)
        ctrl.update({
            "candidate_count": candidate_count,
            "returned": len(returned_candidates),
            "truncated": truncated,
            "coverage_complete": not unreadable,
            "unreadable_identifier_count": len(unreadable),
        })
        data = {"candidates": returned_candidates}
        if unreadable:
            data["unreadable_identifiers"] = unreadable[:MAX_UNREADABLE_IDENTIFIERS]
        return ctrl, data

    def semantic_search(self, query: str, *, scope: str = "all", limit: int = 15) -> tuple[dict, dict]:
        if type(query) is not str or not query.strip():
            raise BridgeError("invalid-search-query")
        if scope not in ("all", "references", "knowledge_items"):
            raise BridgeError("invalid-semantic-scope")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BridgeError("invalid-limit")
        q_feats = _semantic_features(query)
        if not q_feats:
            raise BridgeError("invalid-search-query")

        with self._connect() as conn:
            meta = self._read_meta(conn)
            terms = list(q_feats.keys())
            placeholders = ",".join("?" for _ in terms)
            idf_rows = conn.execute(
                f"SELECT term, idf FROM semantic_idf WHERE term IN ({placeholders})",
                terms,
            ).fetchall()
            if not idf_rows:
                ctrl = self.freshness_control(meta)
                ctrl.update({"scope": scope, "limit": limit, "match_count": 0})
                return ctrl, {"matches": []}
            q_weights = {r["term"]: (1.0 + math.log(q_feats[r["term"]])) * r["idf"] for r in idf_rows}
            q_norm = math.sqrt(sum(w * w for w in q_weights.values()))
            if q_norm <= 0.0:
                ctrl = self.freshness_control(meta)
                ctrl.update({"scope": scope, "limit": limit, "match_count": 0})
                return ctrl, {"matches": []}
            q_unit = {t: w / q_norm for t, w in q_weights.items()}

            matched_terms = list(q_unit.keys())
            ph2 = ",".join("?" for _ in matched_terms)
            rows = conn.execute(
                f"""SELECT st.term, st.doc_id, st.weight, sd.doc_type, sd.ref_id, sd.title, sd.snippet
                    FROM semantic_terms st
                    JOIN semantic_docs sd ON sd.doc_id = st.doc_id
                    WHERE st.term IN ({ph2})""",
                matched_terms,
            ).fetchall()

        want_type = None if scope == "all" else ("reference" if scope == "references" else "knowledge_item")
        scores: dict[str, float] = collections.defaultdict(float)
        doc_info: dict[str, dict] = {}
        for r in rows:
            if want_type is not None and r["doc_type"] != want_type:
                continue
            did = r["doc_id"]
            scores[did] += q_unit[r["term"]] * r["weight"]
            if did not in doc_info:
                raw_id = did.split(":", 1)[1] if ":" in did else did
                doc_info[did] = {
                    "id": raw_id,
                    "doc_type": r["doc_type"],
                    "reference_id": r["ref_id"],
                    "title": r["title"],
                    "snippet": r["snippet"],
                }

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        matches = [{**doc_info[did], "score": round(score, 4)} for did, score in ranked]
        ctrl = self.freshness_control(meta)
        ctrl.update({"scope": scope, "limit": limit, "match_count": len(matches)})
        return ctrl, {"matches": matches}

    def _fetch_export_rows(
        self,
        *,
        reference_ids: list[str] | None = None,
        limit: int = 500,
    ) -> tuple[dict[str, str], list[dict], int]:
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise BridgeError("invalid-limit")
        if reference_ids is not None:
            if not isinstance(reference_ids, list) or not reference_ids or len(reference_ids) > 5000:
                raise BridgeError("invalid-reference-ids")
            if any(type(rid) is not str or not rid.strip() for rid in reference_ids):
                raise BridgeError("invalid-reference-ids")
        with self._connect() as conn:
            meta = self._read_meta(conn)
            if reference_ids is not None:
                cleaned = [r.strip() for r in reference_ids]
                placeholders = ",".join("?" for _ in cleaned)
                rows = conn.execute(
                    f"SELECT * FROM references_tbl WHERE id IN ({placeholders}) ORDER BY year DESC, title ASC, id ASC LIMIT ?",
                    [*cleaned, limit],
                ).fetchall()
                total = conn.execute(
                    f"SELECT COUNT(*) FROM references_tbl WHERE id IN ({placeholders})", cleaned
                ).fetchone()[0]
            else:
                rows = conn.execute(
                    "SELECT * FROM references_tbl ORDER BY year DESC, title ASC, id ASC LIMIT ?",
                    (limit,),
                ).fetchall()
                total = conn.execute("SELECT COUNT(*) FROM references_tbl").fetchone()[0]
            # A comma in a corporate name must not be read as "last, first".
            corporate = {r["name"].strip() for r in conn.execute(
                "SELECT name, extra_json FROM entities WHERE kind = 'persons' AND name LIKE '%,%'"
            ) if json.loads(r["extra_json"]).get("isOrganization") is True}
            records = [{**dict(r), "organization_names": corporate} for r in rows]
            # Resolve parent work metadata (e.g. edited volume booktitle/container-title for Contributions)
            # over the exact same open database connection, even for single-reference exports.
            parent_ids = sorted({rec["parent_id"].strip() for rec in records if (rec.get("parent_id") or "").strip()})
            if parent_ids:
                ph = ",".join("?" for _ in parent_ids)
                parent_rows = conn.execute(
                    f"""SELECT id, title, subtitle, editors, publishers, place, year, isbn
                        FROM references_tbl WHERE id IN ({ph})""",
                    parent_ids,
                ).fetchall()
                parents = {p["id"]: dict(p) for p in parent_rows}
                for rec in records:
                    pid = (rec.get("parent_id") or "").strip()
                    parent = parents.get(pid)
                    if parent is not None:
                        pt = (parent.get("title") or "").strip()
                        pst = (parent.get("subtitle") or "").strip()
                        rec["parent_title"] = f"{pt}: {pst}" if (pt and pst) else pt
                        rec["parent_editors"] = parent.get("editors") or ""
                        rec["parent_publishers"] = parent.get("publishers") or ""
                        rec["parent_place"] = parent.get("place") or ""
                        rec["parent_year"] = parent.get("year") or ""
                        rec["parent_isbn"] = parent.get("isbn") or ""
        return meta, records, total

    @staticmethod
    def _export_counts(count: int, total: int) -> tuple[dict, dict]:
        """Return (control, data) counters. A shortened export must never look complete."""
        counts = {"count": count, "total": total, "truncated": count < total}
        hint = {"hint": (
            f"Der Export enthält {count} von {total} Titeln. Mit höherem limit (höchstens 5000) "
            "oder in Teilen über reference_ids wiederholen."
        )} if count < total else {}
        return {**counts, **hint}, counts

    def _maybe_save_export(
        self,
        name: str | None,
        suffix: str,
        payload: bytes,
        export_dir: Path | None,
    ) -> dict | None:
        if name is None:
            return None
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name):
            raise BridgeError("invalid-artifact-name")
        target_root = export_dir if export_dir is not None else (self.db_path.parent / "Exports")
        resolved_root = confined(target_root, self.allowed_roots, exists=False)
        resolved_root.mkdir(parents=True, exist_ok=True)
        target = confined(resolved_root / f"{name}-{uuid.uuid4().hex}{suffix}", (resolved_root,), exists=False)
        publish_new(target, payload)
        return {"path": str(target), "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}

    def export_bibtex(
        self,
        *,
        reference_ids: list[str] | None = None,
        limit: int = 500,
        save_name: str | None = None,
        export_dir: Path | None = None,
    ) -> tuple[dict, dict]:
        meta, records, total = self._fetch_export_rows(reference_ids=reference_ids, limit=limit)
        text = format_bibtex(records)
        artifact = self._maybe_save_export(save_name, ".bib", text.encode("utf-8"), export_dir)
        ctrl = self.freshness_control(meta)
        ctrl_counts, data_counts = self._export_counts(len(records), total)
        ctrl.update({"format": "bibtex", **ctrl_counts, "local_artifact_created": artifact is not None})
        data: dict = {**data_counts, "bibtex": text}
        if artifact is not None:
            data["artifact"] = artifact
        return ctrl, data

    def export_csl_json(
        self,
        *,
        reference_ids: list[str] | None = None,
        limit: int = 500,
        save_name: str | None = None,
        export_dir: Path | None = None,
    ) -> tuple[dict, dict]:
        meta, records, total = self._fetch_export_rows(reference_ids=reference_ids, limit=limit)
        items = format_csl_json(records)
        encoded = (json.dumps(items, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        artifact = self._maybe_save_export(save_name, ".csl.json", encoded, export_dir)
        ctrl = self.freshness_control(meta)
        ctrl_counts, data_counts = self._export_counts(len(items), total)
        ctrl.update({"format": "csl-json", **ctrl_counts, "local_artifact_created": artifact is not None})
        data: dict = {**data_counts, "items": items}
        if artifact is not None:
            data["artifact"] = artifact
        return ctrl, data
