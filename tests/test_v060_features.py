"""Comprehensive v0.6.0 unit tests for Citavi Bridge MCP."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from citavi_bridge_mcp.chapter_sync import build_plan
from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.word_placeholders import (
    extract_word_placeholders_bytes,
)
from citavi_bridge_mcp.write_proposals import (
    build_assign_categories_batch_proposal,
    build_assign_groups_batch_proposal,
    build_assign_keywords_batch_proposal,
    build_composite_plan_proposal,
    build_create_categories_proposal,
    build_merge_persons_proposal,
    build_replace_reference_persons_proposal,
    build_undo_proposal,
    parse_bibtex_entries,
    parse_csl_json_entries,
)

REF1 = "11111111-1111-1111-1111-111111111111"
REF2 = "22222222-2222-2222-2222-222222222222"
PER1 = "33333333-3333-3333-3333-333333333333"
PERSON1 = "44444444-4444-4444-4444-444444444444"
PERSON2 = "55555555-5555-5555-5555-555555555555"
CAT1 = "66666666-6666-6666-6666-666666666666"
CAT2 = "77777777-7777-7777-7777-777777777777"


def _make_sample_docx() -> bytes:
    """Create a minimal valid .docx with headings, body citation, and footnote citation with Prefix/PageRange/Suffix."""
    ph1_json = json.dumps({
        "Entries": [{
            "ReferenceId": REF1,
            "Prefix": "Vgl.",
            "PageRange": {"OriginalString": "Rz. 29"},
            "Suffix": "die restliche Literatur laesst sich nicht aus",
            "Reference": {"Title": "Kommentar OR"},
        }]
    }).encode("utf-8")
    ph1_b64 = base64.b64encode(ph1_json).decode("ascii")

    ph2_json = json.dumps({
        "Entries": [{
            "ReferenceId": REF2,
            "Prefix": "",
            "PageRange": "S. 42",
            "Suffix": "",
            "Reference": {"Title": "Monografie"},
        }]
    }).encode("utf-8")
    ph2_b64 = base64.b64encode(ph2_json).decode("ascii")

    doc_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Fuenfter Abschnitt</w:t></w:r></w:p>
    <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Par. 5 Grundlagen</w:t></w:r></w:p>
    <w:p>
      <w:r><w:t>Haupttext mit Fussnote.</w:t></w:r>
      <w:r><w:footnoteReference w:id="939"/></w:r>
    </w:p>
    <w:p>
      <w:r><w:instrText>ADDIN CitaviPlaceholder{{{ph2_b64}}}</w:instrText></w:r>
      <w:r><w:t>Monografie, S. 42</w:t></w:r>
    </w:p>
  </w:body>
</w:document>"""

    fn_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:footnote w:id="939">
    <w:p>
      <w:r><w:instrText>ADDIN CitaviPlaceholder{{{ph1_b64}}}</w:instrText></w:r>
      <w:r><w:t>Vgl. ebd., Rz. 29, die restliche Literatur laesst sich nicht aus</w:t></w:r>
    </w:p>
  </w:footnote>
</w:footnotes>"""

    styles_xml = """<?xml version="1.0" encoding="utf-8"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:styleId="Heading1"><w:name w:val="Heading 1"/></w:style>
  <w:style w:styleId="Heading2"><w:name w:val="Heading 2"/></w:style>
</w:styles>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/footnotes.xml", fn_xml)
        zf.writestr("word/styles.xml", styles_xml)
    return buf.getvalue()


class TestV060Proposals(unittest.TestCase):
    def test_replace_reference_persons_and_merge_delete_empty(self):
        xml_str = build_replace_reference_persons_proposal(REF1, "Authors", [PERSON1, PERSON2])
        root = ET.fromstring(xml_str)
        self.assertEqual(root.get("operation"), "replace-reference-persons")
        p_el = root.find("people")
        self.assertIsNotNone(p_el)
        self.assertEqual(p_el.get("role"), "Authors")
        self.assertEqual([c.get("id") for c in p_el.findall("person")], [PERSON1, PERSON2])

        merge_xml = build_merge_persons_proposal(PERSON1, PERSON2, delete_empty_source=True)
        m_root = ET.fromstring(merge_xml)
        self.assertEqual(m_root.find("people").get("deleteEmptySource"), "true")

    def test_categories_and_batch_tag_proposals(self):
        cat_xml = build_create_categories_proposal([
            ["Fuenfter Abschnitt", "Par. 5 Grundlagen"],
            ["Fuenfter Abschnitt", "Par. 6 Rechtsfolgen"],
        ])
        root = ET.fromstring(cat_xml)
        self.assertEqual(root.get("operation"), "create-categories")
        self.assertEqual(len(root.findall("path")), 2)

        for fn, expected_op in (
            (build_assign_categories_batch_proposal, "assign-categories-batch"),
            (build_assign_groups_batch_proposal, "assign-groups"),
            (build_assign_keywords_batch_proposal, "assign-keywords"),
        ):
            b_xml = fn([
                {"reference_id": REF1, "expected_ids": [], "target_ids": [CAT1]},
                {"reference_id": REF2, "expected_ids": [CAT1], "target_ids": [CAT1, CAT2]},
            ])
            b_root = ET.fromstring(b_xml)
            self.assertEqual(b_root.get("operation"), expected_op)
            self.assertEqual(len(b_root.findall("assignment")), 2)

    def test_composite_plan_and_undo_composite(self):
        comp_xml = build_composite_plan_proposal([
            {"operation": "apply-batch", "edits": [
                {"reference_id": REF1, "field": "Title", "value": "Neuer Titel"},
                {"reference_id": REF2, "field": "Date", "value": "2026-12-13"},
            ]},
            {"operation": "set-reference-periodical", "reference_id": REF1, "periodical_id": PER1},
            {"operation": "replace-reference-persons", "reference_id": REF1, "role": "Authors", "person_ids": [PERSON2]},
            {"operation": "import-record", "reference_type": "Book", "fields": {"Title": "Neu 1", "Year": "2025"}},
            {"operation": "import-record", "reference_type": "JournalArticle", "fields": {"Title": "Neu 2", "Year": "2026"}},
        ])
        root = ET.fromstring(comp_xml)
        self.assertEqual(root.get("operation"), "composite-plan")
        steps = root.findall("step")
        self.assertEqual(len(steps), 5)
        self.assertEqual([s.get("operation") for s in steps], [
            "apply-batch", "set-reference-periodical", "replace-reference-persons", "import-record", "import-record",
        ])

        with self.assertRaises(BridgeError):
            build_composite_plan_proposal([
                {"operation": "import-record", "reference_type": "Book", "fields": {"Title": "X"}, "existing_id": REF1},
            ])

        undo_xml = build_undo_proposal("undo-composite", "a" * 32)
        u_root = ET.fromstring(undo_xml)
        self.assertEqual(u_root.get("operation"), "undo-composite")

    def test_bibtex_and_csl_json_parsing(self):
        bib = """
@book{foucault1976,
  author = {Foucault, Michel},
  title = {{Ueberwachen} und Strafen},
  year = {1976},
  publisher = {Suhrkamp},
  address = {Frankfurt am Main},
  isbn = {978-3-518-27784-3}
}
@article{muster2025,
  author = {Max Muster and Anna Beispiel},
  title = {Grundrechte im Verwaltungsrecht},
  journal = {ZSR},
  year = {2025},
  volume = {144},
  pages = {10-35},
  doi = {10.1234/zsr.2025.10}
}
"""
        entries = parse_bibtex_entries(bib)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["reference_type"], "Book")
        self.assertEqual(entries[0]["fields"]["Title"], "Ueberwachen und Strafen")
        self.assertEqual(entries[0]["fields"]["PlaceOfPublication"], "Frankfurt am Main")
        self.assertEqual(entries[0]["authors"], [{"last": "Foucault", "first": "Michel"}])
        self.assertEqual(entries[1]["reference_type"], "JournalArticle")
        self.assertEqual(entries[1]["periodical"], "ZSR")
        self.assertEqual(len(entries[1]["authors"]), 2)

        csl = json.dumps([
            {
                "type": "book",
                "title": "Staatsrecht",
                "author": [{"family": "Haefelin", "given": "Ulrich"}],
                "issued": {"date-parts": [[2020]]},
                "publisher": "Schulthess",
                "publisher-place": "Zuerich",
            },
            {
                "type": "webpage",
                "title": "Medienmitteilung",
                "URL": "https://admin.ch/test",
                "issued": {"date-parts": [[2026, 12, 1]]},
            },
        ])
        csl_entries = parse_csl_json_entries(csl)
        self.assertEqual(len(csl_entries), 2)
        self.assertEqual(csl_entries[0]["fields"]["PlaceOfPublication"], "Zuerich")
        self.assertEqual(csl_entries[1]["reference_type"], "InternetDocument")
        self.assertEqual(csl_entries[1]["fields"]["Date"], "2026-12-01")


