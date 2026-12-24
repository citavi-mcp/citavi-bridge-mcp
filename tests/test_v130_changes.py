"""The planning tools are operations of prepare_change. The checks behind them stay the same."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

from mcp import Client, MCPError

from citavi_bridge_mcp.changes import UNDO
from citavi_bridge_mcp.server import _TOOL_ARG_SPECS, FOLDED_TOOLS, create_server
from citavi_bridge_mcp.write_proposals import HIGHLIGHT_COLORS, QUOTATION_TYPES, UNDO_OPERATIONS
from fixtures import Fixture
import host_adapter
import setup
from test_v110_usability import ROOT, ConnectionCase

A, B, C = (f"00000000-0000-0000-0000-0000000000a{n}" for n in (1, 2, 3))
HEX = "a" * 32
# One valid call for every operation. A new planning tool needs an entry here.
CALLS = {
    "write_plan": {"proposal_xml": '<proposal operation="assign-keywords" />'},
    "field_edit": {"reference_id": A, "field": "Title", "value": "Werk <1> & Söhne"},
    "field_edits": {"edits": [{"reference_id": A, "field": "Year", "value": "2024"}]},
    "set_reference_periodical": {"reference_id": A, "periodical_id": B},
    "create_person": {"last_name": "Müller", "first_name": "Eva"},
    "edit_periodicals": {"items": [{"periodical_id": A, "expected_name": "Recht", "name": "RECHT"}]},
    "set_person_sex": {"items": [{"person_id": A, "expected_name": "Müller, Eva", "sex": "Female"}]},
    "create_periodical": {"name": "Neue Zeitschrift"},
    "rename_person": {"person_id": A, "first_name": "Eva", "last_name": "Muster"},
    "merge_persons": {"source_person_id": A, "target_person_id": B},
    "replace_reference_persons": {"reference_id": A, "role": "Authors", "person_ids": [B, C]},
    "create_categories": {"paths": [["Teil 1", "Kapitel"]]},
    "assign_categories_batch": {"assignments": [{"reference_id": A, "expected_ids": [], "target_ids": [B]}]},
    "assign_groups_batch": {"assignments": [{"reference_id": A, "expected_ids": [], "target_ids": [B]}]},
    "assign_keywords_batch": {"assignments": [{"reference_id": A, "expected_ids": [], "target_ids": [B]}]},
    "change_reference_type": {"reference_id": A, "expected_type": "Book", "target_type": "Thesis"},
    "change_reference_type_batch": {"items": [{"reference_id": A, "expected_type": "Book", "target_type": "Thesis"}]},
    "composite_plan": {"steps": [{"operation": "apply-batch", "edits": [{"reference_id": A, "field": "Year", "value": "2024"}]}]},
    "import_bibtex": {"bibtex": "@book{x, title={Werk}, year={2024}}"},
    "import_csl_json": {"csl_json": '[{"type": "book", "title": "Werk"}]'},
    "attach_epub": {"reference_type": "Book", "existing_id": A, "epub_path": "werk.epub", "epub_sha256": "e" * 64},
    "import_record": {"reference_type": "Book", "fields": {"Title": "Werk"}},
    "create_knowledge_item": {"reference_id": A, "core_statement": "Kern", "text": "Text"},
    "update_knowledge_item": {"knowledge_item_id": A, "expected_text": "alt", "text": "neu"},
    "add_pdf_highlight": {"knowledge_item_id": A, "location_id": B, "page": 1, "search_text": "Haftung"},
    "assign_keywords": {"reference_id": A, "expected_ids": [], "target_ids": [B]},
    "assign_groups": {"reference_id": A, "expected_ids": [], "target_ids": [B]},
    "add_task": {"task_name": "Prüfen"},
    "update_task": {"task_id": A, "expected_state": "NotStarted", "state": "Done"},
    "add_reference_link": {"source_reference_id": A, "target_reference_id": B},
    "set_citation_style": {"expected_style_id": A, "target_style_id": B},
    "set_parent_reference": {"reference_id": A, "parent_reference_id": B},
    "merge_periodicals": {"source_id": A, "target_id": B},
    "set_reference_series": {"reference_id": A, "series_title_name": "Reihe"},
    "undo": {"undo_operation": "undo", "undo_request_id": HEX},
}


class PrepareChange(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fixture.close)
        self.plans = plans = []

        class Writer:
            def prepare_write_plan(self, proposal_xml, name="write-plan"):
                plans.append((proposal_xml, name))
                return {"control": {"outcome": "success"}, "data": {}}

        self.server = create_server(self.fixture.config, toolsets="write", write_mode="CloudOriginalWrites",
                                    write_provider=lambda: (Writer(), {"session": self.fixture.config.session}))

    async def test_an_operation_plans_exactly_what_its_tool_plans(self):
        self.assertEqual(set(CALLS), set(FOLDED_TOOLS))
        async with Client(self.server) as client:
            for operation, arguments in CALLS.items():
                with self.subTest(operation=operation):
                    self.plans.clear()
                    by_name = await client.call_tool("prepare_" + operation, arguments)
                    as_operation = await client.call_tool("prepare_change", {"operation": operation, "arguments": arguments})
                    self.assertFalse(as_operation.is_error, as_operation.structured_content)
                    self.assertEqual(as_operation.structured_content, by_name.structured_content)
                    self.assertEqual(len(self.plans), 2)
                    self.assertEqual(self.plans[0], self.plans[1])
                    ET.fromstring(self.plans[0][0])

    async def test_the_list_is_short_and_complete(self):
        async with Client(self.server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        self.assertFalse(set(tools) & set(FOLDED_TOOLS.values()))
        self.assertEqual({name for name in tools if name.startswith("prepare_")}, {"prepare_change", "prepare_remove_attachment"})
        self.assertNotIn("remove_attachment", FOLDED_TOOLS)
        self.assertFalse(tools["prepare_change"].annotations.destructive_hint)
        text = tools["prepare_change"].description
        for operation, tool in FOLDED_TOOLS.items():
            shown = re.search(rf"(?:^|[ ;]){operation}\(([^)]*)\)", text)
            self.assertIsNotNone(shown, operation)
            shown = {item.replace("[]", "") for item in shown.group(1).split(", ")}
            for name, (_, required) in _TOOL_ARG_SPECS[tool].items():
                if required:
                    self.assertIn(name, shown, operation)
                elif name not in ("name", "maximum_affected_references"):
                    self.assertIn(name + "?", shown, operation)

    async def test_a_wrong_call_plans_nothing_and_shows_the_right_one(self):
        async with Client(self.server) as client:
            for arguments, code in (({"foo": "x", "person_id": A}, "unknown-tool-arguments"), ({}, "missing-tool-arguments"),
                                    ({"person_id": 1}, "invalid-tool-argument-type"),
                                    ({"person_id": A, "is_organization": 1}, "invalid-tool-argument-type")):
                with self.subTest(code=code):
                    reply = await client.call_tool("prepare_change", {"operation": "rename_person", "arguments": arguments})
                    control, data = reply.structured_content["control"], reply.structured_content["data"]
                    self.assertTrue(reply.is_error)
                    self.assertEqual((control["code"], control["outcome"]), (code, "rejected-before-publication"))
                    self.assertEqual(data["call"]["operation"], "rename_person")
                    self.assertEqual(data["call"]["arguments_schema"]["required"], ["person_id"])
            # Deleting an attachment keeps its own tool, and prepare_change cannot call itself.
            for operation in ("remove_attachment", "prepare_remove_attachment", "change", "apply_write_plan", "save_project", "", "nope"):
                with self.subTest(operation=operation):
                    reply = await client.call_tool("prepare_change", {"operation": operation, "arguments": {}})
                    self.assertEqual(reply.structured_content["control"]["code"], "unknown-write-operation")
                    self.assertEqual(reply.structured_content["data"]["valid_operations"], sorted(FOLDED_TOOLS))
            for operation, name, value in (("field_edits", "edits", ["x"]), ("field_edits", "edits", {}), ("composite_plan", "steps", ["x"]),
                                           ("assign_groups_batch", "assignments", ["x"]), ("create_categories", "paths", ["x"]),
                                           ("import_record", "authors", [1]), ("import_record", "fields", [])):
                with self.subTest(operation=operation, value=value):
                    arguments = {**CALLS[operation], name: value}
                    reply = await client.call_tool("prepare_change", {"operation": operation, "arguments": arguments})
                    by_name = await client.call_tool("prepare_" + operation, arguments)
                    self.assertTrue(reply.is_error)
                    self.assertEqual(*(answer.structured_content["control"]["code"] for answer in (reply, by_name)))
            for raw in ({"operation": "undo", "arguments": "{}"}, {"operation": "undo"}, {"operation": 1, "arguments": {}}):
                self.assertTrue((await client.call_tool("prepare_change", raw)).is_error)
        self.assertEqual(self.plans, [])

    async def test_a_deletion_needs_the_tool_that_says_so(self):
        removal = (f'<proposal operation="remove-attachment"><attachment referenceId="{A}" locationId="{B}" expectedUri="werk.pdf" '
                   'confirmDelete="true"/></proposal>')
        async with Client(self.server) as client:
            for tool in ("prepare_change", "make_change"):
                reply = await client.call_tool(tool, {"operation": "write_plan", "arguments": {"proposal_xml": removal}})
                control = reply.structured_content["control"]
                self.assertEqual((reply.is_error, control["code"]), (True, "attachment-removal-has-its-own-tool"))
                self.assertIn("prepare_remove_attachment", control["hint"])
            self.assertEqual(self.plans, [])
            reply = await client.call_tool("prepare_remove_attachment", {
                "reference_id": A, "location_id": B, "expected_uri": "werk.pdf", "confirm_delete": True})
            self.assertFalse(reply.is_error, reply.structured_content)
        self.assertEqual(len(self.plans), 1)

    async def test_the_undo_text_names_the_right_operation(self):
        publisher = {"reference_id": A, "field": "Publisher", "value": "Beck"}
        book = {"type": "book", "title": "Werk"}
        async with Client(self.server) as client:
            async def planned(operation, arguments):
                self.plans.clear()
                await client.call_tool("prepare_change", {"operation": operation, "arguments": arguments})
                return UNDO.get(ET.fromstring(self.plans[0][0]).get("operation"))

            reply = await client.call_tool("describe_write_schemas", {"operation": "undo"})
            text = dict(re.findall(r"(undo[a-z-]*) für ([^.]*)\.", reply.structured_content["data"]["call"]["description"]))
            named = {operation: undo for undo, words in text.items() for operation in re.findall(r"[a-z]+(?:_[a-z]+)+", words)}
            # What an operation plans can depend on its arguments. The text says so.
            for operation, arguments, words in (
                    ("field_edit", publisher, "nur Publisher"), ("field_edits", {"edits": [publisher]}, "nur Publisher"),
                    ("field_edits", {"edits": [publisher, *CALLS["field_edits"]["edits"]]}, "Publisher zusammen mit anderen Feldern"),
                    ("import_bibtex", {"bibtex": "@book{x, title={Eins}}\n@book{y, title={Zwei}}"}, "mehrere Titel aus import_bibtex"),
                    ("import_csl_json", {"csl_json": json.dumps([book, {**book, "title": "Zwei"}])}, "mehrere Titel aus import_bibtex oder import_csl_json")):
                with self.subTest(operation=operation, words=words):
                    self.assertIn(words, text[await planned(operation, arguments)])
            usual = {operation: await planned(operation, arguments) for operation, arguments in CALLS.items()
                     if operation not in ("write_plan", "undo")}
        self.assertEqual((usual["import_bibtex"], usual["import_csl_json"]), (None, None))  # One title only.
        del named["import_bibtex"], named["import_csl_json"]
        self.assertEqual(named, {operation: undo for operation, undo in usual.items() if undo})

    async def test_other_spellings_mean_the_same_operation(self):
        async with Client(self.server) as client:
            for spelling in ("rename-person", "prepare_rename_person", " rename_person "):
                reply = await client.call_tool("prepare_change", {"operation": spelling, "arguments": CALLS["rename_person"]})
                self.assertFalse(reply.is_error, spelling)
            reply = await client.call_tool("prepare_change", {"operation": "apply-batch", "arguments": CALLS["field_edits"]})
            self.assertFalse(reply.is_error)
        self.assertEqual(len(self.plans), 4)

    async def test_every_operation_explains_itself(self):
        async with Client(self.server) as client:
            for operation, tool in FOLDED_TOOLS.items():
                plain = await client.call_tool("describe_write_schemas", {"operation": operation})
                for spelling in (operation, operation.replace("_", "-"), f" {operation} "):
                    with self.subTest(operation=spelling):
                        reply = await client.call_tool("describe_write_schemas", {"operation": spelling})
                        self.assertEqual(reply.structured_content["data"], plain.structured_content["data"])
                        call = reply.structured_content["data"]["call"]
                        self.assertEqual((call["tool"], call["operation"]), ("make_change", operation))
                        self.assertEqual(set(call["arguments_schema"]["properties"]), set(_TOOL_ARG_SPECS[tool]))
                        self.assertIs(call["arguments_schema"]["additionalProperties"], False)
                        self.assertGreater(len(call["description"]), 20)
                        self.assertLess(len(json.dumps(reply.structured_content["data"], ensure_ascii=False)), 7_000)

    async def test_the_explanation_names_the_allowed_values(self):
        async with Client(self.server) as client:
            for operation in ("remove-attachment", "set-publishers", "run_pdf_import_batch"):  # Without a planning tool of their own here.
                replies = [await client.call_tool("describe_write_schemas", {"operation": text}) for text in (operation, f" {operation} ")]
                self.assertFalse(replies[1].is_error, operation)
                self.assertEqual(replies[0].structured_content["data"], replies[1].structured_content["data"])
            reply = await client.call_tool("describe_write_schemas", {"operation": "change-reference-type"})
            self.assertEqual(reply.structured_content["data"]["batch"]["operation"], "change_reference_type_batch")
            for operation, values in (("create_knowledge_item", QUOTATION_TYPES), ("add_pdf_highlight", HIGHLIGHT_COLORS),
                                      ("undo", UNDO_OPERATIONS)):
                reply = await client.call_tool("describe_write_schemas", {"operation": operation})
                words = set(re.findall(r"[A-Za-z-]+", reply.structured_content["data"]["call"]["description"]))
                self.assertLessEqual(set(values), words, operation)

    async def test_without_write_access_there_is_nothing_to_call(self):
        edit = {"operation": "field_edits", "arguments": CALLS["field_edits"]}
        calls = {"prepare_change": edit, "make_change": {"operation": "rename_person", "arguments": {}}, "prepare_field_edits": CALLS["field_edits"],
                 "describe_write_schemas": {"operation": "undo"}, "prepare_remove_attachment": {
                     "reference_id": A, "location_id": B, "expected_uri": "werk.pdf", "confirm_delete": True}}

        async def known(client, tool):
            """Whether the server has the tool. A tool that refuses a call still answers with a control block."""
            try:
                return (await client.call_tool(tool, calls[tool])).structured_content is not None
            except MCPError:
                return False

        async with Client(self.server) as client:
            for tool in calls:
                self.assertTrue(await known(client, tool), tool)
        self.plans.clear()
        for sets, mode in (("write", "readonly"), ("all-readonly,write", "LocalReadOnly"), ("core", "CloudOriginalWrites"),
                           ("all", "CloudOriginalWrites")):
            server = create_server(self.fixture.config, toolsets=sets, write_mode=mode)
            async with Client(server) as client:
                names = {tool.name for tool in (await client.list_tools()).tools}
                self.assertFalse(names & set(calls), (sets, mode))
                for tool in calls:
                    self.assertFalse(await known(client, tool), (sets, mode, tool))
        self.assertEqual(self.plans, [])


class StartOfThePythonEnvironment(unittest.TestCase):
    def test_the_wait_for_the_last_error_lines_does_not_depend_on_the_tick(self):
        macro = (ROOT / "macro_addon.cs.in").read_text(encoding="utf-8")
        self.assertIn("if(!ok){ending.Start();", macro)
        self.assertIn("ending.ElapsedMilliseconds<3000", macro)


class WorkspaceInstructions(unittest.TestCase):
    def test_an_update_recognises_the_text_of_the_last_release(self):
        # Start of the SHA-256 of the file that 1.2.0 wrote for each mode.
        released = {"readonly": "9ee6b818660e349d", "CloudTestWrites": "7d9196faa1a1321f", "CloudOriginalWrites": "b1e21ed5dba8fc7d",
                    "LocalReadOnly": "0764b32c9fe706a8", "LocalWrites": "f8a0eaf11ff85604"}
        self.assertEqual(set(released), set(setup.SUPPORTED_SETUP_WRITE_MODES))
        for mode, digest in released.items():
            with self.subTest(mode=mode):
                old = setup._generated_workspace_instructions(mode, setup._WRITE_STEPS_1_2)
                self.assertEqual(hashlib.sha256(old).hexdigest()[:16], digest)
                new = setup._generated_workspace_instructions(mode)
                self.assertLessEqual({old, new}, setup._ALL_GENERATED_WORKSPACE_INSTRUCTIONS)
                self.assertEqual(b"make_change" in new, mode not in setup.READ_MODES)
                self.assertEqual(b"Lokale Ergebnisse" in new, mode in setup.LOCAL_MODES)
                self.assertNotIn(old + b"Eigene Zeile", setup._ALL_GENERATED_WORKSPACE_INSTRUCTIONS)


class Audit(ConnectionCase):
    async def test_the_log_names_the_operation_but_no_values(self):
        folder = self.connection("CloudTestWrites")
        async with Client(host_adapter.build_server(folder, root=ROOT, toolsets="write")) as client:
            for operation in ("prepare_rename-person", "geheimer Text"):
                for tool in ("prepare_change", "make_change"):
                    await client.call_tool(tool, {"operation": operation, "arguments": {"first_name": "geheimer Wert"}})
        text = "".join(path.read_text(encoding="utf-8") for path in (folder / "Logs" / "Clients").glob("*/audit.ndjson"))
        starts = [entry for entry in map(json.loads, text.splitlines()) if entry["event"] == "tool-start"]
        self.assertEqual([entry.get("operation") for entry in starts], ["rename_person", "rename_person", None, None])
        self.assertNotIn("geheim", text)


if __name__ == "__main__":
    unittest.main()
