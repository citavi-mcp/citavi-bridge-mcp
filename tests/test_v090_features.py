"""Release 0.9.0. Synthetic local inputs and in-process MCP calls only."""
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

from mcp import Client

from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.tools import Tools
from citavi_bridge_mcp.write_proposals import build_attach_epub_proposal, build_create_person_proposal
from citavi_bridge_mcp.write_transport import _attachment_details
from fixtures import Fixture

ID = "11111111-1111-1111-1111-111111111111"


class LocalChecks(unittest.TestCase):
    def test_one_explicit_external_docx(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            for sub in ("inputs", "output", "bridge", "outside"):
                (base / sub).mkdir()
            config = SimpleNamespace(input_roots=(base / "inputs",), output_root=base / "output",
                                     bridge_root=base / "bridge")
            tools = Tools(SimpleNamespace(config=config))
            word = base / "outside" / "My Paper.DOCX"
            word.write_bytes(b"input")
            self.assertEqual(tools._input(str(word), ".docx", 5), b"input")
            for doc, suffix in ((base / "bridge" / "test.docx", ".docx"),
                                (word.with_suffix(".xml"), ".xml"),
                                (word.with_suffix(".docm"), ".docx")):
                doc.write_bytes(b"file")
                with self.assertRaises(BridgeError):
                    tools._input(str(doc), suffix, 10)
            for path in ("file.docx", "//server/share/abc.docx", str(word) + ":stream.docx",
                         str(base / "outside" / ".." / "outside" / word.name)):
                with self.assertRaises(BridgeError):
                    tools._input(path, ".docx", 10)
            with self.assertRaises(BridgeError):
                tools._input(str(word), ".docx", 4)
            self.assertEqual(word.read_bytes(), b"input")

    def test_size_warning_boundary_and_unavailable(self):
        reply = ET.fromstring('<result><attachment sourceBytes="8700000" fileName="book.pdf"/></result>')
        for size, warn in ((None, True), (1000000, True), (6960000, True), (6960001, False),
                           (8700000, False), (10440000, True)):
            if size is not None:
                reply[0].set("citaviBytes", str(size))
            info = _attachment_details(reply)
            self.assertEqual(info["source_bytes"], 8700000)
            self.assertEqual(info["citavi_bytes"], size)
            self.assertEqual(info["file_name"], "book.pdf")
            self.assertEqual(bool(info["size_warning"]), warn)
        self.assertIsNone(_attachment_details(ET.Element("result")))

    def test_person_input(self):
        for name in ("", " ", " Extra ", "A" * 301, "A\x00"):
            with self.assertRaises(BridgeError):
                build_create_person_proposal(name, "Test")
        node = ET.fromstring(build_create_person_proposal("Anne", "Test & Muster"))
        self.assertEqual(node.find("people").get("LastName"), "Test & Muster")

    def test_epub_requires_existing_reference_extension_and_hash(self):
        for existing, path, sha in (("", "name.epub", "f" * 64), (ID, "wrong.pdf", "f" * 64),
                                    (ID, "name.epub", "short")):
            with self.assertRaises(BridgeError):
                build_attach_epub_proposal("Thesis", existing, path, sha)


class NewTools(unittest.IsolatedAsyncioTestCase):
    async def test_person_and_epub_through_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = Fixture(Path(tmp).resolve(), cloud=True)
            self.addCleanup(fx.close)
            calls = []

            class Writer:
                def prepare_write_plan(self, proposal_xml, name):
                    calls.append(ET.fromstring(proposal_xml))
                    return {"control": {"outcome": "success"}, "data": {}}

            names = {"prepare_create_person", "prepare_attach_epub"}
            for mode, sets in (("readonly", "write"), ("CloudOriginalWrites", "core")):
                async with Client(create_server(fx.config, toolsets=sets, write_mode=mode)) as client:
                    self.assertFalse(names & {t.name for t in (await client.list_tools()).tools})
            server = create_server(fx.config, toolsets=("core", "write"), write_mode="CloudOriginalWrites",
                                   write_provider=lambda: (Writer(), {"session": fx.config.session}))
            async with Client(server) as client:
                schema = await client.call_tool("describe_write_schemas", {"operation": "create-person"})
                self.assertIn("first_name", schema.structured_content["data"]["call"]["arguments_schema"]["properties"])
                for name, args in (("prepare_create_person", {"first_name": "Ada", "last_name": "Müller"}),
                                   ("prepare_attach_epub", {"existing_id": ID, "reference_type": "Thesis",
                                                            "epub_path": str(fx.inputs / "Test.epub"),
                                                            "epub_sha256": "e" * 64, "notes": "My note"})):
                    res = await client.call_tool(name, args)
                    self.assertFalse(res.is_error, res.structured_content)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0].get("operation"), "create-person")
                self.assertEqual(calls[0].find("people").get("LastName"), "Müller")
                self.assertEqual(calls[1].find("record").get("existingId"), ID)
                self.assertEqual(calls[1].find("record/file").get("notes"), "My note")
                self.assertEqual(calls[1].find("record/file").get("sha256"), "e" * 64)