class TestV060WordAndIndex(unittest.TestCase):
    def test_visible_notes_follow_accepted_revisions(self):
        from types import SimpleNamespace
        from citavi_bridge_mcp.tools import Tools

        with zipfile.ZipFile(io.BytesIO(_make_sample_docx())) as doc:
            entries = {n: doc.read(n).decode() for n in doc.namelist()}
        anchor = '<w:r><w:footnoteReference w:id="939"/></w:r>'
        notes = entries["word/footnotes.xml"]
        template = notes[notes.index('<w:footnote w:id='):notes.index("</w:footnote>")+13]
        extra = template.replace('id="939"', 'id="938"')
        endnotes = notes.replace("footnote", "endnote")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            src = base / "changes.docx"
            config = SimpleNamespace(input_roots=(base,), output_root=base / "out",
                                     bridge_root=base / "bridge", project_type="DesktopSQLite")
            tools = Tools(SimpleNamespace(config=config))

            def read(**kw):
                return tools.list_word_placeholders(str(src), **kw)["data"]

            def write(prefix, suffix="", additional_note=""):
                body = entries["word/document.xml"].replace(anchor, prefix + anchor)
                body = body.replace("</w:body>", suffix + "</w:body>")
                with zipfile.ZipFile(src, "w") as doc:
                    doc.writestr("word/document.xml", body)
                    doc.writestr("word/footnotes.xml", notes.replace(template, extra + template + additional_note))
                    doc.writestr("word/endnotes.xml", endnotes)

            prior = anchor.replace("939", "938")
            write(prior)
            self.assertEqual(read(footnote_number=1)["placeholders"][0]["note_id"], "938")
            write("")
            baseline = read()
            self.assertEqual(baseline["ignored_notes"], {"unanchored": 2, "ambiguous": 0})
            for tag in ("del", "moveFrom"):
                with self.subTest(tag=tag):
                    # Deleted old reference, deleted endnote and a second, removed
                    # occurrence of the retained anchor below a different heading.
                    def hidden(value):
                        return f'<w:{tag} w:id="7" w:author="Test">{value}</w:{tag}>'
                    heading = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>New</w:t></w:r></w:p>'
                    write(hidden(prior + anchor.replace("footnote", "endnote")),
                          heading + "<w:p>" + hidden(anchor) + "</w:p>")
                    self.assertEqual(read()["placeholders"], baseline["placeholders"])
                    self.assertEqual(read(footnote_id="938")["total"], 0)
                    page = read(footnote_number=1, limit=1)
                    self.assertEqual((page["total"], page["placeholders"][0]["note_id"]), (1, "939"))
            for tag in ("ins", "moveTo"):
                write(f'<w:{tag} w:id="4" w:author="Test">{prior}</w:{tag}>')
                self.assertEqual(read(footnote_number=2)["placeholders"][0]["note_id"], "939")
            write(anchor)
            self.assertEqual(read()["ignored_notes"]["ambiguous"], 1)
            self.assertEqual(read(footnotes_only=True)["total"], 0)
            write("", additional_note=template)
            self.assertEqual(read()["ignored_notes"]["ambiguous"], 2)
            self.assertEqual(read(footnotes_only=True)["total"], 0)

    def test_paginated_footnotes_and_numbering(self):
        from types import SimpleNamespace
        from citavi_bridge_mcp.tools import Tools
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            src = base / "example.docx"
            config = SimpleNamespace(input_roots=(base,), output_root=base / "out",
                                     bridge_root=base / "bridge", project_type="DesktopSQLite")
            tools = Tools(SimpleNamespace(config=config))
            with zipfile.ZipFile(io.BytesIO(_make_sample_docx())) as doc:
                entries = {n: doc.read(n).decode() for n in doc.namelist()}
            def fixture(restart):
                # 2000 anchors, 909 footnotes with fields, reverse storage order and unrelated XML IDs.
                with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as doc:
                    anchor = '<w:r><w:footnoteReference w:id="939"/></w:r>'
                    anchors = "".join(anchor.replace("939",str(i+3000)) for i in range(2000))
                    doc.writestr("word/document.xml", entries["word/document.xml"].replace(anchor, anchors))
                    notes = entries["word/footnotes.xml"]
                    template = notes[notes.index('<w:footnote w:id='):notes.index("</w:footnote>")+13]
                    fields = "".join(template.replace('id="939"', 'id="%d"' % (3000+i)) for i in range(908,-1,-1))
                    doc.writestr("word/footnotes.xml", notes.replace(template, fields))
                    doc.writestr("word/settings.xml", '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnotePr><w:numStart w:val="3"/><w:numRestart w:val="'+restart+'"/></w:footnotePr></w:settings>')
            def find(**kw):
                return tools.list_word_placeholders(str(src), **kw)["data"]
            fixture("continuous")
            page = find(footnotes_only=True, limit=5, offset=905)
            self.assertEqual((page["total"],page["returned"],page["has_more"]), (909,4,False))
            self.assertEqual([p["footnote_number"] for p in page["placeholders"]], [908,909,910,911])
            self.assertEqual(find(reference_id=REF1.upper(),footnote_number=6)["placeholders"][0]["note_id"], "3003")
            self.assertEqual(find(footnote_id="3003",reference_id=REF2)["total"],0)
            self.assertEqual(find(offset=9999)["returned"],0)
            with self.assertRaises(BridgeError):
                find(limit=501)
            fixture("eachPage")
            self.assertIsNone(find(footnote_id="3003")["placeholders"][0]["footnote_number"])

    def test_word_placeholders_and_chapter_diff(self):
        docx_bytes = _make_sample_docx()
        res = extract_word_placeholders_bytes(docx_bytes, max_level=3)
        self.assertEqual(res["placeholder_count"], 2)
        fn_ph = [p for p in res["placeholders"] if p["location"] == "footnote"]
        self.assertEqual(len(fn_ph), 1)
        self.assertEqual(fn_ph[0]["note_id"], "939")
        self.assertEqual(fn_ph[0]["footnote_number"], 1)
        self.assertEqual(fn_ph[0]["reference_id"], REF1)
        self.assertEqual(fn_ph[0]["prefix"], "Vgl.")
        self.assertEqual(fn_ph[0]["page_range"], "Rz. 29")
        self.assertIn("restliche Literatur", fn_ph[0]["suffix"])
        self.assertEqual(fn_ph[0]["chapter_path"], ["Fuenfter Abschnitt", "Par. 5 Grundlagen"])

        only_suf = extract_word_placeholders_bytes(docx_bytes, only_with_suffix_or_prefix=True)
        self.assertEqual(only_suf["placeholder_count"], 1)

        references = {p["reference_id"]: {"title": "T", "parent_id": "", "category_ids": []} for p in res["placeholders"]}
        plan = build_plan(res, [{"id": CAT1, "name": "Fuenfter Abschnitt"}], references, None, None)
        self.assertEqual(plan["creates"], [["Fuenfter Abschnitt", "Par. 5 Grundlagen"]])
        self.assertEqual(len(plan["assignments"]), 2)

    def test_dissertation_checklist_missing_place_and_import_duplicates(self):
        snap_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<CitaviExchangeData Version="7.0.0.0" ConnectionIdentifier="abc123456789012345678901234567890" ProjectKey="k1" ProjectPath="cloud:abc123456789012345678901234567890" ProjectName="Dissertation">
  <Persons>
    <Person id="{PERSON1}"><LastName>Muster</LastName><FirstName>Max</FirstName></Person>
  </Persons>
  <References>
    <Reference id="{REF1}">
      <ReferenceType>Book</ReferenceType>
      <Title>Ohne Ort Buch</Title>
      <Year>2024</Year>
      <ISBN>978-3-7272-0743-3</ISBN>
    </Reference>
    <Reference id="{REF2}">
      <ReferenceType>CourtDecision</ReferenceType>
      <Title>BGE 145 I 1</Title>
      <Year>2019</Year>
    </Reference>
  </References>
  <ReferenceAuthors>
    <OnetoN>{REF1};{PERSON1}</OnetoN>
  </ReferenceAuthors>
