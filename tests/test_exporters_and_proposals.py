"""Unit and MCP integration tests for B1 (typed prepare_* write helpers) & B2 (BibTeX/CSL-JSON export)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.exporters import format_bibtex, format_csl_json
from citavi_bridge_mcp.index import build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import FOLDED_TOOLS, create_server
from citavi_bridge_mcp.write_transport import PlanWriteTransport, hash_dotnet_outer_xml
from fixtures import Fixture
from test_index import CAT1, GRP1, KI1, KW1, R1, R2, SAMPLE_SNAPSHOT, TASK1

LOC_ID = "33333333-3333-3333-3333-333333333333"
STYLE_OLD = "55555555-5555-5555-5555-555555555555"
STYLE_NEW = "66666666-6666-6666-6666-666666666666"


class ExporterUnitTests(unittest.TestCase):
    def test_bibtex_escaping_and_key_deduplication(self):
        rows = [
            {
                "id": R1, "reference_type": "JournalArticle",
                "title": "100% Schutz & Sicherheit_1", "subtitle": "Teil {A}",
                "year": "2023", "authors": "Mueller, Anna; Weber, Bernd",
                "periodical": "Zeitschrift $1", "volume": "42", "page_range": "10-25",
                "doi": "10.1000/test_1", "citation_key": "",
            },
            {
                "id": R2, "reference_type": "Book",
                "title": "Zweiter Band", "subtitle": "",
                "year": "2023", "authors": "Mueller, Anna",
                "publishers": "C.H. Beck", "place": "Muenchen",
                "isbn": "978-3-406-70000-2", "citation_key": "",
            },
        ]
        bib = format_bibtex(rows)
        self.assertIn("@article{Mueller2023,", bib)
        self.assertIn("@book{Mueller2023a,", bib)
        self.assertIn(r"100\% Schutz \& Sicherheit\_1: Teil \{A\}", bib)
        self.assertIn("Mueller, Anna and Weber, Bernd", bib)

        csl = format_csl_json(rows)
        self.assertEqual(len(csl), 2)
        self.assertEqual(csl[0]["type"], "article-journal")
        self.assertEqual(csl[0]["issued"], {"date-parts": [[2023]]})
        self.assertEqual(csl[0]["author"], [{"family": "Mueller", "given": "Anna"}, {"family": "Weber", "given": "Bernd"}])
        self.assertEqual(csl[0]["DOI"], "10.1000/test_1")
        self.assertEqual(csl[1]["type"], "book")
        self.assertEqual(csl[1]["publisher"], "C.H. Beck")


class ExportersAndProposalsMcpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-b1b2-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve(), cloud=True)
        self.fixture.manifest.set("planProtocol", "1")
        self.fixture.manifest.set("cloudMode", "CloudTestWrites")
        self.fixture.write_manifest()
        self.addCleanup(self.fixture.close)
        self.captured_proposals: list[ET.Element] = []

    def _responder(self, cmd: ET.Element):
        op = cmd.get("operation")
        req_id = cmd.attrib["requestId"]
        res = self.fixture.response(cmd)
        if op == "prepare-write-plan":
            prop = cmd.find("proposal")
            assert prop is not None
            self.captured_proposals.append(prop)
            plan_op = prop.get("operation", "")
            plan_xml = (
                f'<?xml version="1.0" encoding="utf-8"?>'
                f'<writePlan schema="1" version="10.1-rc15" '
                f'projectKey="{self.fixture.config.project_key}" '
                f'projectPath="{self.fixture.config.project_path}" '
                f'originSession="{self.fixture.config.session}" '
                f'preparationRequestId="{req_id}" sdkSaveDuringApply="false">'
                f'<before><CitaviExchangeData ConnectionIdentifier="{self.fixture.config.project_path}"><References /></CitaviExchangeData></before>'
                f'<command operation="{plan_op}" requestId="{uuid.uuid4().hex}" />'
                f'</writePlan>'
            ).encode("utf-8")
            dest = self.fixture.session / f"{req_id}.write-plan.xml"
            dest.write_bytes(plan_xml)
            res.set("planFile", str(dest))
            res.set("planSha256", hash_dotnet_outer_xml(plan_xml))
            res.set("state", "plan-prepared-no-project-mutation")
        else:
            self.fixture.normal(cmd)
            return
        self.fixture.send(cmd, res)

    async def test_b2_bibtex_and_csl_json_work_offline_and_save_artifacts(self):
        idx_dir = Path(self.temp.name).resolve() / "Index"
        idx_path = idx_dir / "citavi-index.sqlite3"
        build_index_from_snapshot(idx_path, SAMPLE_SNAPSHOT, allowed_roots=(idx_dir,))

        def no_session():
            raise BridgeError("no-active-bridge-session", session=None)

        server = create_server(
            no_session,
            session_getter=lambda: None,
            toolsets="search",
            index_path=idx_path,
            index_allowed_roots=(idx_dir,),
            index_project_matcher=lambda cid: cid == "cloud:testproject123456789012345678901234",
        )
        async with Client(server) as client:
            bib = await client.call_tool("export_bibtex", {"reference_ids": [R1, R2], "save_name": "lit"})
            self.assertFalse(bib.is_error, bib.content)
            self.assertEqual(bib.structured_content["control"]["readScope"], "local-sqlite-index")
            self.assertIsNone(bib.structured_content["control"]["session"])
            self.assertEqual(bib.structured_content["data"]["count"], 2)
            self.assertIn("@article{Mueller2023,", bib.structured_content["data"]["bibtex"])
            bib_file = Path(bib.structured_content["data"]["artifact"]["path"])
            self.assertTrue(bib_file.is_file() and bib_file.suffix == ".bib")

            csl = await client.call_tool("export_csl_json", {"reference_ids": [R1], "save_name": "csl-out"})
            self.assertFalse(csl.is_error, csl.content)
            self.assertEqual(csl.structured_content["data"]["count"], 1)
            self.assertEqual(csl.structured_content["data"]["items"][0]["id"], R1)
            csl_file = Path(csl.structured_content["data"]["artifact"]["path"])
            self.assertTrue(csl_file.is_file() and csl_file.name.endswith(".csl.json"))

    async def test_b1_typed_prepare_helpers_blocked_when_readonly(self):
        server = create_server(self.fixture.config, toolsets="write", write_mode="readonly")
        async with Client(server) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertFalse(any(n.startswith("prepare_") for n in names))

    async def test_b1_all_eleven_typed_prepare_helpers_emit_exact_bridge_proposals(self):
        self.fixture.start(self._responder)
        writer = PlanWriteTransport(self.fixture.config, write_mode="CloudTestWrites", now_fn=lambda: datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))
        server = create_server(
            self.fixture.config,
            toolsets="write",
            write_mode="CloudTestWrites",
            write_provider=lambda: (writer, {"session": self.fixture.config.session}),
        )
        expected_typed_tools = {
            "prepare_field_edit",
            "prepare_create_knowledge_item",
            "prepare_update_knowledge_item",
            "prepare_add_pdf_highlight",
            "prepare_assign_keywords",
            "prepare_assign_groups",
            "prepare_add_task",
            "prepare_update_task",
            "prepare_add_reference_link",
            "prepare_set_citation_style",
            "prepare_undo",
        }
        async with Client(server) as client:
            listing = await client.list_tools()
            names = {t.name for t in listing.tools}
            # The list shows them as operations of prepare_change. Called by name they still work, as below.
            self.assertTrue(expected_typed_tools.issubset(FOLDED_TOOLS.values()))
            self.assertFalse(expected_typed_tools & names)
            self.assertIn("prepare_change", names)
            for tool in listing.tools:
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertIsNotNone(tool.output_schema)
            self.assertEqual(
                {tool.name for tool in listing.tools if tool.annotations.destructive_hint},
                {"prepare_remove_attachment", "apply_write_plan", "save_project", "rebaseline_write_state",
                 "run_pdf_import_batch", "make_change"},
            )

            # 1. prepare_field_edit (incl. XML-special chars safely escaped)
            r = await client.call_tool("prepare_field_edit", {
                "reference_id": R1, "field": "Title", "value": "A & B <test> \"quoted\"",
            })
            self.assertFalse(r.is_error, r.content)
            p = self.captured_proposals[-1]
            self.assertEqual(p.get("operation"), "apply-batch")
            self.assertEqual(p.find("change/value").text, "A & B <test> \"quoted\"")

            # 2. prepare_create_knowledge_item (quotation + thought)
            r = await client.call_tool("prepare_create_knowledge_item", {
                "kind": "quotation", "reference_id": R1,
                "core_statement": "Kernaussage", "text": "Zitattext",
                "quotation_type": "DirectQuotation", "page_range": "12-13",
                "category_ids": [CAT1], "keyword_ids": [KW1], "group_ids": [GRP1],
            })
            self.assertFalse(r.is_error, r.content)
            p = self.captured_proposals[-1]
            self.assertEqual(p.get("operation"), "create-knowledge-item")
            self.assertEqual(p.find("item").get("quotationType"), "DirectQuotation")
            self.assertEqual(p.find("item").get("categoryIds"), CAT1)

            r = await client.call_tool("prepare_create_knowledge_item", {
                "kind": "thought", "core_statement": "Eigener Gedanke",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].find("item").get("kind"), "thought")

            # 3. prepare_update_knowledge_item
            r = await client.call_tool("prepare_update_knowledge_item", {
                "knowledge_item_id": KI1, "expected_text": "Alt", "text": "Neu",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "update-knowledge-item")
            self.assertEqual(self.captured_proposals[-1].find("update/text").text, "Neu")

            # 4. prepare_add_pdf_highlight
            r = await client.call_tool("prepare_add_pdf_highlight", {
                "knowledge_item_id": KI1, "location_id": LOC_ID,
                "page": 3, "color": "Yellow", "quads": "3:10,20,100,32",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "add-pdf-highlight")
            self.assertEqual(self.captured_proposals[-1].find("highlight").get("quads"), "3:10,20,100,32")

            # 5 & 6. prepare_assign_keywords & prepare_assign_groups
            r = await client.call_tool("prepare_assign_keywords", {
                "reference_id": R1, "expected_ids": [], "target_ids": [KW1],
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "assign-keywords")
            self.assertEqual(self.captured_proposals[-1].find("assignment").get("targetIds"), KW1)

            r = await client.call_tool("prepare_assign_groups", {
                "reference_id": R1, "expected_ids": [GRP1], "target_ids": [], "allow_clear": True,
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "assign-groups")
            self.assertEqual(self.captured_proposals[-1].find("assignment").get("allowClear"), "true")

            # 7 & 8. prepare_add_task & prepare_update_task
            r = await client.call_tool("prepare_add_task", {
                "task_name": "Pruefen", "reference_id": R1, "importance": "High", "notes": "PDF vergleichen",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "add-task")
            self.assertEqual(self.captured_proposals[-1].find("task").get("state"), "NotStarted")
            self.assertEqual(self.captured_proposals[-1].find("task/notes").text, "PDF vergleichen")

            r = await client.call_tool("prepare_update_task", {
                "task_id": TASK1, "expected_state": "NotStarted", "state": "Done",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "update-task")
            self.assertEqual(self.captured_proposals[-1].find("task").get("state"), "Done")

            # 9. prepare_add_reference_link
            r = await client.call_tool("prepare_add_reference_link", {
                "source_reference_id": R1, "target_reference_id": R2, "notes": "Siehe auch",
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "add-reference-link")

            # 10. prepare_set_citation_style
            r = await client.call_tool("prepare_set_citation_style", {
                "expected_style_id": STYLE_OLD, "target_style_id": STYLE_NEW,
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "set-citation-style")
            self.assertEqual(self.captured_proposals[-1].find("citationStyle").get("targetStyleId"), STYLE_NEW)

            # 11. prepare_undo
            req_hex = "a" * 32
            r = await client.call_tool("prepare_undo", {
                "undo_operation": "undo-organize", "undo_request_id": req_hex,
            })
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(self.captured_proposals[-1].get("operation"), "undo-organize")
            self.assertEqual(self.captured_proposals[-1].get("undoRequestId"), req_hex)

            # Negative validation guards: ALL rejected BEFORE publication (0 new requests!)
            before = len(self.fixture.requests)
            bad_calls = [
                ("prepare_field_edit", {"reference_id": R1, "field": "DeleteAll", "value": "x"}, "invalid-editable-field"),
                ("prepare_create_knowledge_item", {"kind": "thought", "reference_id": R1, "text": "x"}, "thought-cannot-have-reference-id"),
                ("prepare_create_knowledge_item", {"kind": "thought", "core_statement": "", "text": ""}, "empty-knowledge-item-content"),
                ("prepare_update_knowledge_item", {"knowledge_item_id": KI1, "text": "ohne expected"}, "expected-and-target-pair-required"),
                ("prepare_add_pdf_highlight", {"knowledge_item_id": KI1, "location_id": LOC_ID}, "highlight-requires-quads-or-search-text"),
                ("prepare_assign_keywords", {"reference_id": R1, "expected_ids": [KW1], "target_ids": [], "allow_clear": False}, "clearing-tags-requires-allow-clear"),
                ("prepare_add_reference_link", {"source_reference_id": R1, "target_reference_id": R1}, "self-reference-link-not-allowed"),
                ("prepare_undo", {"undo_operation": "delete-journal", "undo_request_id": req_hex}, "invalid-undo-operation"),
            ]
            for tool_name, args, expected_code in bad_calls:
                with self.subTest(tool=tool_name, expected_code=expected_code):
                    bad = await client.call_tool(tool_name, args)
                    self.assertTrue(bad.is_error)
                    self.assertEqual(bad.structured_content["control"]["code"], expected_code)
                    self.assertEqual(bad.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertEqual(len(self.fixture.requests), before)


if __name__ == "__main__":
    unittest.main()
