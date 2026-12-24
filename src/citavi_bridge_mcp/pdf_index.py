"""Local PDF FTS. Only the macro can grant access. Never expose the database as a download."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
import sqlite3

from .config import BRIDGE_RELEASE
from .safety import BridgeError, ClientLock, exact_confined, xml, read_bytes


def _binding(key, project, name):
    return hashlib.sha256("\0".join((key, project, name)).encode()).hexdigest()


def _closed_grant(root, roots, matches):
    # Opening any new session replaces the current manifest, even in read-only mode.
    try:
        current = exact_confined(root / "testproject-session.xml", roots, exists=True)
        raw = read_bytes(current, 65536)
        m = xml(raw, limit=65536)
        token = m.get("session", "")
        if (m.tag != "bridge" or m.get("state") != "closed" or m.get("offlinePdfHours") != "24"
                or m.get("bridgeVersion") != BRIDGE_RELEASE or not re.fullmatch("[0-9a-f]{32}", token)
                or not m.get("projectKey") or not m.get("projectName") or not matches(m.get("projectPath"))):
            raise ValueError
        closed = datetime.fromisoformat(m.attrib["closedUtc"])
        if not timedelta() <= datetime.now(timezone.utc) - closed < timedelta(hours=24):
            raise ValueError
        original = exact_confined(root / token / "manifest.xml", roots, exists=True)
        if read_bytes(original, 65536) != raw:
            raise ValueError
        return _binding(m.get("projectKey"), m.get("projectPath"), m.get("projectName")), token
    except (OSError, KeyError, TypeError, ValueError, BridgeError):
        raise BridgeError("pdf-offline-grant-required") from None


def _catalog(tools, matches):
    cfg = tools.config
    if not matches(cfg.project_path):
        raise BridgeError("pdf-index-binding-mismatch")
    result, _ = tools.client._execute_read("pdf-index-catalog", {})
    rows = {}
    for node in result.findall("pdf"):
        item = dict(node.attrib)
        loc = item["location_id"]
        if not loc or not item["reference_id"] or loc in rows:
            raise BridgeError("invalid-pdf-catalog")
        rows[loc] = item
    return _binding(cfg.project_key, cfg.project_path, cfg.project_name), rows


_LAYOUT = 1  # raise when stored page text changes, so that build reads all pages again


@contextmanager
def _store(index_path, roots, binding, build):
    path = index_path.with_name("pdf-" + binding + ".sqlite3")
    path = exact_confined(path, roots)
    if not build and not path.is_file():
        raise BridgeError("pdf-index-not-built")
    path.parent.mkdir(parents=True, exist_ok=True)
    with ClientLock(exact_confined(path.with_suffix(".lock"), roots)):
        for suffix in ("", "-wal", "-shm", "-journal"):
            leaf = exact_confined(Path(str(path) + suffix), roots)
            if leaf.exists() and (not leaf.is_file() or leaf.stat().st_nlink != 1):
                raise BridgeError("unsafe-pdf-index")
        with closing(sqlite3.connect(path.as_uri() + ("?mode=rwc" if build else "?mode=ro"), uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA secure_delete=ON")
            if build:
                if db.execute("PRAGMA user_version").fetchone()[0] != _LAYOUT:
                    # Older indexes hold two-column pages row by row. Their pages must be read again.
                    db.executescript(f"""
                        DROP TABLE IF EXISTS docs; DROP TABLE IF EXISTS retry_queue; DROP TABLE IF EXISTS pages;
                        PRAGMA user_version={_LAYOUT};
                    """)
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS docs(location_id TEXT PRIMARY KEY, reference_id TEXT,
                        title TEXT, reference_type TEXT, stamp TEXT, n INTEGER DEFAULT 0,
                        total INTEGER DEFAULT 0, status TEXT DEFAULT 'pending');
                    CREATE TABLE IF NOT EXISTS retry_queue(location_id TEXT PRIMARY KEY);
                    CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
                        body, loc UNINDEXED, page UNINDEXED, label UNINDEXED, tokenize='unicode61');
                """)
            yield db