</CitaviExchangeData>"""
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            db_path = tdir / "idx.sqlite3"
            build_index_from_snapshot(db_path, snap_xml.encode("utf-8"), allowed_roots=(tdir,))
            idx = SnapshotIndex(db_path, allowed_roots=(tdir,), expected_project_matcher=lambda p: True)

            st = idx.index_status()
            self.assertTrue(st["index_present"])
            self.assertFalse(st["index_stale"])

            _, full_data = idx.list_references_full(filter={"missing_place": True})
            self.assertEqual(len(full_data["references"]), 2)

            _, chk = idx.audit_dissertation_checklist()
            self.assertEqual(chk["counts"]["court_decisions"], 1)
            self.assertEqual(chk["counts"]["missing_place"], 1)
            self.assertEqual(chk["counts"]["missing_author"], 0)

            dups = idx.find_import_duplicates([
                {"fields": {"Title": "Anderer Titel", "Isbn": "9783727207433"}},
                {"fields": {"Title": "Ganz Neues Werk"}},
            ])
            self.assertEqual(len(dups), 1)
            self.assertEqual(dups[0]["matches"][0]["id"], REF1)
            self.assertEqual(dups[0]["matches"][0]["match_by"], "isbn")

    def test_malformed_numeric_placeholder_fields_and_schema_v4(self):
        from citavi_bridge_mcp.index import INDEX_SCHEMA_VERSION
        self.assertEqual(INDEX_SCHEMA_VERSION, "5")
        bad_payload = json.dumps({"Entries": [{"ReferenceId": 12345, "Reference": {"Title": 999}}]})
        b64 = base64.b64encode(bad_payload.encode("utf-8")).decode("ascii")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", f'''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:instrText>ADDIN CitaviPlaceholder{{{b64}}}</w:instrText></w:r></w:p>
  </w:body>
</w:document>''')
        with self.assertRaises(BridgeError) as ctx:
            extract_word_placeholders_bytes(buf.getvalue())
        self.assertEqual(ctx.exception.code, "malformed-citavi-placeholder")

        bad_prefix_payload = json.dumps({"Entries": [{"ReferenceId": REF1, "Prefix": 123, "Reference": {"Title": "OK"}}]})
        b64_p = base64.b64encode(bad_prefix_payload.encode("utf-8")).decode("ascii")
        buf_p = io.BytesIO()
        with zipfile.ZipFile(buf_p, "w") as zf:
            zf.writestr("word/document.xml", f'''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:instrText>ADDIN CitaviPlaceholder{{{b64_p}}}</w:instrText></w:r></w:p>
  </w:body>
</w:document>''')
        with self.assertRaises(BridgeError) as ctx2:
            extract_word_placeholders_bytes(buf_p.getvalue(), only_with_suffix_or_prefix=True)
        self.assertEqual(ctx2.exception.code, "malformed-citavi-placeholder")

    def test_v064_envelope_ttl_cap_and_rebaseline_verification_outcome(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        from fixtures import Fixture
        from citavi_bridge_mcp.write_transport import PlanWriteTransport, invoke_write

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            fixture.manifest.set("planProtocol", "1")
            fixture.manifest.set("cloudMode", "CloudOriginalWrites")
            fixture.write_manifest()
            transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")

            captured_xml: list[bytes] = []

            def fake_publish(path, data, **kwargs):
                captured_xml.append(data)
                raise OSError("stop-after-capture")

            with patch("citavi_bridge_mcp.write_transport.publish_new", side_effect=fake_publish):
                with self.assertRaises(BridgeError):
                    transport._execute_write_op("create-archive", {}, (), timeout_override=300.0)

            self.assertEqual(len(captured_xml), 1)
            import xml.etree.ElementTree as ET
            cmd = ET.fromstring(captured_xml[0])
            exp = datetime.fromisoformat(cmd.attrib["expiresUtc"].replace("Z", "+00:00"))
            delta = (exp - datetime.now(timezone.utc)).total_seconds()
            self.assertGreater(delta, 60.0)
            self.assertLessEqual(delta, 125.0)

            # Verify that archive verification / snapshot errors during rebaseline ALWAYS return
            # rejected-before-mutation (NEVER failed-or-unknown), even if execution.published is True.
            arc_file = fixture.inputs / "Test-20261214-073720-d6f4f767.ctv6archive"
            arc_file.write_bytes(b"not-a-zip")

            def fake_snapshot(_self):
                from citavi_bridge_mcp.execution import record
                record({}, published=True)
                return b"<CitaviExchangeData><References /></CitaviExchangeData>", {}

            with patch("citavi_bridge_mcp.client.FileClient.snapshot", fake_snapshot):
                res = invoke_write(transport, "rebaseline_write_state", archive_evidence_path=str(arc_file))
            self.assertEqual(res["control"]["outcome"], "rejected-before-mutation")
            self.assertEqual(res["control"]["code"], "archive-zip-invalid")

            # Unexpected FileNotFoundError during verification after snapshot publication -> rejected-before-mutation
            with patch("citavi_bridge_mcp.client.FileClient.snapshot", fake_snapshot), patch(
                "citavi_bridge_mcp.archive_evidence.verify_and_write_archive_evidence",
                side_effect=FileNotFoundError("vanished"),
            ):
                res_fnf = invoke_write(transport, "rebaseline_write_state", archive_evidence_path=str(arc_file))
            self.assertEqual(res_fnf["control"]["outcome"], "rejected-before-mutation")

            # Snapshot failure itself -> rejected-before-mutation
            def failing_snapshot(_self):
                from citavi_bridge_mcp.execution import record
                record({}, published=True)
                raise BridgeError("project-identity-changed", "failed-or-unknown")

            with patch("citavi_bridge_mcp.client.FileClient.snapshot", failing_snapshot):
                res_snap = invoke_write(transport, "rebaseline_write_state", archive_evidence_path=str(arc_file))
            self.assertEqual(res_snap["control"]["outcome"], "rejected-before-mutation")

    def test_v065_uncached_cloud_attachment_and_malformed_cache_path(self):
        import sqlite3
        from datetime import datetime, timezone
        from fixtures import Fixture
        from citavi_bridge_mcp.archive_evidence import verify_and_write_archive_evidence

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            loc_id = "22222222-2222-2222-2222-222222222222"

            def _make_archive_with_att(arc_path: Path, db_uri: str, pdf_bytes: bytes):
                db_path = tdir / f"tmp_{arc_path.stem}.ctv6"
                conn = sqlite3.connect(str(db_path))
                try:
                    conn.execute("CREATE TABLE Reference (ID TEXT PRIMARY KEY)")
                    conn.execute("CREATE TABLE Location (ID TEXT PRIMARY KEY, ReferenceID TEXT, Address TEXT)")
                    conn.execute("INSERT INTO Reference (ID) VALUES (?)", (REF1,))
                    db_addr = json.dumps({"LinkedResourceType": 1, "UriString": db_uri})
                    conn.execute("INSERT INTO Location (ID, ReferenceID, Address) VALUES (?, ?, ?)", (loc_id, REF1, db_addr))
                    conn.commit()
                finally:
                    conn.close()
                info = json.dumps({
                    "OriginalProjectName": fixture.config.project_name,
                    "ArchiveDateTime": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                }).encode("utf-8")
                with zipfile.ZipFile(arc_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("ArchiveInfo.json", info)
                    zf.writestr("project.ctv6", db_path.read_bytes())
                    zf.writestr(f"Citavi Attachments/{db_uri}", pdf_bytes)
                db_path.unlink()

            arc = fixture.inputs / "Test-20261214-080000-11223344.ctv6archive"
            _make_archive_with_att(arc, "doc.pdf", b"%PDF-1.4\nhello")

            # 1. Uncached cloud attachment (LinkedResourceType==2, no CacheFilePath) -> ACCEPT
            snap_ok = fixture.output / "snap-ok.xml"
            addr_cloud = json.dumps({"LinkedResourceType": 2, "UriString": "doc.pdf"})
            snap_ok.write_text(
                f'<CitaviExchangeData><References><Reference id="{REF1}"><Title>T</Title></Reference></References>'
                f'<Locations><Location id="{loc_id}"><ReferenceID>{REF1}</ReferenceID><Address>{addr_cloud}</Address></Location></Locations>'
                f'</CitaviExchangeData>',
                encoding="utf-8",
            )
            ev = verify_and_write_archive_evidence(fixture.config, str(arc), snapshot_or_plan_path=str(snap_ok))
            self.assertEqual(ev["attachments_verified"], 1)

            # 2. Uncached local attachment (LinkedResourceType==1, no CacheFilePath) -> REJECT
            snap_lrt1 = fixture.output / "snap-lrt1.xml"
            addr_local = json.dumps({"LinkedResourceType": 1, "UriString": "doc.pdf"})
            snap_lrt1.write_text(
                f'<CitaviExchangeData><References><Reference id="{REF1}"><Title>T</Title></Reference></References>'
                f'<Locations><Location id="{loc_id}"><ReferenceID>{REF1}</ReferenceID><Address>{addr_local}</Address></Location></Locations>'
                f'</CitaviExchangeData>',
                encoding="utf-8",
            )
            with self.assertRaises(BridgeError) as c1:
                verify_and_write_archive_evidence(fixture.config, str(arc), snapshot_or_plan_path=str(snap_lrt1))
            self.assertEqual(c1.exception.code, "archive-cache-path-missing")

            # 3. Malformed CacheFilePath (boolean false and numeric 123) -> REJECT
            for bad_val in (False, 123):
                snap_bad = fixture.output / f"snap-bad-{bad_val}.xml"
                addr_bad = json.dumps({"LinkedResourceType": 2, "UriString": "doc.pdf", "CacheFilePath": bad_val})
                snap_bad.write_text(
                    f'<CitaviExchangeData><References><Reference id="{REF1}"><Title>T</Title></Reference></References>'
                    f'<Locations><Location id="{loc_id}"><ReferenceID>{REF1}</ReferenceID><Address>{addr_bad}</Address></Location></Locations>'
                    f'</CitaviExchangeData>',
                    encoding="utf-8",
                )
                with self.assertRaises(BridgeError) as c2:
                    verify_and_write_archive_evidence(fixture.config, str(arc), snapshot_or_plan_path=str(snap_bad))
                self.assertEqual(c2.exception.code, "archive-invalid-location-address")

    def test_v065_prune_old_bridge_archives_safety(self):
        import os
        from fixtures import Fixture
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")

            def _make_stub_zip(path: Path, proj_name: str, mtime: float):
                with zipfile.ZipFile(path, "w") as zf:
                    zf.writestr("ArchiveInfo.json", json.dumps({"OriginalProjectName": proj_name}))
                os.utime(path, (mtime, mtime))

            base_t = 1700000000.0
            keep = fixture.inputs / "ProjA-20261214-080000-aaaaaaaa.ctv6archive"
            older_same = fixture.inputs / "ProjA-20261213-080000-bbbbbbbb.ctv6archive"
            newer_same = fixture.inputs / "ProjA-20261215-080000-cccccccc.ctv6archive"
            older_foreign_prefix = fixture.inputs / "ProjB-20261212-080000-dddddddd.ctv6archive"
            older_foreign_info = fixture.inputs / "ProjA-20261212-070000-eeeeeeee.ctv6archive"
            older_dup_json = fixture.inputs / "ProjA-20261212-060000-ffffffff.ctv6archive"
            older_dup_zip = fixture.inputs / "ProjA-20261212-050000-12345678.ctv6archive"
            manual = fixture.inputs / "ManualBackup.ctv6archive"

            _make_stub_zip(keep, fixture.config.project_name, base_t)
            _make_stub_zip(older_same, fixture.config.project_name, base_t - 3600)
            _make_stub_zip(newer_same, fixture.config.project_name, base_t + 3600)
            _make_stub_zip(older_foreign_prefix, fixture.config.project_name, base_t - 7200)
            _make_stub_zip(older_foreign_info, "OtherProject", base_t - 7200)
            with zipfile.ZipFile(older_dup_json, "w") as zf:
                zf.writestr("ArchiveInfo.json", f'{{"OriginalProjectName":"Other","OriginalProjectName":"{fixture.config.project_name}"}}')
            os.utime(older_dup_json, (base_t - 7200, base_t - 7200))
            with zipfile.ZipFile(older_dup_zip, "w") as zf:
                zf.writestr("ArchiveInfo.json", json.dumps({"OriginalProjectName": "Other"}))
                zf.writestr("ArchiveInfo.json", json.dumps({"OriginalProjectName": fixture.config.project_name}))
            os.utime(older_dup_zip, (base_t - 7200, base_t - 7200))
            _make_stub_zip(manual, fixture.config.project_name, base_t - 7200)

            removed = transport._prune_old_bridge_archives(str(keep))
            self.assertEqual(len(removed), 1)
            self.assertFalse(older_same.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(newer_same.exists())
            self.assertTrue(older_foreign_prefix.exists())
            self.assertTrue(older_foreign_info.exists())
            self.assertTrue(older_dup_json.exists())
            self.assertTrue(older_dup_zip.exists())
            self.assertTrue(manual.exists())

    def test_v068_size_aware_apply_timeout(self):
        import xml.etree.ElementTree as ET
        from unittest.mock import patch
        from fixtures import Fixture
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")

            cmd_meta = ET.fromstring('<command operation="apply-batch" />')
            self.assertEqual(transport._estimate_apply_timeout(cmd_meta, False), 120.0)

            small_pdf = fixture.inputs / "small.pdf"
            small_pdf.write_bytes(b"%PDF-1.4\n" + b"0" * (500 * 1024))
            cmd_small = ET.fromstring(f'<command operation="import-record"><record><file source="{small_pdf}" /></record></command>')
            self.assertEqual(transport._estimate_apply_timeout(cmd_small, True), 180.0)

            big_pdf = fixture.inputs / "big.pdf"
            big_pdf.write_bytes(b"%PDF-1.4\n" + b"0" * (8 * 1024 * 1024))
            cmd_big = ET.fromstring(f'<command operation="import-record"><record><file source="{big_pdf}" /></record></command>')
            t_big = transport._estimate_apply_timeout(cmd_big, True)
            self.assertGreaterEqual(t_big, 250.0)
            self.assertLessEqual(t_big, 600.0)

            # UNC, mixed-separator, and out-of-root paths must NEVER trigger any filesystem probe!
            for bad_path in (
                r"\\server\share\x.pdf",
                "//server/share/x.pdf",
                r"\/server/share/x.pdf",
                r"/\server/share/x.pdf",
                r"Z:\outside\file.pdf",
            ):
                cmd_bad = ET.fromstring(f'<command operation="import-record"><record><file source="{bad_path}" /></record></command>')
                with patch("citavi_bridge_mcp.write_transport.exact_confined", side_effect=AssertionError("fs-probe-must-not-run")):
                    self.assertEqual(transport._estimate_apply_timeout(cmd_bad, True), 180.0)

    def test_v069_rename_person_extended_fields_and_org_validation(self):
        import xml.etree.ElementTree as ET
        from citavi_bridge_mcp.safety import BridgeError
        from citavi_bridge_mcp.write_proposals import (
            build_composite_plan_proposal,
            build_rename_person_proposal,
        )

        pid = "9b0732c9-98f1-458b-bb5b-094e4baac6bd"
        xml = build_rename_person_proposal(
            pid,
            first_name="Molly",
            last_name="Johnson",
            middle_name="Treadway",
            prefix="von",
            suffix="Jr.",
            abbreviation="MJ",
            is_organization=False,
        )
        root = ET.fromstring(xml)
        pe = root.find("people")
        self.assertIsNotNone(pe)
        self.assertEqual(pe.get("FirstName"), "Molly")
        self.assertEqual(pe.get("LastName"), "Johnson")
        self.assertEqual(pe.get("MiddleName"), "Treadway")
        self.assertEqual(pe.get("Prefix"), "von")
        self.assertEqual(pe.get("Suffix"), "Jr.")
        self.assertEqual(pe.get("Abbreviation"), "MJ")
        self.assertEqual(pe.get("IsOrganization"), "false")

        org_xml = build_rename_person_proposal(
            pid,
            first_name="",
            last_name="Bundesgericht",
            is_organization=True,
        )
        self.assertEqual(ET.fromstring(org_xml).find("people").get("IsOrganization"), "true")

        with self.assertRaises(BridgeError) as cm:
            build_rename_person_proposal(pid, first_name="Urs", last_name="Schaufelberger", is_organization=True)
        self.assertEqual(cm.exception.code, "organization-cannot-have-first-name")

        with self.assertRaises(BridgeError) as cm:
            build_rename_person_proposal(pid, first_name="", last_name="Schaufelberger", is_organization=False)
        self.assertEqual(cm.exception.code, "person-requires-first-name")

        # Also supported inside composite-plan!
        comp = build_composite_plan_proposal([
            {
                "operation": "rename-person",
                "person_id": pid,
                "first_name": "Molly",
                "last_name": "Johnson",
                "middle_name": "Treadway",
                "is_organization": False,
            }
        ])
        comp_pe = ET.fromstring(comp).find("step/people")
        self.assertEqual(comp_pe.get("MiddleName"), "Treadway")
        self.assertEqual(comp_pe.get("IsOrganization"), "false")

    def test_v069_remove_attachment_proposal_validation(self):
        import xml.etree.ElementTree as ET
        from citavi_bridge_mcp.safety import BridgeError
        from citavi_bridge_mcp.write_proposals import build_remove_attachment_proposal

        ref_id = "582d382b-e21d-4992-8d3a-18a268f95b67"
        loc_id = "11111111-2222-3333-4444-555555555555"
        sha = "a" * 64
        xml = build_remove_attachment_proposal(
            ref_id, loc_id, "wrong.pdf", expected_sha256=sha, confirm_delete=True
        )
        el = ET.fromstring(xml).find("attachment")
        self.assertIsNotNone(el)
        self.assertEqual(el.get("referenceId"), ref_id)
        self.assertEqual(el.get("locationId"), loc_id)
        self.assertEqual(el.get("expectedUri"), "wrong.pdf")
        self.assertEqual(el.get("expectedSha256"), sha)
        self.assertEqual(el.get("confirmDelete"), "true")

        with self.assertRaises(BridgeError) as cm:
            build_remove_attachment_proposal(ref_id, loc_id, "wrong.pdf")
        self.assertEqual(cm.exception.code, "delete-confirmation-required")

        for bad_confirm in (False, None, 1, "true"):
            with self.assertRaises(BridgeError) as cm:
                build_remove_attachment_proposal(ref_id, loc_id, "wrong.pdf", confirm_delete=bad_confirm)
            self.assertEqual(cm.exception.code, "delete-confirmation-required")

        # Uppercase SHA normalized to lowercase; empty string rejected.
        up_xml = build_remove_attachment_proposal(ref_id, loc_id, "wrong.pdf", expected_sha256="A" * 64, confirm_delete=True)
        self.assertEqual(ET.fromstring(up_xml).find("attachment").get("expectedSha256"), "a" * 64)

        with self.assertRaises(BridgeError) as cm:
            build_remove_attachment_proposal(ref_id, loc_id, "wrong.pdf", expected_sha256="", confirm_delete=True)
        self.assertEqual(cm.exception.code, "invalid-expected-sha256")

        with self.assertRaises(BridgeError) as cm:
            build_remove_attachment_proposal(ref_id, loc_id, "wrong.pdf", expected_sha256="not-a-sha", confirm_delete=True)
        self.assertEqual(cm.exception.code, "invalid-expected-sha256")

        with self.assertRaises(BridgeError) as cm:
            build_remove_attachment_proposal(ref_id, loc_id, "   ", confirm_delete=True)
        self.assertEqual(cm.exception.code, "invalid-expected-uri")

    def test_v069_checkbox_auto_reset_and_live_entity_query(self):
        import xml.etree.ElementTree as ET
        from fixtures import Fixture
        from citavi_bridge_mcp.client import FileClient
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            fixture.manifest.set("planProtocol", "1")
            fixture.manifest.set("cloudMode", "CloudOriginalWrites")
            fixture.write_manifest()
            seen_requests: list[ET.Element] = []

            def responder(cmd: ET.Element):
                seen_requests.append(cmd)
                op = cmd.get("operation", "")
                res = fixture.response(cmd)
                if op == "list-project-entities":
                    res.set("kind", "persons")
                    res.set("totalCount", "1")
                    res.set("count", "1")
                    ET.SubElement(
                        res,
                        "entity",
                        id="69d6ff88-8828-4c31-bf1c-2240cbf6c6f5",
                        firstName="Urs",
                        lastName="Schaufelberger",
                        middleName="",
                        prefix="",
                        suffix="",
                        sex="Unknown",
                        isOrganization="false",
                    )
                else:
                    res.set("saved", "true")
                    res.set("checkboxAutoReset", "false")
                fixture.send(cmd, res)

            fixture.start(responder)
            try:
                client = FileClient(fixture.config)
                ent_el, _ = client.list_project_entities("persons", query="Schaufelberger")
                self.assertEqual(ent_el.get("totalCount"), "1")
                self.assertEqual(seen_requests[0].get("query"), "Schaufelberger")

                transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")
                save_payload = transport.save_project("a" * 64)
                self.assertTrue(save_payload["data"]["saved"])
                self.assertFalse(save_payload["control"]["checkbox_auto_reset"])
            finally:
                fixture.close()

    def test_v069_run_pdf_import_batch_prevalidation_and_chaining(self):
        import asyncio
        from mcp import Client
        from citavi_bridge_mcp.server import create_server
        from fixtures import Fixture

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            calls: list[tuple[str, dict]] = []

            save_returns_false = {"flag": False}

            class FakeWriter:
                def prepare_write_plan(self, proposal_xml: str, name: str = "plan"):
                    calls.append(("prepare", {"name": name}))
                    idx = len([c for c in calls if c[0] == "prepare"])
                    return {"control": {"outcome": "success"}, "data": {"plan_path": f"p{idx}.xml", "plan_sha256": f"{idx:064x}"}}

                def apply_write_plan(self, plan_path: str, expected_plan_sha256: str, archive_evidence_path=None, *, _following_imports=()):
                    calls.append(("apply", {"plan_path": plan_path, "ev": archive_evidence_path}))
                    return {"control": {"outcome": "success"}, "data": {"created_reference_ids": ["11111111-1111-1111-1111-111111111111"]}}

                def save_project(self, plan_sha256: str, archive_evidence_path=None):
                    calls.append(("save", {"sha": plan_sha256}))
                    if save_returns_false["flag"]:
                        return {"control": {"outcome": "success"}, "data": {"saved": False, "checkbox_auto_reset": False}}
                    return {"control": {"outcome": "success"}, "data": {"saved": True, "checkbox_auto_reset": False}}

            srv = create_server(
                fixture.config,
                toolsets=("core", "write"),
                write_mode="CloudOriginalWrites",
                write_provider=lambda: (FakeWriter(), {"session": fixture.config.session}),
            )

            async def _run():
                async with Client(srv) as client:
                    # 1) Missing Title at index 1 must fail BEFORE any bridge call!
                    bad_res = await client.call_tool(
                        "run_pdf_import_batch",
                        {
                            "items": [
                                {"reference_type": "Book", "fields": {"Title": "Valid Book"}},
                                {"reference_type": "Book", "fields": {"Year": "2026"}},
                            ]
                        },
                    )
                    bad_sc = bad_res.structured_content
                    self.assertEqual(bad_sc["control"]["outcome"], "rejected-before-mutation")
                    self.assertEqual(bad_sc["control"]["code"], "import-missing-title")
                    self.assertEqual(bad_sc["data"]["failed_index"], 1)
                    self.assertEqual(calls, [])

                    # 2) Valid 2-item batch chains prepare -> apply -> save twice and populates reference_ids!
                    ok_res = await client.call_tool(
                        "run_pdf_import_batch",
                        {
                            "items": [
                                {"reference_type": "Book", "fields": {"Title": "Book 1"}},
                                {"reference_type": "Book", "fields": {"Title": "Book 2"}},
                            ]
                        },
                    )
                    ok_sc = ok_res.structured_content
                    self.assertEqual(ok_sc["control"]["outcome"], "success")
                    self.assertEqual(ok_sc["data"]["succeeded_count"], 2)
                    self.assertEqual(ok_sc["data"]["succeeded_items"][0]["reference_ids"], ["11111111-1111-1111-1111-111111111111"])
                    self.assertEqual([c[0] for c in calls], ["prepare", "apply", "save", "prepare", "apply", "save"])

                    # 3) Save returning saved=False MUST fail closed and NOT execute item 1!
                    calls.clear()
                    save_returns_false["flag"] = True
                    fail_res = await client.call_tool(
                        "run_pdf_import_batch",
                        {
                            "items": [
                                {"reference_type": "Book", "fields": {"Title": "Book 1"}},
                                {"reference_type": "Book", "fields": {"Title": "Book 2"}},
                            ]
                        },
                    )
                    fail_sc = fail_res.structured_content
                    self.assertEqual(fail_sc["control"]["outcome"], "failed-or-unknown")
                    self.assertTrue(fail_sc["control"]["project_mutated"])
                    self.assertFalse(fail_sc["control"]["safe_to_retry_after_fix"])
                    self.assertEqual(fail_sc["data"]["succeeded_count"], 0)
                    self.assertEqual(fail_sc["data"]["remaining_indices"], [1])
                    self.assertFalse(fail_sc["data"]["index_refreshed"])
                    self.assertEqual([c[0] for c in calls], ["prepare", "apply", "save"])

            asyncio.run(_run())

    def test_v0610_short_title_existing_id_schemas_and_margin_numbers(self):
        import asyncio
        import xml.etree.ElementTree as ET
        from mcp import Client
        from fixtures import Fixture
        from citavi_bridge_mcp.safety import BridgeError
        from citavi_bridge_mcp.server import create_server
        from citavi_bridge_mcp.tools import Tools
        from citavi_bridge_mcp.write_proposals import (
            EDITABLE_FIELDS,
            build_apply_batch_proposal,
            build_import_record_proposal,
        )
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        # 1) ShortTitle is editable
        self.assertIn("ShortTitle", EDITABLE_FIELDS)
        ref_id = "11111111-1111-1111-1111-111111111111"
        st_xml = build_apply_batch_proposal(ref_id, "ShortTitle", "Muster 2026")
        self.assertEqual(ET.fromstring(st_xml).find("change").get("field"), "ShortTitle")

        # 2) existing_id allows empty/omitted fields; new import rejects empty fields with missing_field='Title'
        pdf_sha = "a" * 64
        ex_xml = build_import_record_proposal(
            "Book",
            fields={},
            existing_id=ref_id,
            pdf_path=r"C:\Imports\doc.pdf",
            pdf_sha256=pdf_sha,
            metadata_only=False,
        )
        self.assertEqual(ET.fromstring(ex_xml).find("record").get("existingId"), ref_id)
        with self.assertRaises(BridgeError) as cm:
            build_import_record_proposal("Book", fields={})
        self.assertEqual(cm.exception.details.get("missing_field"), "Title")

        with self.assertRaises(BridgeError) as cm:
            build_import_record_proposal("Book", fields={}, existing_id=ref_id)
        self.assertEqual(cm.exception.details.get("missing_field"), "pdf_path")

        # 3) Margin number attachment helper (two-column + text_base64 safety + rotation skip)
        import base64
        lines = [
            {"x1": 70.0, "y1": 700.0, "x2": 250.0, "y2": 712.0, "text": "Linke Spalte erster Absatz zur Norm."},
            {"x1": 280.0, "y1": 700.0, "x2": 460.0, "y2": 712.0, "text": "Rechte Spalte Text auf gleicher Hoehe."},
            {"x1": 30.0, "y1": 701.0, "x2": 50.0, "y2": 711.0, "text": "946"},
            {"x1": 490.0, "y1": 701.0, "x2": 510.0, "y2": 711.0, "text_base64": base64.b64encode("947".encode("utf-16-le")).decode("ascii")},
        ]
        merged, rendered = Tools._attach_margin_numbers(lines)
        by_x1 = {ln["x1"]: ln for ln in merged}
        self.assertEqual(by_x1[70.0].get("margin_number"), "946")
        self.assertEqual(by_x1[280.0].get("margin_number"), "947")
        self.assertIn("[Rn. 946] Linke Spalte", rendered)
        self.assertIn("[Rn. 947] Rechte Spalte", rendered)
        # Rotated page skips geometric matching cleanly
        rot_merged, _ = Tools._attach_margin_numbers(lines, page_rotation=90)
        self.assertFalse(any("margin_number" in ln for ln in rot_merged))

        # 4) Output plan pruning keeps newest 8 bound <writePlan> files and NEVER deletes <writePlanner/> or foreign project plans
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")
            out_dir = fixture.config.output_root
            out_dir.mkdir(parents=True, exist_ok=True)
            keep_non_plan = out_dir / "archive-evidence-keep.xml"
            keep_non_plan.write_text("<archiveEvidence/>", encoding="utf-8")
            keep_false_pos = out_dir / "write-planner-keep.xml"
            keep_false_pos.write_text("<writePlanner/>", encoding="utf-8")
            keep_foreign = out_dir / "foreign-plan.xml"
            keep_foreign.write_text('<writePlan projectKey="other-key" projectPath="cloud:other"/>', encoding="utf-8")
            import os, time
            now_ts = time.time()
            for i in range(11):
                p = out_dir / f"plan-{i:02d}.xml"
                p.write_text(
                    f'<writePlan id="{i}" projectKey="{fixture.config.project_key}" projectPath="{fixture.config.project_path}"/>',
                    encoding="utf-8",
                )
                os.utime(p, (now_ts + i, now_ts + i))
            # Each start looks like a plan, but the file is broken. It stays and takes no complete plan's place, however new it is.
            start = f'<writePlan projectKey="{fixture.config.project_key}" projectPath="{fixture.config.project_path}">'
            broken = {out_dir / "broken-cut.xml": start + "<before>", out_dir / "broken-dtd.xml": "<!DOCTYPE writePlan>" + start + "</writePlan>",
                      out_dir / "broken-inside.xml": start + "<before></writePlan>"}
            for path, text in broken.items():
                path.write_text(text, encoding="utf-8")
                late = path.name != "broken-inside.xml"  # Found only by reading it completely, so it is tested as an old file.
                os.utime(path, (now_ts + 99, now_ts + 99) if late else (now_ts - 1, now_ts - 1))
            pruned = transport._prune_old_session_plans(keep_latest=8)
            self.assertEqual(pruned, 3)
            for path in broken:
                self.assertTrue(path.exists(), path.name)
                path.unlink()
            self.assertTrue(keep_non_plan.exists())
            self.assertTrue(keep_false_pos.exists())
            self.assertTrue(keep_foreign.exists())
            remaining_plans = sorted(p.name for p in out_dir.glob("plan-*.xml"))
            self.assertEqual(len(remaining_plans), 8)
            self.assertEqual(remaining_plans[0], "plan-03.xml")

            # 5) describe_write_schemas covers ALL ALLOWED_PLAN_OPERATIONS, aliases, and valid composite-plan schemas
            srv = create_server(fixture.config, toolsets=("core", "write"), write_mode="CloudOriginalWrites")

            async def _check_schemas():
                async with Client(srv) as client:
                    r_alias = await client.call_tool("describe_write_schemas", {"operation": "field-edits"})
                    self.assertEqual(r_alias.structured_content["data"]["operation"], "apply-batch")
                    r_ser = await client.call_tool("describe_write_schemas", {"operation": "set-reference-series"})
                    self.assertFalse(r_ser.is_error)
                    self.assertEqual(r_ser.structured_content["data"]["operation"], "set-reference-series")
                    r_comp = await client.call_tool("describe_write_schemas", {"operation": "composite-plan"})
                    steps = r_comp.structured_content["data"]["composite_plan_steps"]
                    self.assertIn("source_person_id", steps["merge-persons"])
                    r_bad = await client.call_tool("describe_write_schemas", {"operation": "nope"})
                    self.assertTrue(r_bad.is_error)
                    self.assertIn("set-reference-series", r_bad.structured_content["data"].get("valid_operations", []))

            asyncio.run(_check_schemas())

    def test_v0610_parent_attachments_and_series_created(self):
        import xml.etree.ElementTree as ET
        from fixtures import Fixture
        from citavi_bridge_mcp.client import FileClient
        from citavi_bridge_mcp.tools import Tools

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            ref_id = "11111111-1111-1111-1111-111111111111"
            par_id = "22222222-2222-2222-2222-222222222222"

            def responder(cmd: ET.Element):
                res = fixture.response(cmd)
                res.set("referenceId", ref_id)
                res.set("count", "0")
                res.set("parentReferenceId", par_id)
                res.set("parentTitle", "LR-StPO")
                res.set("parentCount", "1")
                ET.SubElement(
                    res,
                    "parentAttachment",
                    locationId="33333333-3333-3333-3333-333333333333",
                    locationType="ElectronicAddress",
                    linkedResourceType="2",
                    storage="cloud",
                    originalName="LR-StPO.pdf",
                    cached="true",
                )
                fixture.send(cmd, res)

            fixture.start(responder)
            try:
                tools = Tools(FileClient(fixture.config))
                res = tools.list_attachments(ref_id)
                self.assertEqual(res["data"]["parent_reference_id"], par_id)
                self.assertEqual(res["data"]["parent_title"], "LR-StPO")
                self.assertEqual(len(res["data"]["parent_attachments"]), 1)
                self.assertEqual(res["data"]["parent_attachments"][0]["original_name"], "LR-StPO.pdf")
            finally:
                fixture.close()


class TestV0611(unittest.TestCase):
    def test_short_title_limit_across_all_builders(self):
        from citavi_bridge_mcp.write_proposals import build_apply_batch_proposal, build_field_edits_proposal

        def edit(value):
            return {"reference_id": REF1, "field": "ShortTitle", "value": value}

        for build in (
            lambda v: build_apply_batch_proposal(REF1, "ShortTitle", v),
            lambda v: build_field_edits_proposal([edit(v)]),
            lambda v: build_composite_plan_proposal([{"operation": "apply-batch", "edits": [edit(v)]}]),
        ):
            self.assertEqual(ET.fromstring(build("x" * 100)).find(".//value").text, "x" * 100)
            emoji = "\U0001f600"
            self.assertEqual(ET.fromstring(build(emoji * 50)).find(".//value").text, emoji * 50)
            with self.assertRaises(BridgeError) as invalid:
                build("\ud800")
            self.assertEqual(invalid.exception.code, "invalid-field-value")
            for value, size in (("x" * 101, 101), ("x" * 10001, 10001), (emoji * 51, 102), (emoji * 50 + "x", 101)):
                with self.assertRaises(BridgeError) as err:
                    build(value)
                self.assertEqual(err.exception.code, "short-title-too-long")
                self.assertEqual(err.exception.details["max_length"], 100)
                self.assertEqual(err.exception.details["actual_length"], size)
                self.assertIn("ShortTitle", err.exception.details["detail"])
        self.assertIn("x" * 101, build_apply_batch_proposal(REF1, "Title", "x" * 101))

    def test_orphan_deletion_is_explicit_for_single_and_composite(self):
        for delete in (True, False):
            step = {"operation": "merge-persons", "source_person_id": PERSON1,
                    "target_person_id": PERSON2, "delete_empty_source": delete}
            for proposal in (build_merge_persons_proposal(PERSON1, PERSON2, delete_empty_source=delete),
                             build_composite_plan_proposal([step])):
                people = ET.fromstring(proposal).find(".//people")
                self.assertEqual(people.get("deleteEmptySource", "false"), str(delete).lower())
                self.assertEqual(people.get("sourceId"), PERSON1)
                self.assertEqual(people.get("targetId"), PERSON2)
                self.assertFalse(list(people))
        self.assertNotIn("deleteEmptySource", build_merge_persons_proposal(PERSON1, PERSON2))
        for op in ("undo-persons", "undo-composite"):
            self.assertEqual(ET.fromstring(build_undo_proposal(op, "a" * 32)).get("operation"), op)

    def transport(self, respond):
        from fixtures import Fixture
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(fixture.close)
        fixture.manifest.set("planProtocol", "1")
        fixture.manifest.set("cloudMode", "CloudOriginalWrites")
        fixture.write_manifest()

        def callback(command):
            reply = fixture.response(command)
            respond(command, reply)
            fixture.send(command, reply)

        fixture.start(callback)
        self.fixture = fixture
        return PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")

    def test_cloud_attachment_roundtrip_including_parent(self):
        from citavi_bridge_mcp.client import FileClient
        from citavi_bridge_mcp.tools import Tools
        from citavi_bridge_mcp.write_proposals import build_remove_attachment_proposal, WRITE_PROPOSAL_SCHEMAS

        def respond(cmd, reply):
            reply.attrib.update(referenceId=REF1, parentReferenceId=REF2, count="1", parentCount="1")
            for tag, lid in (("attachment", PERSON1), ("parentAttachment", PERSON2)):
                ET.SubElement(reply, tag, locationId=lid, storage="cloud", uri=lid, originalName="Case & Name.pdf")

        self.transport(respond)
        listing = Tools(FileClient(self.fixture.config)).list_attachments(REF1)["data"]
        for key, rid, lid in (("attachments", REF1, PERSON1), ("parent_attachments", REF2, PERSON2)):
            entry = listing[key][0]
            self.assertEqual(entry["uri"], lid)
            self.assertEqual(entry["original_name"], "Case & Name.pdf")
            for value in (entry["uri"], entry["original_name"]):
                proposal = build_remove_attachment_proposal(rid, lid, value, confirm_delete=True)
                self.assertEqual(ET.fromstring(proposal).find("attachment").get("expectedUri"), value)
        self.assertIn("uri oder original_name", str(WRITE_PROPOSAL_SCHEMAS["typed_prepare_tools"]))

    def test_compare_reports_other_sections_and_audit_only_despite_ledger_write(self):
        from citavi_bridge_mcp.write_transport import invoke_write

        def respond(cmd, reply):
            reply.attrib.update(ok="false", failurePhase="during-or-after-mutation", mutationAttempted="true")
            drift = ET.SubElement(reply, "drift", addedCount="0", removedCount="0", modifiedCount="2")
            ET.SubElement(drift, "modifiedRef", id=REF1, fields="ModifiedBy,ModifiedOn", metadataOnly="true")
            ET.SubElement(drift, "modifiedRef", id=REF2, fields="ModifiedOn,Year")
            ET.SubElement(drift, "changedSection", name="Persons", addedIds=PERSON1, removedIds=PERSON2)
            ET.SubElement(drift, "changedSection", name="Locations", modifiedIds=REF2, modifiedCount="27")
            ET.SubElement(drift, "changedSection", name="ReferenceAuthors")
            ET.SubElement(reply, "error").text = "PLANABWEICHUNG: Nur Lesen."

        result = invoke_write(self.transport(respond), "compare_write_state")
        self.assertEqual(result["control"]["code"], "plan-drift-detected")
        self.assertEqual(result["control"]["outcome"], "rejected-before-mutation")
        drift = result["data"]["drift"]
        self.assertEqual(drift["modified_refs"][0]["fields"], ["ModifiedBy", "ModifiedOn"])
        self.assertFalse(drift["metadata_only"])
        self.assertTrue(drift["modified_refs"][0]["metadata_only"])
        self.assertFalse(drift["modified_refs"][1]["metadata_only"])
        people, locations, edges = drift["changed_sections"]
        self.assertEqual(people["added_ids"], [PERSON1])
        self.assertEqual(people["removed_ids"], [PERSON2])
        self.assertEqual(locations["modified_ids"], [REF2])
        self.assertEqual(locations["modified_count"], 27)
        self.assertTrue(locations["truncated"])
        self.assertEqual(edges["name"], "ReferenceAuthors")

    def test_drift_rejects_unknown_attributes_or_misleading_metadata(self):
        from citavi_bridge_mcp.write_transport import _parse_drift

        only = ET.fromstring('<drift addedCount="0" removedCount="0" modifiedCount="1">'
                             '<modifiedRef id="x" fields="ModifiedOn" metadataOnly="true"/></drift>')
        self.assertTrue(_parse_drift(only, {})["metadata_only"])
        only.set("modifiedCount", "51")
        self.assertFalse(_parse_drift(only, {})["metadata_only"])
        for child in (
            '<modifiedRef id="x" fields="Year" metadataOnly="true"/>',
            '<changedSection name="Persons" modifiedCount="0" modifiedIds="a"/>',
            '<changedSection name="Persons" addedIds="a,b" extra="x"/>',
            '<changedSection name="Persons"><unknown/></changedSection>',
            '<changedSection name="Persons" removedIds="' + ",".join(map(str, range(26))) + '"/>',
        ):
            with self.assertRaises(BridgeError) as caught:
                _parse_drift(ET.fromstring('<drift addedCount="0" removedCount="0" modifiedCount="1">'
                                           + child + '</drift>'), {})
            self.assertEqual(caught.exception.code, "invalid-bridge-error-format")

    def test_automatic_short_title_conflict_is_prepare_rejection(self):
        from citavi_bridge_mcp.write_transport import invoke_write

        def respond(cmd, reply):
            self.assertEqual(cmd.get("operation"), "prepare-write-plan")
            self.assertEqual(cmd.find("proposal/step/change").get("field"), "ShortTitle")
            reply.attrib.update(ok="false", mutationAttempted="false", failurePhase="before-mutation")
            ET.SubElement(reply, "error").text = "Automatischer ShortTitle in einem separaten Plan bearbeiten."

        proposal = build_composite_plan_proposal([
            {"operation": "replace-reference-persons", "reference_id": REF1, "role": "Editors", "person_ids": [PERSON1]},
            {"operation": "apply-batch", "edits": [{"reference_id": REF1, "field": "ShortTitle", "value": "New"}]},
        ])
        result = invoke_write(self.transport(respond), "prepare_write_plan", proposal_xml=proposal)
        self.assertEqual(result["control"]["outcome"], "rejected-before-mutation")
        self.assertIn("separaten Plan", result["data"]["bridge_error"])

    def test_failed_composite_undo_never_claims_clean_rollback(self):
        from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml, invoke_write

        def respond(cmd, reply):
            reply.attrib.update(ok="false", mutationAttempted="true", failurePhase="during-or-after-mutation",
                                state="plan-rolled-back-clean", rolledBackCleanly="true", comparisonRequired="false",
                                archiveAnchorValid="true", permanentSaveBlocked="false", innerError="ALTWERTKONFLIKT")
            ET.SubElement(reply, "error").text = "Undo fehlgeschlagen."

        transport = self.transport(respond)
        config = self.fixture.config
        plan = ET.Element("writePlan", projectKey=config.project_key, projectPath=config.project_path,
                          sdkSaveDuringApply="false")
        ET.SubElement(plan, "command", operation="undo-composite", requestId="a" * 32, undoRequestId="b" * 32)
        raw = ET.tostring(plan)
        path = self.fixture.inputs / "undo.xml"
        path.write_bytes(raw)
        response = invoke_write(transport, "apply_write_plan", plan_path=str(path),
                                expected_plan_sha256=hash_dotnet_outer_xml(raw))
        self.assertEqual(response["control"]["outcome"], "failed-or-unknown")
        self.assertEqual(response["data"]["bridge_error"], "ALTWERTKONFLIKT")
        self.assertNotIn("rolled_back_cleanly", response["data"])

    def test_type_change_rollback_and_composite_steps(self):
        from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml, invoke_write

        def respond(cmd, reply):
            reply.attrib.update(ok="false", mutationAttempted="true", failurePhase="during-or-after-mutation",
                                innerError="fault-step-three", **details)
            ET.SubElement(reply, "error").text = "Failure"

        transport = self.transport(respond)
        config = self.fixture.config
        for operation in ("change-reference-type", "composite-plan"):
            details = dict(rolledBackCleanly="true", state="plan-rolled-back-clean", comparisonRequired="false",
                           permanentSaveBlocked="false", archiveAnchorValid="true")
            plan = ET.Element("writePlan", projectKey=config.project_key, projectPath=config.project_path,
                              sdkSaveDuringApply="false")
            command = ET.SubElement(plan, "command", operation=operation, requestId="a" * 32)
            if operation == "composite-plan":
                for op in ("rename-person", "apply-batch"):
                    ET.SubElement(command, "step", operation=op)
                details.update(compositeRollback="rollback-failed", compositeSteps="rename-person:rolled-back,apply-batch:open",
                               state="plan-failed-or-unknown", rolledBackCleanly="false", comparisonRequired="true")
            raw = ET.tostring(plan)
            path = self.fixture.inputs / "plan.xml"
            path.write_bytes(raw)
            response = invoke_write(transport, "apply_write_plan", plan_path=str(path),
                                    expected_plan_sha256=hash_dotnet_outer_xml(raw))
            control, data = response["control"], response["data"]
            self.assertEqual(data["bridge_error"], "fault-step-three")
            if operation == "change-reference-type":
                self.assertEqual(control["outcome"], "rolled-back-verified")
                self.assertTrue(data["rolled_back_cleanly"])
            else:
                self.assertEqual(control["outcome"], "failed-or-unknown")
                self.assertEqual(data["save_status"], "unknown")
                self.assertEqual([s["status"] for s in data["composite_steps"]], ["rolled-back", "open"])

    def test_clean_rollback_needs_both_verification_and_checkpoint(self):
        from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml, invoke_write

        def respond(cmd, reply):
            reply.attrib.update(ok="false", mutationAttempted="true", failurePhase="during-or-after-mutation",
                                innerError="ALTWERTKONFLIKT: Title / Year", **evidence)
            ET.SubElement(reply, "error").text = "Planauftrag fehlgeschlagen."

        transport = self.transport(respond)
        config = self.fixture.config
        clean = dict(compositeRollback="verified", rolledBackCleanly="true",
                     state="plan-rolled-back-clean", comparisonRequired="false", permanentSaveBlocked="false",
                     archiveAnchorValid="true")
        for changes, sdk_save in (
            ({}, "false"), ({"compositeRollback": "rollback-failed"}, "false"),
            ({"compositeRollback": ""}, "false"), ({"rolledBackCleanly": "false"}, "false"),
            ({"state": "plan-failed-or-unknown"}, "false"), ({"permanentSaveBlocked": "true"}, "false"),
            ({"comparisonRequired": "true"}, "false"), ({"sdkUploadSaveCount": "1"}, "false"),
            ({"archiveAnchorValid": "false"}, "false"), ({}, "true"),
            ({"archiveAnchorValid": None}, "false"), ({"permanentSaveBlocked": None}, "false"),
            ({"comparisonRequired": None}, "false"), ({"compositeRollback": None}, "false"),
        ):
            with self.subTest(changes=changes, sdk_save=sdk_save):
                evidence = {k: v for k, v in {**clean, **changes}.items() if v is not None}
                plan = ET.Element("writePlan", projectKey=config.project_key, projectPath=config.project_path,
                                  sdkSaveDuringApply=sdk_save)
                command = ET.SubElement(plan, "command", operation="composite-plan", requestId="a" * 32)
                ET.SubElement(command, "step", operation="apply-batch")
                raw = ET.tostring(plan)
                path = self.fixture.inputs / "plan.xml"
                path.write_bytes(raw)
                response = invoke_write(transport, "apply_write_plan", plan_path=str(path),
                                        expected_plan_sha256=hash_dotnet_outer_xml(raw))
                control, data = response["control"], response["data"]
                self.assertEqual(data["bridge_error"], "ALTWERTKONFLIKT: Title / Year")
                self.assertEqual(data.get("composite_rollback"), evidence.get("compositeRollback"))
                if not changes and sdk_save == "false":
                    self.assertEqual(control["code"], "clean-rollback-preserved-baseline")
                    self.assertTrue(data["rolled_back_cleanly"])
                else:
                    self.assertEqual(control["outcome"], "failed-or-unknown")
                    self.assertNotIn("rolled_back_cleanly", data)
                    self.assertFalse(data.get("safe_to_retry_after_fix", False))


if __name__ == "__main__":
    unittest.main()
