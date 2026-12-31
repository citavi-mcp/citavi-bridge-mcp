"""Unit and MCP integration tests for Stufe 2c toolsets: pdf & semantic."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.index import build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from fixtures import Fixture
from test_index import KI1, R1, SAMPLE_SNAPSHOT

LOC_ID = "33333333-3333-3333-3333-333333333333"


class PdfAndSemanticToolsetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-ts2c-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve())
        self.addCleanup(self.fixture.close)

    def _responder(self, cmd: ET.Element):
        op = cmd.get("operation")
        req_id = cmd.attrib["requestId"]
        res = self.fixture.response(cmd)
        if op == "list-attachments":
            res.set("referenceId", cmd.get("id", ""))
            res.set("count", "1")
            att = ET.SubElement(
                res, "attachment", locationId=LOC_ID, locationType="ElectronicAddress",
                linkedResourceType="AttachmentRemote", storage="cloud",
                originalName="aufsatz.pdf", cached="false",
            )
            ET.SubElement(att, "notes").text = "Cloud-PDF"
        elif op == "export-attachment":
            pdf = b"%PDF-1.7\n%cached cloud pdf\n"
            dest = self.fixture.session / f"{req_id}.attachment.pdf"
            dest.write_bytes(pdf)
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("storage", "cloud")
            res.set("originalName", "aufsatz.pdf")
            res.set("cacheTriggered", "true")
            res.set("file", str(dest))
            res.set("sha256", hashlib.sha256(pdf).hexdigest())
            res.set("byteLength", str(len(pdf)))
        elif op == "pdf-extract-text":
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("totalPages", "13")
            res.set("startPage", "1")
            res.set("endPage", "3")
            res.set("truncated", "false")
            for num, lbl, txt in ((1, "i", "Inhaltsverzeichnis"), (2, "ii", "Vorwort"), (3, "1", "Haupttext Kapitel 1")):
                p = ET.SubElement(res, "page", number=str(num), label=lbl)
                p.text = txt
        elif op == "pdf-search-text":
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("matchCount", "1")
            m = ET.SubElement(res, "match", index="0", page="3", quads="3:12.5,40.0,180.2,52.1")
            ET.SubElement(m, "text").text = cmd.get("query", "")
            ET.SubElement(m, "ambient").text = "... im Haupttext Kapitel 1 ..."
        else:
            self.fixture.normal(cmd)
            return
        self.fixture.send(cmd, res)

    async def test_pdf_toolset_end_to_end_and_page_limits(self):
        self.fixture.start(self._responder)
        server = create_server(self.fixture.config, toolsets="pdf")
        async with Client(server) as client:
            listing = await client.list_tools()
            names = {t.name for t in listing.tools}
            self.assertEqual(
                names,
                {
                    "bridge_status", "list_references", "get_field", "export_snapshot", "plan_word_chapters",
                    "list_attachments", "export_attachment", "pdf_extract_text", "pdf_search_text",
                    "build_pdf_index", "search_all_pdfs",
                },
            )
            for tool in listing.tools:
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertIsNotNone(tool.output_schema)

            atts = await client.call_tool("list_attachments", {"reference_id": R1})
            self.assertFalse(atts.is_error)
            self.assertEqual(atts.structured_content["data"]["attachments"][0]["storage"], "cloud")
            self.assertFalse(atts.structured_content["data"]["attachments"][0]["cached"])

            exp = await client.call_tool("export_attachment", {"reference_id": R1, "location_id": LOC_ID, "name": "paper"})
            self.assertFalse(exp.is_error)
            self.assertTrue(exp.structured_content["control"]["cache_triggered"])
            self.assertTrue(Path(exp.structured_content["data"]["path"]).is_file())
            self.assertTrue(exp.structured_content["data"]["path"].endswith(".pdf"))

            ext = await client.call_tool("pdf_extract_text", {
                "reference_id": R1, "location_id": LOC_ID, "start_page": 1, "end_page": 3,
            })
            self.assertFalse(ext.is_error)
            pages = ext.structured_content["data"]["pages"]
            self.assertEqual([(p["number"], p["label"]) for p in pages], [(1, "i"), (2, "ii"), (3, "1")])

            found = await client.call_tool("pdf_search_text", {
                "reference_id": R1, "location_id": LOC_ID, "query": "Kapitel 1", "limit": 10,
            })
            self.assertFalse(found.is_error)
            self.assertEqual(found.structured_content["data"]["matches"][0]["quads"], "3:12.5,40.0,180.2,52.1")

            # Reject > 25 pages span before publishing any bridge request
            before = len(self.fixture.requests)
            too_wide = await client.call_tool("pdf_extract_text", {
                "reference_id": R1, "location_id": LOC_ID, "start_page": 1, "end_page": 30,
            })
            self.assertTrue(too_wide.is_error)
            self.assertEqual(too_wide.structured_content["control"]["code"], "page-range-too-large")
            self.assertEqual(too_wide.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertEqual(len(self.fixture.requests), before)

    async def test_semantic_search_works_offline_with_freshness_metadata(self):
        idx_dir = Path(self.temp.name).resolve() / "Index"
        idx_path = idx_dir / "citavi-index.sqlite3"
        build_index_from_snapshot(idx_path, SAMPLE_SNAPSHOT, allowed_roots=(idx_dir,))

        def no_session():
            raise BridgeError("no-active-bridge-session", session=None)

        server = create_server(
            no_session,
            session_getter=lambda: None,
            toolsets="semantic",
            index_path=idx_path,
            index_allowed_roots=(idx_dir,),
            index_project_matcher=lambda cid: cid == "cloud:testproject123456789012345678901234",
        )
        async with Client(server) as client:
            listing = await client.list_tools()
            names = {t.name for t in listing.tools}
            self.assertIn("semantic_search", names)
            self.assertIn("sync_index", names)
            self.assertIn("index_status", names)

            res = await client.call_tool("semantic_search", {"query": "Verfassung Datenschutz", "scope": "all", "limit": 5})
            self.assertFalse(res.is_error)
            self.assertEqual(res.structured_content["control"]["readScope"], "local-sqlite-index")
            self.assertIn("index_age_seconds", res.structured_content["control"])
            self.assertNotIn("data_freshness", res.structured_content["control"])  # readScope says it.
            self.assertNotIn("session", res.structured_content["control"])
            ids = [m["id"] for m in res.structured_content["data"]["matches"]]
            self.assertTrue(R1 in ids or KI1 in ids)


if __name__ == "__main__":
    unittest.main()
