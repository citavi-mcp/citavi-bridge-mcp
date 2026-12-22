"""Unit and MCP integration tests for compact adapter_code, list_references_full, and check_project."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.project_check import run_project_check
from citavi_bridge_mcp.server import create_server
from fixtures import Fixture


def _uid(n: int) -> str:
    return str(uuid.UUID(int=n))


def _build_quality_snapshot(conn_id: str, *, extra_clean_books: int = 0) -> bytes:
    """Build a synthetic CitaviExchangeData snapshot exercising every check_project & list_references_full case."""
    p_anna = _uid(101)
    p_anna_zwsp = _uid(102)
    p_paul_init = _uid(103)
    p_paul_full = _uid(104)
    p_org = _uid(105)
    p_unused = _uid(106)
    p_collab = _uid(107)

    pub_beck = _uid(201)
    pub_unused = _uid(202)
    per_njw = _uid(301)
    per_unused = _uid(302)
    ser_schriften = _uid(401)
    kw_dsgvo = _uid(501)
    kw_unused = _uid(502)

    r_parent_book = _uid(1001)       # BookEdited with year=2023, ISBN=978-3-406-70000-2
    r_child_contrib = _uid(1002)     # Contribution WITHOUT own year (inherits 2023 from parent!), shares book ISBN
    r_child_contrib_2 = _uid(1003)   # Second chapter in same parent, different title, shares book ISBN (NOT duplicate!)
    r_dup_doi_a = _uid(1004)         # JournalArticle with DOI 10.1000/dup.1
    r_dup_doi_b = _uid(1005)         # JournalArticle with same DOI 10.1000/dup.1 (DUPLICATE!)
    r_dup_isbn_a = _uid(1006)        # Independent Book with ISBN 978-3-16-148410-0
    r_dup_isbn_b = _uid(1007)        # Independent Book with same ISBN 978-3-16-148410-0 (DUPLICATE!)
    r_ed_1 = _uid(1008)              # Book 1. Aufl. (different edition -> NOT duplicate!)
    r_ed_2 = _uid(1009)              # Book 2. Aufl. (different edition -> NOT duplicate!)
    r_missing = _uid(1010)           # JournalArticle missing Title, Authors, Year, Periodical!
    r_book_no_pub = _uid(1011)       # Book missing Publisher AND Place!
    r_statute = _uid(1012)           # StatuteOrRegulation without author (NOT missing_required!)
    r_same_title_diff_parent_p2 = _uid(1013)  # Second parent book
    r_intro_p1 = _uid(1014)          # Contribution "Einleitung" in parent 1
    r_intro_p2 = _uid(1015)          # Contribution "Einleitung" in parent 2 (different parent -> NOT duplicate!)

    root = ET.Element("CitaviExchangeData", Version="6.0", ConnectionIdentifier=conn_id)

    persons_el = ET.SubElement(root, "Persons")
    def _add_person(pid: str, first: str, last: str):
        p = ET.SubElement(persons_el, "Person", id=pid)
        if first:
            ET.SubElement(p, "FirstName").text = first
        if last:
            ET.SubElement(p, "LastName").text = last

    _add_person(p_anna, "Anna", "Mueller")
    _add_person(p_anna_zwsp, "Anna", "Mueller\u200b")  # invisible U+200B + exact normalized dup of p_anna!
    _add_person(p_paul_init, "P.", "Weber")
    _add_person(p_paul_full, "Paul", "Weber")           # initial-vs-full dup of p_paul_init!
    _add_person(p_org, "", "Bundesgericht")
    _add_person(p_unused, "Uwe", "Unbenutzt")           # unused person!
    _add_person(p_collab, "Clara", "Mitarbeit")         # used via ReferenceCollaborators -> NOT unused!

    pubs_el = ET.SubElement(root, "Publishers")
    for pid, name in ((pub_beck, "C.H. Beck"), (pub_unused, "Verwaister Verlag\u2060")):
        el = ET.SubElement(pubs_el, "Publisher", id=pid)
        ET.SubElement(el, "Name").text = name

    pers_el = ET.SubElement(root, "Periodicals")
    for pid, name in ((per_njw, "NJW"), (per_unused, "Alte Zeitschrift")):
        el = ET.SubElement(pers_el, "Periodical", id=pid)
        ET.SubElement(el, "Name").text = name

    series_el = ET.SubElement(root, "SeriesTitles")
    st = ET.SubElement(series_el, "SeriesTitle", id=ser_schriften)
    ET.SubElement(st, "Name").text = "Schriften zum Oeffentlichen Recht"

    kws_el = ET.SubElement(root, "Keywords")
    for kid, name in ((kw_dsgvo, "Datenschutz"), (kw_unused, "Unbenutztes Schlagwort")):
        el = ET.SubElement(kws_el, "Keyword", id=kid)
        ET.SubElement(el, "Name").text = name

    refs_el = ET.SubElement(root, "References")
    def _add_ref(rid: str, rtype: str, **fields):
        el = ET.SubElement(refs_el, "Reference", id=rid)
        ET.SubElement(el, "ReferenceType").text = rtype
        for k, v in fields.items():
            ET.SubElement(el, k).text = v

    _add_ref(r_parent_book, "BookEdited", Title="Handbuch Datenschutzrecht", ShortTitle="Hdb. Datenschutz",
             Subtitle="Grundlagen und Praxis", Year="2023", Edition="2. Aufl.", PlaceOfPublication="Muenchen",
             ISBN="978-3-406-70000-2", SeriesTitleID=ser_schriften, Volume="14")
    _add_ref(r_child_contrib, "Contribution", Title="Grundrechtliche Schranken", PageRange="15-42",
             ISBN="978-3-406-70000-2")  # No own Year -> inherits 2023 from r_parent_book!
    _add_ref(r_child_contrib_2, "Contribution", Title="Verfahrensgarantien", PageRange="43-70",
             ISBN="978-3-406-70000-2")
    _add_ref(r_dup_doi_a, "JournalArticle", Title="KI-Regulierung in Europa", Year="2024",
             PeriodicalID=per_njw, Volume="77", Number="12", PageRange="801-808", DOI="10.1000/dup.1")
    _add_ref(r_dup_doi_b, "JournalArticle", Title="KI-Regulierung in Europa", Year="2024",
             PeriodicalID=per_njw, Volume="77", Number="12", PageRange="801-808", DOI="https://doi.org/10.1000/dup.1")
    _add_ref(r_dup_isbn_a, "Book", Title="Verwaltungsrecht AT", Year="2022", PlaceOfPublication="Zuerich",
             ISBN="978-3-16-148410-0")
    _add_ref(r_dup_isbn_b, "Book", Title="Verwaltungsrecht Allgemeiner Teil", Year="2022", PlaceOfPublication="Zuerich",
             ISBN="978-3-16-148410-0")
    _add_ref(r_ed_1, "Book", Title="Staatsrecht der Schweiz", Year="2018", Edition="1. Aufl.", PlaceOfPublication="Bern")
    _add_ref(r_ed_2, "Book", Title="Staatsrecht der Schweiz", Year="2024", Edition="2. Aufl.", PlaceOfPublication="Bern")
    _add_ref(r_missing, "JournalArticle", Subtitle="Ohne alles")
    _add_ref(r_book_no_pub, "Book", Title="Buch ohne Verlag und Ort", Year="2021")
    _add_ref(r_statute, "StatuteOrRegulation", Title="Datenschutzgesetz (DSG)", Year="2020")
    _add_ref(r_same_title_diff_parent_p2, "BookEdited", Title="Sammelband II", ShortTitle="Sammelband II",
             Year="2024", PlaceOfPublication="Basel")
    _add_ref(r_intro_p1, "Contribution", Title="Einleitung", PageRange="1-10")
    _add_ref(r_intro_p2, "Contribution", Title="Einleitung", PageRange="1-12")

    # Optional bulk clean books for 700-title scale test
    extra_rids: list[str] = []
    for idx in range(extra_clean_books):
        rid = _uid(2000 + idx)
        extra_rids.append(rid)
        _add_ref(rid, "Book", Title=f"Synthetisches Fachbuch Band {idx + 1}", Year=str(2000 + (idx % 25)),
                 PlaceOfPublication="Zuerich")

    def _add_links(section: str, rows: list[tuple[str, ...]]):
        sec = ET.SubElement(root, section)
        for row in rows:
            ET.SubElement(sec, "OnetoN").text = ";".join(row)

    _add_links("ReferenceAuthors", [
        (r_child_contrib, p_anna),
        (r_child_contrib_2, p_paul_full),
        (r_dup_doi_a, p_anna),
        (r_dup_doi_b, p_anna_zwsp),
        (r_dup_isbn_a, p_paul_init),
        (r_dup_isbn_b, p_paul_full),
        (r_ed_1, p_anna),
        (r_ed_2, p_anna),
        (r_book_no_pub, p_anna),
        (r_intro_p1, p_anna),
        (r_intro_p2, p_paul_full),
        *[(rid, p_anna) for rid in extra_rids],
    ])
    _add_links("ReferenceEditors", [
        (r_parent_book, p_paul_full),
        (r_same_title_diff_parent_p2, p_anna),
    ])
    _add_links("ReferenceOrganizations", [
        (r_parent_book, p_org),
        (r_statute, p_org),
    ])
    _add_links("ReferenceCollaborators", [
        (r_parent_book, p_collab),
    ])
    _add_links("ReferencePublishers", [
        (r_parent_book, pub_beck),
        (r_dup_isbn_a, pub_beck),
        (r_dup_isbn_b, pub_beck),
    ])
    _add_links("ReferenceKeywords", [
        (r_parent_book, kw_dsgvo),
    ])
    _add_links("ReferenceReferences", [
        (r_parent_book, r_child_contrib, r_child_contrib_2, r_intro_p1),
        (r_same_title_diff_parent_p2, r_intro_p2),
    ])

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class ProjectCheckAndBulkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-qcheck-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.fixture = Fixture(self.root / "fix")
        self.addCleanup(self.fixture.close)

    def test_list_references_full_resolved_names_filters_and_omits_empty(self):
        idx_dir = self.root / "idx"
        idx_path = idx_dir / "citavi-index.sqlite3"
        snap = _build_quality_snapshot(self.fixture.config.project_path)
        build_index_from_snapshot(idx_path, snap, allowed_roots=(idx_dir,))
        index = SnapshotIndex(idx_path, allowed_roots=(idx_dir,))

        ctrl, data = index.list_references_full(limit=50, offset=0)
        self.assertEqual(ctrl["total"], 15)
        self.assertFalse(ctrl["has_more"])
        by_id = {r["id"]: r for r in data["references"]}

        # Parent book: resolved editors, organizations, publishers, series, volume; empty fields omitted!
        parent = by_id[_uid(1001)]
        self.assertEqual(parent["reference_type"], "BookEdited")
        self.assertEqual(parent["editors"], ["Weber, Paul"])
        self.assertEqual(parent["organizations"], ["Bundesgericht"])
        self.assertEqual(parent["publishers"], ["C.H. Beck"])
        self.assertEqual(parent["series"], "Schriften zum Oeffentlichen Recht")
        self.assertEqual(parent["volume"], "14")
        self.assertEqual(parent["isbn"], "978-3-406-70000-2")
        self.assertNotIn("doi", parent)
        self.assertNotIn("periodical", parent)
        self.assertNotIn("parent", parent)
        self.assertNotIn("authors", parent)

        # Child contribution: parent resolved with id + short_title
        child = by_id[_uid(1002)]
        self.assertEqual(child["parent"], {"id": _uid(1001), "short_title": "Hdb. Datenschutz"})
        self.assertEqual(child["authors"], ["Mueller, Anna"])

        # Field projection (always keeps id, omits empty)
        _, proj = index.list_references_full(fields=["title", "doi"], filter={"has_doi": True})
        self.assertEqual(len(proj["references"]), 2)
        for rec in proj["references"]:
            self.assertEqual(set(rec.keys()), {"id", "title", "doi"})

        # Filter: missing_year respects parent year inheritance!
        # Only r_missing (_uid(1010)) truly lacks a year; r_child_contrib inherits 2023 from parent!
        _, no_year = index.list_references_full(filter={"missing_year": True})
        self.assertEqual([r["id"] for r in no_year["references"]], [_uid(1010)])

        # Filter: has_isbn & reference_type
        _, books_isbn = index.list_references_full(filter={"reference_type": "Book", "has_isbn": True})
        self.assertEqual({r["id"] for r in books_isbn["references"]}, {_uid(1006), _uid(1007)})

    def test_check_project_detects_all_five_categories_accurately(self):
        idx_dir = self.root / "idx2"
        idx_path = idx_dir / "citavi-index.sqlite3"
        snap = _build_quality_snapshot(self.fixture.config.project_path)
        build_index_from_snapshot(idx_path, snap, allowed_roots=(idx_dir,))
        index = SnapshotIndex(idx_path, allowed_roots=(idx_dir,))

        ctrl, data = run_project_check(index)
        self.assertEqual(ctrl["total_references"], 15)
        findings = data["findings"]
        by_cat: dict[str, list[dict]] = {}
        for f in findings:
            by_cat.setdefault(f["category"], []).append(f)

        # 1. Duplicates: DOI pair + independent ISBN pair; NOT chapter ISBNs, NOT different editions, NOT different parents!
        dup_pairs = {tuple(sorted(f["ids"])) for f in by_cat.get("duplicate", [])}
        self.assertIn(tuple(sorted((_uid(1004), _uid(1005)))), dup_pairs)
        self.assertIn(tuple(sorted((_uid(1006), _uid(1007)))), dup_pairs)
        self.assertNotIn(tuple(sorted((_uid(1002), _uid(1003)))), dup_pairs)  # chapters sharing parent ISBN
        self.assertNotIn(tuple(sorted((_uid(1001), _uid(1002)))), dup_pairs)  # parent-child
        self.assertNotIn(tuple(sorted((_uid(1008), _uid(1009)))), dup_pairs)  # 1. Aufl. vs 2. Aufl.
        self.assertNotIn(tuple(sorted((_uid(1014), _uid(1015)))), dup_pairs)  # same title, different parents

        # 2. Duplicate persons: exact normalized (Mueller, Anna + ZWSP) AND initial-vs-full (Weber, P. vs Paul)
        dp_pairs = {tuple(sorted(f["ids"])) for f in by_cat.get("duplicate_person", [])}
        self.assertIn(tuple(sorted((_uid(101), _uid(102)))), dp_pairs)
        self.assertIn(tuple(sorted((_uid(103), _uid(104)))), dp_pairs)

        # 3. Invisible chars: U+200B in person Mueller + U+2060 in publisher
        inv_ids = {f["ids"][0] for f in by_cat.get("invisible_chars", [])}
        self.assertEqual(inv_ids, {_uid(102), _uid(202)})
        inv_by_id = {f["ids"][0]: f["description"] for f in by_cat["invisible_chars"]}
        self.assertIn("U+200B", inv_by_id[_uid(102)])
        self.assertIn("U+2060", inv_by_id[_uid(202)])

        # 4. Missing required: r_missing (Title, Verfasser/Hrsg., Jahr, Zeitschrift) & r_book_no_pub (Verlag/Ort);
        #    NOT r_child_contrib (inherits year!), NOT r_statute (statute without author)!
        miss_by_id = {f["ids"][0]: f["description"] for f in by_cat.get("missing_required", [])}
        self.assertEqual(set(miss_by_id.keys()), {_uid(1010), _uid(1011)})
        for token in ("Titel", "Verfasser/Hrsg.", "Jahr", "Zeitschrift"):
            self.assertIn(token, miss_by_id[_uid(1010)])
        self.assertIn("Verlag/Ort", miss_by_id[_uid(1011)])

        # 5. Unused entities: p_unused (NOT p_collab, NOT p_org), pub_unused, per_unused, kw_unused
        unused_by_sub = {f["subcategory"]: f["ids"] for f in by_cat.get("unused_entity", [])}
        self.assertEqual(unused_by_sub["persons"], [_uid(106)])
        self.assertEqual(unused_by_sub["publishers"], [_uid(202)])
        self.assertEqual(unused_by_sub["periodicals"], [_uid(302)])
        self.assertEqual(unused_by_sub["keywords"], [_uid(502)])

    async def test_700_title_project_quality_check_within_3_calls_no_export_snapshot(self):
        """Acceptance test: complete quality audit of ~700 references succeeds in <= 3 MCP calls
        without calling export_snapshot, and never leaks module-level hashes in adapter_code."""
        snap_700 = _build_quality_snapshot(self.fixture.config.project_path, extra_clean_books=685)  # 15 + 685 = 700!

        def _responder(cmd: ET.Element):
            if cmd.get("operation") == "snapshot":
                res = self.fixture.response(cmd)
                snap_path = self.fixture.session / f"{cmd.attrib['requestId']}.snapshot.xml"
                snap_path.write_bytes(snap_700)
                res.set("file", str(snap_path))
                self.fixture.send(cmd, res)
            else:
                self.fixture.normal(cmd)

        self.fixture.start(_responder)
        server = create_server(self.fixture.config, toolsets="all-readonly")
        async with Client(server) as client:
            # Call 1: bridge_status (compact adapter_code, no module hashes)
            r1 = await client.call_tool("bridge_status", {})
            self.assertFalse(r1.is_error, r1.content)
            self.assertNotIn("modules", r1.structured_content["control"]["adapter_code"])

            # Call 2: check_project (auto-syncs index internally; zero export_snapshot needed!)
            r2 = await client.call_tool("check_project", {})
            self.assertFalse(r2.is_error, r2.content)
            self.assertTrue(r2.structured_content["control"].get("auto_synced"))
            self.assertNotIn("modules", r2.structured_content["control"]["adapter_code"])
            summary = r2.structured_content["data"]["summary"]
            self.assertEqual(summary["total_references"], 700)
            self.assertEqual(summary["by_category"]["duplicate"], 2)
            self.assertEqual(summary["by_category"]["duplicate_person"], 2)
            self.assertEqual(summary["by_category"]["invisible_chars"], 2)
            self.assertEqual(summary["by_category"]["missing_required"], 2)
            self.assertEqual(summary["by_category"]["unused_entity"], 4)

            # Call 3: list_references_full (instant offline read from just-synced index, all 700 in 1 call!)
            r3 = await client.call_tool("list_references_full", {"limit": 750})
            self.assertFalse(r3.is_error, r3.content)
            self.assertNotIn("auto_synced", r3.structured_content["control"])
            self.assertNotIn("modules", r3.structured_content["control"]["adapter_code"])
            self.assertEqual(r3.structured_content["control"]["total"], 700)
            self.assertEqual(len(r3.structured_content["data"]["references"]), 700)

            # Verify strict argument validation rejects invalid filter keys without dispatching anything
            bad_filter = await client.call_tool("list_references_full", {"filter": {"bogus": True}})
            self.assertTrue(bad_filter.is_error)
            self.assertEqual(bad_filter.structured_content["control"]["code"], "invalid-tool-argument-type")
            self.assertNotIn("modules", bad_filter.structured_content["control"]["adapter_code"])

    def test_rc15_boundary_65_persons_and_65_refs_plus_incomplete_coverage_reporting(self):
        """Regression for RC14 P2-1: 65-item buckets must be checked exhaustively without a silent
        64-item cap, and any bucket exceeding MAX_DUPLICATE_BUCKET must report coverage_complete=False."""
        import unittest.mock
        from citavi_bridge_mcp import project_check as pc

        # 1. 65 distinct persons sharing surname "Weber": P. at index 0, Paul at index 64!
        person_rows = [{"id": _uid(3000), "firstName": "P.", "lastName": "Weber", "name": "Weber, P."}]
        for idx in range(1, 64):
            person_rows.append({
                "id": _uid(3000 + idx),
                "firstName": f"Berta{idx}",
                "lastName": "Weber",
                "name": f"Weber, Berta{idx}",
            })
        person_rows.append({"id": _uid(3064), "firstName": "Paul", "lastName": "Weber", "name": "Weber, Paul"})
        dp_findings, dp_inc = pc._check_duplicate_persons(person_rows)
        self.assertEqual(dp_inc, [])
        dp_pairs = {tuple(sorted(f["ids"])) for f in dp_findings}
        self.assertIn(tuple(sorted((_uid(3000), _uid(3064)))), dp_pairs)

        # 2. 65 independent books sharing an ISBN: pair (0, 64) must be detected!
        ref_rows = []
        for idx in range(65):
            rid = _uid(4000 + idx)
            ref_rows.append({
                "id": rid,
                "reference_type": "Book",
                "title": f"Unabhaengiges Werk {idx}",
                "doi": "",
                "isbn": "978-3-16-148410-0",
                "parent_id": "",
                "relations_json": '{"authors": ["Mueller, Anna"], "editors": [], "organizations": [], "publishers": []}',
                "fields_json": f'{{"ReferenceType": "Book", "Title": "Unabhaengiges Werk {idx}", "ISBN": "978-3-16-148410-0"}}',
            })
        dup_findings, dup_inc = pc._check_duplicates(ref_rows)
        self.assertEqual(dup_inc, [])
        dup_pairs = {tuple(sorted(f["ids"])) for f in dup_findings}
        self.assertIn(tuple(sorted((_uid(4000), _uid(4064)))), dup_pairs)

        # 3. Bucket exceeding MAX_DUPLICATE_BUCKET explicitly sets coverage_complete=False & truncated=True
        idx_dir = self.root / "idx-cap"
        idx_path = idx_dir / "citavi-index.sqlite3"
        root_el = ET.Element("CitaviExchangeData", Version="6.0", ConnectionIdentifier=self.fixture.config.project_path)
        refs_el = ET.SubElement(root_el, "References")
        for idx in range(6):
            el = ET.SubElement(refs_el, "Reference", id=_uid(5000 + idx))
            ET.SubElement(el, "ReferenceType").text = "Book"
            ET.SubElement(el, "Title").text = f"Buch {idx}"
            ET.SubElement(el, "Year").text = "2024"
            ET.SubElement(el, "PlaceOfPublication").text = "Zuerich"
            ET.SubElement(el, "ISBN").text = "978-3-16-148410-0"
        build_index_from_snapshot(idx_path, ET.tostring(root_el, encoding="utf-8"), allowed_roots=(idx_dir,))
        index = SnapshotIndex(idx_path, allowed_roots=(idx_dir,))
        with unittest.mock.patch.object(pc, "MAX_DUPLICATE_BUCKET", 4):
            ctrl, data = run_project_check(index, categories=["duplicate"])
        self.assertFalse(ctrl["coverage_complete"])
        self.assertTrue(ctrl["truncated"])
        self.assertFalse(data["summary"]["coverage_complete"])
        self.assertEqual(data["summary"]["incomplete_checks"][0]["bucket_size"], 6)
        self.assertEqual(data["summary"]["incomplete_checks"][0]["omitted_items"], 2)

    def test_rc15_duplicate_persons_1000_identical_names_linear_memory(self):
        """Regression for RC14 P2-3: 1,000 identical normalized person names must use O(N) memory
        (< 5 MiB peak) instead of materializing an O(N^2) pair set."""
        import tracemalloc
        from citavi_bridge_mcp import project_check as pc

        person_rows = [
            {"id": _uid(6000 + idx), "firstName": "Anna", "lastName": "Mueller", "name": "Mueller, Anna"}
            for idx in range(1000)
        ]
        tracemalloc.start()
        try:
            findings, incomplete = pc._check_duplicate_persons(person_rows)
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(incomplete, [])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["subcategory"], "exact-normalized")
        self.assertEqual(len(findings[0]["ids"]), 1000)
        self.assertLess(peak_bytes, 5 * 1024 * 1024, f"peak memory too high: {peak_bytes} bytes")

    def test_rc15_invisible_chars_detected_in_reference_titles(self):
        """Invisible Unicode characters in Reference Title/Subtitle must also be reported."""
        idx_dir = self.root / "idx-inv-title"
        idx_path = idx_dir / "citavi-index.sqlite3"
        root_el = ET.Element("CitaviExchangeData", Version="6.0", ConnectionIdentifier=self.fixture.config.project_path)
        refs_el = ET.SubElement(root_el, "References")
        el = ET.SubElement(refs_el, "Reference", id=_uid(7001))
        ET.SubElement(el, "ReferenceType").text = "Book"
        ET.SubElement(el, "Title").text = "Datenschutz\u200brecht"
        ET.SubElement(el, "Year").text = "2024"
        ET.SubElement(el, "PlaceOfPublication").text = "Zuerich"
        build_index_from_snapshot(idx_path, ET.tostring(root_el, encoding="utf-8"), allowed_roots=(idx_dir,))
        index = SnapshotIndex(idx_path, allowed_roots=(idx_dir,))
        _, data = run_project_check(index, categories=["invisible_chars"])
        self.assertEqual(len(data["findings"]), 1)
        self.assertEqual(data["findings"][0]["subcategory"], "references")
        self.assertEqual(data["findings"][0]["ids"], [_uid(7001)])
        self.assertIn("U+200B", data["findings"][0]["description"])


if __name__ == "__main__":
    unittest.main()
