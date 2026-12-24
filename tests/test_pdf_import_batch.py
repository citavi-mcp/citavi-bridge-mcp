"""Batch errors must not reach the writer or echo item values."""
import inspect
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_proposals import build_import_record_proposal
from citavi_bridge_mcp.write_transport import ALLOWED_PLAN_OPERATIONS
from fixtures import Fixture

TOOL = "run_pdf_import_batch"
ALLOWED = sorted(inspect.signature(build_import_record_proposal).parameters)
PDF = {
    "reference_type": "Book",
    "existing_id": "11111111-1111-1111-1111-111111111111",
    "pdf_path": "example.pdf",
    "pdf_sha256": "a" * 64,
    "metadata_only": False,
}


class BatchContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        fx = Fixture(Path(folder.name).resolve(), cloud=True)
        self.plans = []

        class Writer:
            def prepare_write_plan(inner, proposal_xml, name):
                self.plans.append((name, ET.fromstring(proposal_xml)))
                # Stop after preparing the synthetic proposal. No save, SDK or PDF access.
                return {"control": {"outcome": "rejected-before-mutation", "code": "test-stop"}, "data": {}}

        server = create_server(
            fx.config, toolsets=("core", "write"), write_mode="CloudOriginalWrites",
            write_provider=lambda: (Writer(), {"session": fx.config.session}),
        )
        self.server = server

    async def call(self, tool, args):
        async with Client(self.server) as client:
            return await client.call_tool(tool, args)

    async def check_error(self, items, index, code="invalid-pdf-import-batch-item-args"):
        reply = await self.call(TOOL, {"items": items})
        self.assertTrue(reply.is_error)
        payload = reply.structured_content
        self.assertEqual(payload["control"]["code"], code)
        self.assertEqual(payload["control"]["outcome"], "rejected-before-mutation")
        self.assertFalse(payload["control"]["project_mutated"])
        self.assertEqual(self.plans, [])
        data = payload["data"]
        self.assertEqual(data["failed_index"], index)
        self.assertEqual(data["allowed_item_keys"], ALLOWED)
        self.assertIn(f"index {index}", data["message"])
        self.assertNotIn("DO_NOT_ECHO", json.dumps(payload))
        return data

    async def test_name_and_notes_independent(self):
        for has_name in (True, False):
            for notes in ("", "Notiz & <PDF>"):
                with self.subTest(has_name=has_name, notes=notes):
                    self.plans.clear()
                    item = dict(PDF)
                    if notes:
                        item["pdf_notes"] = notes
                    if has_name:
                        item["name"] = "DO_NOT_ECHO"
                        data = await self.check_error([item] * 10, 0)
                        self.assertEqual(data["unknown_item_keys"], ["name"])
                        self.assertIn("name", data["message"])
                        self.assertIn("pdf_notes", data["message"])
                    else:
                        await self.call(TOOL, {"items": [item]})
                        (name, proposal), = self.plans
                        self.assertEqual(name, "pdf-batch-1")
                        self.assertEqual(proposal.find("record/file").get("notes"), notes)

    async def test_last_item_multiple_unknown_keys_and_privacy(self):
        bad = {**PDF, "typo": "DO_NOT_ECHO", "name": "DO_NOT_ECHO"}
        data = await self.check_error([PDF] * 9 + [bad], 9)
        self.assertEqual(data["unknown_item_keys"], ["name", "typo"])
        self.assertIn("typo", data["message"])
        await self.check_error([{**PDF, "folder/DO_NOT_ECHO.pdf": True}], 0)

    async def test_missing_and_conditional_fields(self):
        data = await self.check_error([{"fields": {"Title": "DO_NOT_ECHO"}}], 0)
        self.assertEqual(data["missing_item_keys"], ["reference_type"])
        await self.check_error([{"reference_type": "Book", "fields": {"Title": "X"},
                                 "pdf_notes": "DO_NOT_ECHO"}], 0, "pdf-metadata-requires-pdf-path")
        data = await self.check_error([{"reference_type": "Book", "existing_id": PDF["existing_id"]}],
                                      0, "existing-id-requires-pdf")
        self.assertEqual(data["missing_field"], "pdf_path")

    async def test_internal_type_error_is_not_an_argument_error(self):
        with patch("citavi_bridge_mcp.server.build_import_record_proposal",
                   side_effect=TypeError("DO_NOT_ECHO")):
            await self.check_error([PDF], 0, "pdf-import-batch-proposal-error")

    async def test_batch_schema_is_discoverable_but_not_a_plan_operation(self):
        async def describe(**kw):
            reply = await self.call("describe_write_schemas", kw)
            self.assertFalse(reply.is_error)
            return reply.structured_content["data"]
        schema = await describe(operation=TOOL)
        self.assertNotIn(TOOL, ALLOWED_PLAN_OPERATIONS)
        self.assertEqual(schema["operation"], TOOL)
        self.assertEqual(schema["allowed_item_keys"], ALLOWED)
        self.assertEqual(schema["item_schema"]["required"], ["reference_type"])
        self.assertFalse(schema["item_schema"]["additionalProperties"])
        self.assertEqual(sorted(schema["item_schema"]["properties"]), ALLOWED)
        self.assertEqual((schema["min_items"], schema["max_items"]), (1, 10))
        self.assertIn("pdf_notes", schema["item_schema"]["properties"])
        self.assertNotIn("name", schema["item_schema"]["properties"])
        for item in schema["example"]["items"]:
            build_import_record_proposal(**item)
        overview = await describe()
        self.assertNotIn("item_schema", str(overview))
        self.assertIn("operation", overview["next_step"])
        self.assertIn(TOOL, overview["valid_operations"])

    async def test_thesis_existing_and_new_types(self):
        thesis = dict(PDF, reference_type="Thesis", pdf_notes="Thesis PDF")
        await self.call(TOOL, {"items": [thesis]})
        (_, proposal), = self.plans
        self.assertEqual(proposal.find("record").get("type"), "Thesis")
        self.assertEqual(proposal.find("record").get("existingId"), PDF["existing_id"])
        self.plans.clear()
        for kind in ("Thesis", "NewspaperArticle"):
            new = dict(thesis, reference_type=kind, fields={"Title": "New"})
            del new["existing_id"]
            await self.call(TOOL, {"items": [new]})
            self.assertEqual(self.plans[-1][1].find("record").get("type"), kind)
            self.plans.clear()
        await self.check_error([dict(thesis, reference_type="MusicTrack", existing_id=None, fields={"Title": "New"})],
                               0, "invalid-reference-type")
        await self.check_error([dict(thesis, pdf_path=None)], 0, "existing-id-requires-pdf")
        await self.check_error([dict(thesis, reference_type="Other")], 0, "invalid-reference-type")
