"""Regression cases from Claude's independent MCP 0.1.0 review."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from unittest.mock import patch
import unittest
import zipfile
import zlib
from dataclasses import replace

from mcp import Client
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.safety import xml
from citavi_bridge_mcp.tools import invoke
from citavi_bridge_mcp.client import FileClient
from test_client import Base
from fixtures import RID


def corrupt_word(source, target, part, method=False):
    with zipfile.ZipFile(source) as archive, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for entry in archive.infolist():
            out.writestr(entry.filename, archive.read(entry))
    data = bytearray(target.read_bytes())
    with zipfile.ZipFile(target) as archive:
        info = archive.getinfo(part)
    if not method:
        start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
        for index in range(start, start + min(6, info.compress_size)):
            data[index] ^= 255
    else:
        struct.pack_into("<H", data, info.header_offset + 8, 9)
        offset = 0
        while (offset := data.find(b"PK\x01\x02", offset)) >= 0:
            size = struct.unpack_from("<H", data, offset + 28)[0]
            if data[offset+46:offset+46+size].decode() == part:
                struct.pack_into("<H", data, offset + 10, 9)
            offset += 4
    target.write_bytes(data)


class ReviewRegressions(Base):
    def test_R01_error_child_text_preserves_crlf(self):
        message = "CLOUD_LESESPERRE\r\nTitle & <details>"
        def reply(c):
            r = self.fixture.response(c)
            r.set("ok", "false")
            ET.SubElement(r, "error").text = message
            self.fixture.send(c, r)
        self.fixture.start(reply)
        r = invoke(self.tools, "bridge_status")
        self.assertEqual(r["data"]["bridge_error"], message)
        self.assertEqual(r["control"]["outcome"], "failed-or-unknown")

    def test_R01_ambiguous_error_formats_are_rejected(self):
        # Exactly one scalar child, never an attribute or mixed child/attribute fallback.
        for mode in ("attribute", "duplicate", "nested", "mixed"):
            with self.subTest(mode=mode):
                def reply(c):
                    r = self.fixture.response(c)
                    r.set("ok", "false")
                    if mode in ("attribute", "mixed"):
                        r.set("error", "old fake format")
                    if mode != "attribute":
                        child = ET.SubElement(r, "error")
                        child.text = "a"
                        if mode == "duplicate":
                            ET.SubElement(r, "error").text = "b"
                        if mode == "nested":
                            ET.SubElement(child, "error").text = "b"
                    self.fixture.send(c, r)
                if self.fixture.thread is None:
                    self.fixture.start(reply)
                else:
                    self.fixture.callback = reply
                r = invoke(self.tools, "bridge_status")
                self.assertEqual(r["control"]["code"], "invalid-bridge-error-format")

    def test_R02_corrupt_parts_rejected_before_any_snapshot(self):
        word, profile = self.fixture.word()
        self.fixture.start()
        for part in ("docProps/custom.xml", "word/document.xml", "word/styles.xml"):
            for method in (False, True):
                with self.subTest(part=part, unsupported=method):
                    target = self.fixture.inputs / "corrupt.docx"
                    corrupt_word(word, target, part, method)
                    r = invoke(self.tools, "plan_word_chapters", word_path=str(target), profile_path=profile)
                    self.assertEqual(r["control"]["outcome"], "rejected-before-publication")
                    self.assertEqual(r["control"]["code"], "invalid-word-archive")
                    self.assertFalse(self.fixture.requests)

    def test_R02_all_unexpected_preflight_exceptions_are_structured(self):
        word, profile = self.fixture.word()
        for error in (zlib.error("bad deflate"), EOFError("short"), NotImplementedError("compression"),
                      AttributeError("shape"), IndexError("bounds")):
            with self.subTest(error=type(error).__name__), patch.object(zipfile.ZipFile, "read", side_effect=error):
                r = invoke(self.tools, "plan_word_chapters", word_path=word, profile_path=profile)
                self.assertEqual(r["control"]["outcome"], "rejected-before-publication")
                self.assertEqual(r["control"]["code"], "invalid-word-archive")

    def test_R02_all_unexpected_planner_errors_keep_published_context(self):
        word, profile = self.fixture.word()
        self.fixture.start()
        for error in (zlib.error("bad deflate"), EOFError("short"), NotImplementedError("compression"),
                      AttributeError("shape"), IndexError("bounds")):
            with self.subTest(error=type(error).__name__), patch(
                    "citavi_bridge_mcp.vendor.plan_word_chapters.plan_chapters_bytes", side_effect=error):
                r = invoke(self.tools, "plan_word_chapters", word_path=word, profile_path=profile)
                self.assertEqual(r["control"]["outcome"], "failed-or-unknown")
                self.assertEqual(r["control"]["request_id"], self.fixture.requests[-1].get("requestId"))
                self.assertEqual(r["control"]["attempt_id"], self.fixture.requests[-1].get("attemptId"))
                self.assertEqual(r["control"]["session"], self.fixture.config.session)
                self.assertNotIn("planner_error", r["control"])

    def test_R02_unexpected_top_level_failure_keeps_context(self):
        self.fixture.start()
        with patch.object(self.tools, "_artifact", side_effect=AttributeError("after snapshot")):
            r = invoke(self.tools, "export_snapshot")
        self.assertEqual(r["control"]["outcome"], "failed-or-unknown")
        self.assertEqual(r["control"]["code"], "local-processing-error")
        self.assertEqual(r["control"]["request_id"], self.fixture.requests[-1].get("requestId"))

    def test_R04_encoded_list_title_is_lossless_json_safe(self):
        import base64
        encoded = base64.b64encode("Title\x01\ud800".encode("utf-16-le", "surrogatepass")).decode()
        def reply(c):
            r = self.fixture.response(c)
            r.set("total", "1")
            ET.SubElement(r, "reference", id=RID, encoding="base64-utf16le").text = encoded
            self.fixture.send(c, r)
        self.fixture.start(reply)
        r = self.tools.list_references()
        item = r["data"]["references"][0]
        self.assertEqual(item["title_base64"], encoded)
        self.assertEqual(item["title_encoding"], "base64-utf16le")
        self.assertNotIn("title", item)
        json.dumps(r).encode("utf-8")

    def test_R05_long_bridge_root_rejected(self):
        folder = self.fixture.root / ("p" * 140)
        self.assert_code("bridge-root-too-long", replace, self.fixture.config, bridge_root=folder)

    def test_bridge_version_is_explicitly_pinned_not_accepted_as_a_silent_upgrade(self):
        from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
        self.client.check_manifest()
        client93 = FileClient(replace(self.fixture.config, implementation_version="9.3"))
        self.fixture.manifest.set("implementationVersion", "9.3")
        self.fixture.write_manifest()
        client93.check_manifest()
        self.assert_code("manifest-binding-mismatch", self.client.check_manifest)
        self.fixture.manifest.set("implementationVersion", BRIDGE_IMPLEMENTATION_VERSION)
        self.fixture.write_manifest()
        self.assert_code("manifest-binding-mismatch", client93.check_manifest)
        self.fixture.manifest.set("implementationVersion", "10.1")
        self.fixture.write_manifest()
        self.assert_code("manifest-binding-mismatch", self.client.check_manifest)

    def test_R05_publication_failure_is_known_before_publication(self):
        error = FileNotFoundError("MAX_PATH")
        error.publication_completed = False
        with patch("citavi_bridge_mcp.client.publish_new", side_effect=error):
            r = invoke(self.tools, "bridge_status")
        self.assertEqual(r["control"]["outcome"], "rejected-before-publication")
        self.assertEqual(r["control"]["code"], "request-publication-failed")
        self.assertEqual(len(r["control"]["request_id"]), 32)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_R05_cleanup_failure_after_publication_is_not_claimed_rejection(self):
        from citavi_bridge_mcp.safety import publish_new
        def publish_then_fail(path, data):
            publish_new(path, data)
            error = OSError("synthetic cleanup failure")
            error.publication_completed = True
            raise error
        with patch("citavi_bridge_mcp.client.publish_new", side_effect=publish_then_fail):
            r = invoke(self.tools, "bridge_status")
        self.assertEqual(r["control"]["outcome"], "failed-or-unknown")
        self.assertEqual(len(list(self.fixture.session.glob("*.request.xml"))), 1)

    def test_R08_conflicting_xml_declarations_rejected(self):
        for encoding in ("iso-8859-1", "windows-1252", "utf-16"):
            with self.subTest(encoding=encoding):
                self.assert_code("unsupported-xml-encoding", xml,
                                 ('<?xml version="1.0" encoding="'+encoding+'"?><r>ä</r>').encode("utf-8"))

    def test_R08_utf8_declarations_and_bom_still_match(self):
        for declaration in (b"<?xml version='1.0' encoding='UTF-8'?>", b'<?xml version="1.0"?>'):
            self.assertEqual(xml(b"\xef\xbb\xbf" + declaration + "<r>ä</r>".encode()).text, "ä")

    def test_plan_records_fresh_request_provenance_without_temp_copies(self):
        word, profile = self.fixture.word()
        self.fixture.start()
        r = self.tools.plan_word_chapters(word, profile)
        plan = json.loads(Path(r["data"]["path"]).read_text(encoding="utf-8"))
        self.assertEqual(plan["provenance"]["request_id"], r["control"]["request_id"])
        self.assertEqual(plan["provenance"]["session"], self.fixture.config.session)
        self.assertTrue(Path(plan["provenance"]["snapshot_source"]).is_file())
        self.assertFalse(list(self.fixture.output.glob("word-plan-*")))


class MiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def test_R07_unknown_arguments_are_forbidden_without_dispatch(self):
        from fixtures import Fixture
        with tempfile.TemporaryDirectory() as folder:
            f = Fixture(Path(folder).resolve())
            try:
                async with Client(create_server(f.config)) as client:
                    r = await client.call_tool("get_field", {"reference_id":RID, "field":"Title", "extra":"x"})
                    self.assertTrue(r.is_error)
                    self.assertEqual(r.structured_content["control"]["code"], "unknown-tool-arguments")
                    self.assertFalse(list(f.session.glob("*.request.xml")))
            finally:
                f.close()

    async def test_R02_mcp_preserves_exception_envelope_after_snapshot(self):
        from fixtures import Fixture
        with tempfile.TemporaryDirectory() as folder:
            f = Fixture(Path(folder).resolve())
            f.start()
            word, profile = f.word()
            try:
                with patch("citavi_bridge_mcp.vendor.plan_word_chapters.plan_chapters_bytes", side_effect=EOFError("short")):
                    async with Client(create_server(f.config)) as client:
                        r = await client.call_tool("plan_word_chapters", {"word_path":word,"profile_path":profile})
                        self.assertTrue(r.is_error)
                        self.assertEqual(r.structured_content["control"]["outcome"], "failed-or-unknown")
                        self.assertEqual(r.structured_content["control"]["request_id"], f.requests[-1].get("requestId"))
            finally:
                f.close()


@unittest.skipUnless(shutil.which("uvx") and os.environ.get("UV_TOOL_DIR"), "Optional isolated uvx cache regression")
class CacheTests(unittest.TestCase):
    def test_R03_source_only_change_invalidates_uvx_build_and_hash(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="uv-code-") as folder:
            copy = Path(folder)/"package"
            shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__", ".venv", "*.pyc"))
            command = [shutil.which("uvx"), "--offline", "--from", str(copy), "--python", sys.executable,
                       "citavi-bridge-mcp", "code-info"]
            def loaded():
                r = subprocess.run(command, capture_output=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
                return json.loads(r.stdout)
            before = loaded()
            project_stamp = (copy/"pyproject.toml").stat().st_mtime_ns
            changed = copy/"src/citavi_bridge_mcp/cli.py"
            changed.write_bytes(changed.read_bytes() + b"\n# source-only cache invalidation regression\n")
            after = loaded()
            self.assertEqual((copy/"pyproject.toml").stat().st_mtime_ns, project_stamp)
            self.assertNotEqual(before["modules"]["cli.py"], after["modules"]["cli.py"])
            self.assertEqual(after["modules"]["cli.py"], hashlib.sha256(changed.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