def _sync(db, rows):
    for old in db.execute("SELECT * FROM docs").fetchall():
        loc = old["location_id"]
        new = rows.get(loc)
        if not new or new.get("stamp", "") != old["stamp"] or new["reference_id"] != old["reference_id"]:
            db.execute("DELETE FROM pages WHERE loc=?", (loc,))
            db.execute("DELETE FROM retry_queue WHERE location_id=?", (loc,))
            db.execute("DELETE FROM docs WHERE location_id=?", (loc,))
    for loc, item in rows.items():
        db.execute("""INSERT INTO docs(location_id,reference_id,title,reference_type,stamp,status)
                      VALUES(?,?,?,?,?,?) ON CONFLICT(location_id) DO UPDATE SET
                      title=excluded.title, reference_type=excluded.reference_type
                      WHERE title<>excluded.title OR reference_type<>excluded.reference_type""",
                   (loc, item["reference_id"], item["title"], item["reference_type"],
                    item.get("stamp", ""), "pending" if item.get("stamp") else "unavailable"))


def _chunk(tools, doc, size):
    first = doc["n"] + 1
    while True:
        reply = tools.pdf_extract_text(doc["reference_id"], doc["location_id"], start_page=first,
                                       end_page=first + size - 1, merge_margin_numbers=True)
        meta, data = reply["control"], reply["data"]
        if not meta["truncated"]:
            break
        if size == 1:
            raise BridgeError("pdf-page-truncated")
        size = max(1, size // 2)
    total = meta["total_pages"]
    numbers = list(range(first, min(first + size, total + 1)))
    if (data["reference_id"] != doc["reference_id"] or data["location_id"] != doc["location_id"]
            or not numbers or [p["number"] for p in data["pages"]] != numbers
            or doc["total"] not in (0, total)):
        raise BridgeError("invalid-pdf-pages")
    pages = []
    for p in data["pages"]:
        text = p.get("text_with_margin_numbers") or tools._line_text(p)
        body = re.sub(r"(?<=[^\W\d_])[-\u00ad\u2010][ \t]*\r?\n[ \t]*(?=[^\W\d_])", "", text)
        pages.append((body.strip(), doc["location_id"], p["number"], p["label"]))
    return pages, total


def build(provider, path, roots, matches, max_pages):
    if not 1 <= max_pages <= 250:
        raise BridgeError("invalid-pdf-page-budget")
    tools, _ = provider()
    key, rows = _catalog(tools, matches)
    processed, errors = 0, []
    with _store(path, roots, key, True) as db:
        with db:
            _sync(db, rows)
            # Start one bounded retry pass on the next explicit call after more=false.
            # A persistent queue survives restarts and keeps ten bad files from
            # starving later IDs. A failed retry cannot rejoin the same pass.
            db.execute("""INSERT INTO retry_queue(location_id)
                          SELECT location_id FROM docs WHERE status='error'
                          AND NOT EXISTS (SELECT 1 FROM docs WHERE status='pending')
                          AND NOT EXISTS (SELECT 1 FROM retry_queue)""")
        work = db.execute("""SELECT * FROM docs WHERE status='pending'
                             OR location_id IN (SELECT location_id FROM retry_queue)
                             ORDER BY status DESC,location_id""").fetchall()
        for doc in work:
            if processed >= max_pages or len(errors) >= 10:
                break
            loc = doc["location_id"]
            try:
                pages, total = _chunk(tools, doc, min(25, max_pages - processed))
            except BridgeError as exc:
                if exc.code in ("pdf-read-disabled", "pdf-gate-version-mismatch"):
                    raise
                with db:
                    db.execute("UPDATE docs SET status='error' WHERE location_id=?", (loc,))
                    db.execute("DELETE FROM retry_queue WHERE location_id=?", (loc,))
                errors.append({"location_id": loc, "code": exc.code})
                continue
            n = doc["n"] + len(pages)
            with db:
                db.execute("DELETE FROM retry_queue WHERE location_id=?", (loc,))
                db.executemany("INSERT INTO pages(body,loc,page,label) VALUES(?,?,?,?)", pages)
                state = "pending"
                if n == total:
                    state = "ready" if db.execute("SELECT 1 FROM pages WHERE loc=? AND body<>'' LIMIT 1", (loc,)).fetchone() else "ocr"
                db.execute("UPDATE docs SET n=?,total=?,status=? WHERE location_id=?", (n, total, state, loc))
            processed += len(pages)
        # Discard stale pages if a file was replaced during extraction.
        binding, fresh = _catalog(tools, matches)
        if binding != key:
            raise BridgeError("pdf-index-binding-mismatch")
        with db:
            _sync(db, fresh)
        counts = dict(db.execute("SELECT status,count(*) FROM docs GROUP BY status"))
        issues = [dict(r) for r in db.execute("""SELECT reference_id,location_id,title,status FROM docs
                        WHERE status IN ('ocr','unavailable','error') ORDER BY location_id""")]
        remaining = db.execute("SELECT count(*) FROM retry_queue").fetchone()[0]
        return {"pages_processed": processed, "counts": counts, "retry_remaining": remaining,
                "more": bool(counts.get("pending") or remaining)}, {
            "ocr_candidates": [i for i in issues if i["status"] == "ocr"],
            "unavailable": [i for i in issues if i["status"] != "ocr"], "errors": errors}


def search(provider, path, roots, matches, root, query, phrase, prefix, title, reference_type, limit, offset, offline):
    words = re.findall(r"[^\W_]+", query)
    if not words or len(query) > 300 or len(words) > 32 or not 1 <= limit <= 100 or offset < 0:
        raise BridgeError("invalid-pdf-search")
    # Bind parameters and quote literal terms. No user-supplied FTS operators.
    terms = ['"' + word + '"' for word in words]
    expr = ('"' + " ".join(words) + '"' if phrase else " AND ".join(terms)) + ("*" if prefix else "")
    if offline:
        check = lambda: _closed_grant(root, roots, matches)
    else:
        tools, _ = provider()
        check = lambda: _catalog(tools, matches)
    grant = check()
    key, catalog = grant
    with _store(path, roots, key, False) as db:
        eligible = set()
        for row in db.execute("SELECT * FROM docs WHERE status='ready'"):
            if not offline:
                item = catalog.get(row["location_id"])
                if not item or any(row[k] != item.get(k) for k in ("stamp","reference_id","title","reference_type")):
                    continue
            if title.casefold() in row["title"].casefold() and (not reference_type or row["reference_type"] == reference_type):
                eligible.add(row["location_id"])
        db.create_function("eligible", 1, eligible.__contains__)
        where = """ FROM pages JOIN docs ON pages.loc=docs.location_id
                    WHERE pages MATCH ? AND eligible(location_id)"""
        count = db.execute("SELECT count(*)" + where, (expr,)).fetchone()[0]
        hits = []
        for row in db.execute("""SELECT title,reference_id,location_id,reference_type,page,label,
                snippet(pages,0,'[',']',' … ',36) AS context, highlight(pages,0,char(1),char(2)) AS marked"""
                + where + " ORDER BY rank, location_id, page LIMIT ? OFFSET ?", (expr, limit, offset)):
            hit = dict(row)
            before = hit.pop("marked").split("\x01", 1)[0]
            margins = re.findall(r"\[Rn\. ([0-9a-zA-Z, ]{1,24})\]", before)
            hit["margin_number"] = margins[-1] if margins else None
            hits.append(hit)
    if check() != grant:
        raise BridgeError("pdf-access-or-catalog-changed")
    return {"offline": offline, "total": count, "offset": offset, "limit": limit,
            "indexed_pdfs_in_scope": len(eligible)}, {"hits": hits}
