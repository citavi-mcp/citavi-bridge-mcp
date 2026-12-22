"""Regression tests closing all 3 P2 findings from the RC2/RC4 review (mcp-0.3.0-rc5)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import tracemalloc
import unittest
import xml.etree.ElementTree as ET

from citavi_bridge_mcp.exporters import _escape_bibtex, format_bibtex
from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot


def _build_snapshot_xml(
    refs: list[dict],
    *,
    persons: list[tuple[str, str, str]] = (),
    ref_authors: list[tuple[str, str]] = (),
    categories: list[tuple[str, str]] = (),
    ref_categories: list[tuple[str, str]] = (),
    keywords: list[tuple[str, str]] = (),
    ref_keywords: list[tuple[str, str]] = (),
    groups: list[tuple[str, str]] = (),
    ref_groups: list[tuple[str, str]] = (),
    knowledge_items: list[dict] = (),
    ki_categories: list[tuple[str, str]] = (),
) -> bytes:
    root = ET.Element("CitaviExchangeData", ConnectionIdentifier="cloud:rc5testproject000000000000000000")
    p_el = ET.SubElement(root, "Persons")
    for pid, first, last in persons:
        pe = ET.SubElement(p_el, "Person", id=pid)
        ET.SubElement(pe, "FirstName").text = first
        ET.SubElement(pe, "LastName").text = last

    c_el = ET.SubElement(root, "Categories")
    for cid, name in categories:
        ce = ET.SubElement(c_el, "Category", id=cid)
        ET.SubElement(ce, "Name").text = name

    k_el = ET.SubElement(root, "Keywords")
    for kid, name in keywords:
        ke = ET.SubElement(k_el, "Keyword", id=kid)
        ET.SubElement(ke, "Name").text = name

    g_el = ET.SubElement(root, "Groups")
    for gid, name in groups:
        ge = ET.SubElement(g_el, "Group", id=gid)
        ET.SubElement(ge, "Name").text = name

    r_el = ET.SubElement(root, "References")
    for r in refs:
        re_el = ET.SubElement(r_el, "Reference", id=r["id"])
        for tag, val in r.items():
            if tag == "id":
                continue
            ET.SubElement(re_el, tag).text = val

    def _add_links(section: str, links: list[tuple[str, str]]) -> None:
        if not links:
            return
        sec = ET.SubElement(root, section)
        for left, right in links:
            ET.SubElement(sec, "OnetoN").text = f"{left};{right}"

    _add_links("ReferenceAuthors", ref_authors)
    _add_links("ReferenceCategories", ref_categories)
    _add_links("ReferenceKeywords", ref_keywords)
    _add_links("ReferenceGroups", ref_groups)

    if knowledge_items:
        ki_el = ET.SubElement(root, "KnowledgeItems")
        for ki in knowledge_items:
            item = ET.SubElement(ki_el, "KnowledgeItem", id=ki["id"])
            for tag, val in ki.items():
                if tag == "id":
                    continue
                ET.SubElement(item, tag).text = val
    _add_links("KnowledgeItemCategories", ki_categories)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class Rc5ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rc5-reg-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # P2-1: Unicode/Umlaut case-insensitive search across authors, categories,
    #       keywords, groups, knowledge items, and entities (no SQLite ASCII lower() bug)
    # ------------------------------------------------------------------

    def test_p2_1_unicode_and_umlaut_filters_across_search_knowledge_and_entities(self):
        r1 = "00000001-0000-0000-0000-000000000001"
        r2 = "00000002-0000-0000-0000-000000000002"
        r3 = "00000003-0000-0000-0000-000000000003"
        r4 = "00000004-0000-0000-0000-000000000004"
        r5 = "00000005-0000-0000-0000-000000000005"
        p1, p2, p3, p4, p5 = (
            "aaaa0001-0000-0000-0000-000000000001",
            "aaaa0002-0000-0000-0000-000000000002",
            "aaaa0003-0000-0000-0000-000000000003",
            "aaaa0004-0000-0000-0000-000000000004",
            "aaaa0005-0000-0000-0000-000000000005",
        )
        c1, kw1, g1, ki1 = (
            "cccc0001-0000-0000-0000-000000000001",
            "dddd0001-0000-0000-0000-000000000001",
            "eeee0001-0000-0000-0000-000000000001",
            "ffff0001-0000-0000-0000-000000000001",
        )

        snap = _build_snapshot_xml(
            refs=[
                {"id": r1, "ReferenceType": "Book", "Title": "Öffentliches Wirtschaftsrecht", "Year": "2024"},
                {"id": r2, "ReferenceType": "Book", "Title": "Überblick zur Methodik", "Year": "2023"},
                {"id": r3, "ReferenceType": "JournalArticle", "Title": "Straßenverkehrsrecht", "Year": "2022"},
                {"id": r4, "ReferenceType": "Book", "Title": "Decomposed Umlaut Werk", "Year": "2021"},
                {"id": r5, "ReferenceType": "Book", "Title": "Prozent und Unterstrich", "Year": "2020"},
            ],
            persons=[
                (p1, "Änne", "Österreicher"),
                (p2, "Émile", "ÜBERALL"),
                (p3, "Groß", "Straße"),
                (p4, "Jürgen", "Mu\u0308ller"),  # NFD decomposed ü
                (p5, "A", "50%_Literal"),
            ],
            ref_authors=[(r1, p1), (r2, p2), (r3, p3), (r4, p4), (r5, p5)],
            categories=[(c1, "Öffentliches Recht")],
            ref_categories=[(r1, c1)],
            keywords=[(kw1, "Änderungsgesetz")],
            ref_keywords=[(r1, kw1)],
            groups=[(g1, "Übersichtsgruppe")],
            ref_groups=[(r1, g1)],
            knowledge_items=[
                {
                    "id": ki1,
                    "ReferenceID": r1,
                    "KnowledgeItemType": "ReferenceQuotation",
                    "QuotationType": "DirectQuotation",
                    "CoreStatement": "Übung zur Verhältnismäßigkeit",
                    "Text": "Änderungen im Öffentlichen Recht",
                }
            ],
            ki_categories=[(ki1, c1)],
        )

        db_path = self.root / "unicode.sqlite3"
        build_index_from_snapshot(db_path, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(db_path, allowed_roots=(self.root,))

        # Upper/lower umlauts, accents, ß/ss, and NFC vs NFD MUST all match
        for query_author, expected_id in (
            ("österreicher", r1),
            ("ÖSTERREICHER", r1),
            ("änne", r1),
            ("überall", r2),
            ("émile", r2),
            ("strasse", r3),
            ("STRASSE", r3),
            ("müller", r4),
            ("MÜLLER", r4),
            ("Mu\u0308ller", r4),
        ):
            ctrl, res = idx.search_references(author=query_author)
            self.assertEqual(ctrl["total"], 1, f"author={query_author!r} missed {expected_id}")
            self.assertEqual(res["references"][0]["id"], expected_id)

        # Category, keyword, group, knowledge_items, and entities filters also honor Unicode casefolding
        self.assertEqual(idx.search_references(category="öffentliches recht")[0]["total"], 1)
        self.assertEqual(idx.search_references(keyword="änderungsgesetz")[0]["total"], 1)
        self.assertEqual(idx.search_references(group="übersichtsgruppe")[0]["total"], 1)
        self.assertEqual(idx.search_knowledge_items(category="öffentliches recht")[0]["total"], 1)
        self.assertEqual(idx.list_entities("persons", query="österreicher")[0]["total"], 1)
        self.assertEqual(idx.list_entities("persons", query="strasse")[0]["total"], 1)

        # SQLite LIKE wildcards ('%' and '_') must match literally, not match every row
        ctrl_pct, res_pct = idx.search_references(author="50%_")
        self.assertEqual(ctrl_pct["total"], 1)
        self.assertEqual(res_pct["references"][0]["id"], r5)
        ctrl_only_pct, _ = idx.search_references(author="%")
        self.assertEqual(ctrl_only_pct["total"], 1)

    # ------------------------------------------------------------------
    # P2-2: Single-pass BibTeX escaping (no double-escaping of \textbackslash{} etc.)
    #       plus verbatim DOI / URL preservation
    # ------------------------------------------------------------------

    def test_p2_2_bibtex_single_pass_escaping_and_verbatim_doi_url(self):
        raw = r"Pfad C:\Temp\{A} 100% & $1 #2 _3 ~4 ^5"
        escaped = _escape_bibtex(raw)
        self.assertEqual(
            escaped,
            r"Pfad C:\textbackslash{}Temp\textbackslash{}\{A\} 100\% \& \$1 \#2 \_3 \textasciitilde{}4 \textasciicircum{}5",
        )
        # Never corrupt command braces of \textbackslash{}, \textasciitilde{}, \textasciicircum{}
        self.assertNotIn(r"\textbackslash\{\}", escaped)
        self.assertNotIn(r"\textasciitilde\{\}", escaped)
        self.assertNotIn(r"\textasciicircum\{\}", escaped)

        bib = format_bibtex([
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "reference_type": "JournalArticle",
                "title": r"A\B ~ C^2 & 100% {Kern}",
                "subtitle": "",
                "year": "2025",
                "authors": "Österreicher, Änne",
                "periodical": "Zeitschrift_Recht",
                "doi": "10.1000/abc_123%2F(x)",
                "online_address": "https://example.org/a_b?x=1&y=2#sec{1}",
                "citation_key": "",
            }
        ])
        self.assertIn(r"title = {{A\textbackslash{}B \textasciitilde{} C\textasciicircum{}2 \& 100\% \{Kern\}}}", bib)
        # DOI & URL remain usable verbatim identifiers (not mangled with \_ or \&), braces neutralized safely
        self.assertIn("doi = {10.1000/abc_123%2F(x)}", bib)
        self.assertIn("url = {https://example.org/a_b?x=1&y=2#sec%7B1%7D}", bib)

        # Verify global BibTeX brace balance (ignoring escaped \{ and \})
        depth = 0
        i = 0
        while i < len(bib):
            if bib[i] == "\\" and i + 1 < len(bib) and bib[i + 1] in "{}":
                i += 2
                continue
            if bib[i] == "{":
                depth += 1
            elif bib[i] == "}":
                depth -= 1
                self.assertGreaterEqual(depth, 0)
            i += 1
        self.assertEqual(depth, 0)

    # ------------------------------------------------------------------
    # P2-3: Bounded-memory O(N + limit) duplicate detection with exact top-limit ranking
    # ------------------------------------------------------------------

    def test_p2_3_find_duplicates_bounded_memory_and_exact_ranking_on_large_bucket(self):
        # 1,000 references sharing the exact same title => 499,500 theoretical pairs!
        # Plus inside that bucket:
        #   - refs 0005 & 0006 share DOI + ISBN + title (3 evidences -> MUST rank #1)
        #   - refs 0010 & 0011 share DOI + title (2 evidences -> MUST rank #2)
        #   - remaining top-23 MUST be the exact lexicographically smallest (0000, 0001)..(0000, 0023)
        n = 1000
        refs = []
        for idx_num in range(n):
            rid = f"{idx_num:08d}-0000-0000-0000-000000000000"
            rec = {"id": rid, "ReferenceType": "Book", "Title": "Sammelrezension", "Year": "2024"}
            if idx_num in (5, 6):
                rec["DOI"] = "10.1000/triple.match"
                rec["ISBN"] = "978-3-406-70000-2"
            elif idx_num in (10, 11):
                rec["DOI"] = "10.1000/double.match"
            refs.append(rec)

        snap = _build_snapshot_xml(refs=refs)
        db_path = self.root / "dups-large.sqlite3"
        build_index_from_snapshot(db_path, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(db_path, allowed_roots=(self.root,))

        tracemalloc.start()
        try:
            t0 = time.perf_counter()
            ctrl, data = idx.find_duplicates_in_index(limit=25)
            elapsed = time.perf_counter() - t0
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        cands = data["candidates"]
        self.assertEqual(len(cands), 25)
        self.assertEqual(ctrl["returned"], 25)
        self.assertTrue(ctrl["truncated"])
        self.assertEqual(ctrl["candidate_count"], n * (n - 1) // 2)  # exact 499,500 without materializing them!

        # Exact tier & lexicographical ordering
        self.assertEqual((cands[0]["left_id"], cands[0]["right_id"]), (refs[5]["id"], refs[6]["id"]))
        self.assertEqual(cands[0]["evidence"], ["same-valid-doi", "same-valid-isbn", "same-normalized-title"])
        self.assertEqual((cands[1]["left_id"], cands[1]["right_id"]), (refs[10]["id"], refs[11]["id"]))
        self.assertEqual(cands[1]["evidence"], ["same-valid-doi", "same-normalized-title"])
        for pos in range(2, 25):
            expected_right = refs[pos - 1]["id"]
            self.assertEqual((cands[pos]["left_id"], cands[pos]["right_id"]), (refs[0]["id"], expected_right))
            self.assertEqual(cands[pos]["evidence"], ["same-normalized-title"])

        # Strict memory & speed guard: materializing 499,500 dicts would take >120 MiB and multiple seconds.
        self.assertLess(peak_bytes, 12 * 1024 * 1024, f"Peak memory too high: {peak_bytes} bytes")
        self.assertLess(elapsed, 2.0, f"Duplicate scan too slow: {elapsed:.3f}s")

    def test_p2_3_find_duplicates_non_truncated_and_multi_isbn_exact(self):
        refs = [
            {"id": "00000001-0000-0000-0000-000000000000", "Title": "Band A", "ISBN": "978-3-406-70000-2; 978-0-306-40615-7"},
            {"id": "00000002-0000-0000-0000-000000000000", "Title": "Band B", "ISBN": "978-3-406-70000-2; 978-0-306-40615-7"},
            {"id": "00000003-0000-0000-0000-000000000000", "Title": "Band A", "DOI": "10.1000/a"},
            {"id": "00000004-0000-0000-0000-000000000000", "Title": "Band A", "DOI": "10.1000/a"},
        ]
        snap = _build_snapshot_xml(refs=refs)
        db_path = self.root / "dups-small.sqlite3"
        build_index_from_snapshot(db_path, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(db_path, allowed_roots=(self.root,))

        ctrl, data = idx.find_duplicates_in_index(limit=50)
        self.assertFalse(ctrl["truncated"])
        # Unique pairs: (3,4)[2 ev], (1,2)[1 ev: isbn deduplicated], (1,3)[1 ev: title], (1,4)[1 ev: title] => 4 pairs
        self.assertEqual(ctrl["candidate_count"], 4)
        self.assertEqual(ctrl["returned"], 4)
        full_pairs = [(c["left_id"][:8], c["right_id"][:8], c["evidence"]) for c in data["candidates"]]
        self.assertEqual(full_pairs, [
            ("00000003", "00000004", ["same-valid-doi", "same-normalized-title"]),
            ("00000001", "00000002", ["same-valid-isbn"]),
            ("00000001", "00000003", ["same-normalized-title"]),
            ("00000001", "00000004", ["same-normalized-title"]),
        ])

        # RC6 regression: candidate_count MUST remain exact and identical (4) for EVERY truncated limit (1, 2, 3)
        for lim in (1, 2, 3, 4):
            c_lim, d_lim = idx.find_duplicates_in_index(limit=lim)
            self.assertEqual(c_lim["candidate_count"], 4, f"candidate_count drifted at limit={lim}")
            self.assertEqual(c_lim["returned"], lim)
            self.assertEqual(c_lim["truncated"], lim < 4)
            got_pairs = [(c["left_id"][:8], c["right_id"][:8], c["evidence"]) for c in d_lim["candidates"]]
            self.assertEqual(got_pairs, full_pairs[:lim])

    def test_rc6_multi_isbn_overlapping_signatures_and_large_multi_isbn_bucket(self):
        # Overlapping multi-ISBN signatures + single-ISBN + DOI + title combinations:
        # verify exact equivalence with brute-force pair set across ALL limits (1..total+1).
        i1 = "978-3-406-70000-2"
        i2 = "978-0-306-40615-7"
        i3 = "978-3-16-148410-0"
        refs = [
            {"id": "00000001-0000-0000-0000-000000000000", "Title": "T1", "DOI": "10.1000/d1", "ISBN": f"{i1}; {i2}"},
            {"id": "00000002-0000-0000-0000-000000000000", "Title": "T1", "DOI": "10.1000/d1", "ISBN": f"{i1}; {i2}; {i3}"},
            {"id": "00000003-0000-0000-0000-000000000000", "Title": "T2", "DOI": "10.1000/d1", "ISBN": f"{i2}; {i3}"},
            {"id": "00000004-0000-0000-0000-000000000000", "Title": "T1", "ISBN": f"{i2}; {i3}"},
            {"id": "00000005-0000-0000-0000-000000000000", "Title": "T3", "ISBN": i2},
            {"id": "00000006-0000-0000-0000-000000000000", "Title": "T3", "ISBN": f"{i1}; {i3}"},
            {"id": "00000007-0000-0000-0000-000000000000", "Title": "T4", "ISBN": f"{i1}; {i2}"},
        ]
        snap = _build_snapshot_xml(refs=refs)
        db_path = self.root / "dups-overlap.sqlite3"
        build_index_from_snapshot(db_path, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(db_path, allowed_roots=(self.root,))

        full_ctrl, full_data = idx.find_duplicates_in_index(limit=100)
        self.assertFalse(full_ctrl["truncated"])
        expected_total = full_ctrl["candidate_count"]
        self.assertEqual(expected_total, len(full_data["candidates"]))
        self.assertGreater(expected_total, 10)

        for lim in (1, 2, 5, expected_total - 1, expected_total):
            c_lim, d_lim = idx.find_duplicates_in_index(limit=lim)
            self.assertEqual(c_lim["candidate_count"], expected_total, f"mismatch at limit={lim}")
            self.assertEqual(c_lim["returned"], lim)
            self.assertEqual(c_lim["truncated"], lim < expected_total)
            self.assertEqual(d_lim["candidates"], full_data["candidates"][:lim])

        # Large multi-ISBN bucket (500 refs sharing the exact same 2 ISBNs => 124,750 pairs, NOT 249,500)
        big_refs = [
            {"id": f"{k:08d}-0000-0000-0000-000000000000", "Title": f"Eindeutig {k}", "ISBN": f"{i1}; {i2}"}
            for k in range(500)
        ]
        db_big = self.root / "dups-big-multi-isbn.sqlite3"
        build_index_from_snapshot(db_big, _build_snapshot_xml(refs=big_refs), allowed_roots=(self.root,))
        idx_big = SnapshotIndex(db_big, allowed_roots=(self.root,))
        c_big, d_big = idx_big.find_duplicates_in_index(limit=10)
        self.assertTrue(c_big["truncated"])
        self.assertEqual(c_big["returned"], 10)
        self.assertEqual(c_big["candidate_count"], 500 * 499 // 2)
        self.assertEqual(len(d_big["candidates"]), 10)


if __name__ == "__main__":
    unittest.main()
