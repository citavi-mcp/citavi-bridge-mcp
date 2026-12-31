import asyncio
import hashlib
import xml.etree.ElementTree as ET
import os
from pathlib import Path
import sys
import shutil
import tempfile
import unittest

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from citavi_bridge_mcp.server import create_server
from fixtures import Fixture, RID


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-server-test-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve())
        self.addCleanup(self.fixture.close)
        self.fixture.start()

    async def test_desktop_read_toolsets(self):
        for selection, bulk, check in (
            ("core", False, False), ("search", True, False),
            ("analysis", False, True), ("search,analysis", True, True),
            ("all-readonly", True, True),
        ):
            with self.subTest(selection=selection):
                async with Client(create_server(self.fixture.config, toolsets=selection)) as client:
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    self.assertEqual("list_references_full" in names, bulk)
                    self.assertEqual("check_project" in names, check)
                    self.assertNotIn("apply_write_plan", names)

    async def check_contract(self, client):
        listing = await client.list_tools()
        self.assertEqual({t.name for t in listing.tools}, {"bridge_status", "list_references", "get_field",
                                                           "export_snapshot", "plan_word_chapters"})
        for tool in listing.tools:
            self.assertEqual(tool.annotations.read_only_hint, tool.name not in {"export_snapshot", "plan_word_chapters"})
            self.assertFalse(tool.annotations.destructive_hint)
        for tool in listing.tools:
            self.assertFalse(tool.input_schema['additionalProperties'])
            self.assertIsNotNone(tool.output_schema)
        response = await client.call_tool("bridge_status", {})
        self.assertFalse(response.is_error)
        from citavi_bridge_mcp import __version__
        self.assertNotIn('adapter_code', response.structured_content['control'])
        refused = await client.call_tool("get_field", {"reference_id": "x", "field": "Title"})
        compact_ac = refused.structured_content['control']['adapter_code']
        self.assertEqual(compact_ac['version'], __version__)
        self.assertRegex(compact_ac['sha256'], r'^[0-9a-f]{64}$')
        self.assertNotIn('modules', compact_ac)
        self.assertRegex(__version__, r'^[0-9]+\.[0-9]+\.[0-9]+(?:-rc[1-9][0-9]*)?$')
        self.assertEqual(response.structured_content["control"]["outcome"], "success")
        self.assertTrue(response.structured_content["control"]["adapter_read_only"])
        verbose_response = await client.call_tool("bridge_status", {"verbose": True})
        self.assertFalse(verbose_response.is_error)
        expected_root = Path(__file__).resolve().parents[1]/'src/citavi_bridge_mcp'
        expected = {p.relative_to(expected_root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in expected_root.rglob('*.py')}
        self.assertEqual(verbose_response.structured_content['control']['adapter_code']['modules'], expected)
        self.assertEqual(verbose_response.structured_content['control']['adapter_code']['version'], __version__)
        references = await client.call_tool("list_references", {"offset":0,"limit":2})
        self.assertEqual(references.structured_content["data"]["references"][0]["id"], RID)
        self.assertNotIn('adapter_code', references.structured_content['control'])
        field = await client.call_tool("get_field", {"reference_id":RID,"field":"Title"})
        self.assertEqual(field.structured_content["data"]["value"], "a\r\nb\rc")
        self.assertNotIn('adapter_code', field.structured_content['control'])
        export = await client.call_tool("export_snapshot", {"name":"mcp-test"})
        self.assertFalse(export.is_error, export.content)
        self.assertNotIn('adapter_code', export.structured_content['control'])
        self.assertTrue(Path(export.structured_content["data"]["path"]).exists())
        word, profile = self.fixture.word()
        plan = await client.call_tool("plan_word_chapters", {"word_path":word,"profile_path":profile})
        self.assertTrue(plan.structured_content["data"]["ready_for_review"])
        self.assertNotIn('adapter_code', plan.structured_content['control'])
        operations = [c.get("operation") for c in self.fixture.requests]
        self.assertEqual(operations, ["status", "status", "list", "get-field", "snapshot", "snapshot"])

    async def test_official_sdk_in_memory_contract(self):
        async with Client(create_server(self.fixture.config)) as client:
            await self.check_contract(client)

    async def test_real_stdio_subprocess_all_five_tools(self):
        path = self.fixture.save_config()
        params = StdioServerParameters(command=sys.executable,
                    args=["-B", "-m", "citavi_bridge_mcp.cli", "serve", "--config", str(path)],
                    env={"PYTHONDONTWRITEBYTECODE":"1"})
        async with asyncio.timeout(35):
            async with Client(params) as client:
                await self.check_contract(client)

    async def test_invalid_field_stays_rejected_without_dispatch(self):
        async with Client(create_server(self.fixture.config)) as client:
            response = await client.call_tool("get_field", {"reference_id":RID,"field":"GetType"})
            self.assertTrue(response.is_error)
            self.assertEqual(response.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertFalse(self.fixture.requests)

    @unittest.skipUnless(shutil.which("uvx") and os.environ.get("UV_TOOL_DIR"), "Optional uvx packaging smoke; configure an isolated UV_TOOL_DIR")
    async def test_uvx_offline_subprocess_all_five_tools(self):
        path = self.fixture.save_config()
        package = Path(__file__).resolve().parents[1]
        params = StdioServerParameters(command=shutil.which("uvx"), args=["--offline", "--from", str(package),
                 "--python", sys.executable, "citavi-bridge-mcp", "serve", "--config", str(path)],
                 env={k:v for k,v in os.environ.items() if k.startswith("UV_") or k in {"TEMP", "TMP", "PYTHONDONTWRITEBYTECODE"}})
        async with asyncio.timeout(45):
            async with Client(params) as client:
                await self.check_contract(client)

    async def test_bridge_error_sets_mcp_error_flag_and_preserves_evidence(self):
        def error(c):
            r = self.fixture.response(c)
            r.attrib.update(ok="false")
            ET.SubElement(r, "error").text = "untrusted bridge message"
            self.fixture.send(c, r)
        self.fixture.callback = error
        async with Client(create_server(self.fixture.config)) as client:
            response = await client.call_tool("bridge_status", {})
            self.assertTrue(response.is_error)
            self.assertEqual(response.structured_content["control"]["outcome"], "failed-or-unknown")
            self.assertEqual(response.structured_content["data"]["bridge_error"], "untrusted bridge message")

    async def test_boolean_pagination_is_not_coerced_to_integer(self):
        async with Client(create_server(self.fixture.config)) as client:
            response = await client.call_tool("list_references", {"offset":False,"limit":True})
            self.assertTrue(response.is_error)
            self.assertEqual(response.structured_content["control"]["session"], self.fixture.config.session)
            self.assertFalse(self.fixture.requests)

    async def test_rc2_p2_invalid_arguments_and_unexpected_provider_error_preserve_contract(self):
        # 1. Invalid arguments with dynamic provider still emit control.session (None when unbound):
        async with Client(create_server(lambda: (_ for _ in ()).throw(RuntimeError("boom")))) as client:
            bad = await client.call_tool("list_references", {"unknown_arg": 1})
            self.assertTrue(bad.is_error)
            self.assertIn("session", bad.structured_content["control"])
            self.assertIsNone(bad.structured_content["control"]["session"])
            self.assertEqual(bad.structured_content["control"]["code"], "unknown-tool-arguments")
            # 2. Unexpected non-BridgeError from provider returns structured rejection, never raw protocol crash:
            prov_err = await client.call_tool("bridge_status", {})
            self.assertTrue(prov_err.is_error)
            self.assertEqual(prov_err.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertEqual(prov_err.structured_content["control"]["code"], "session-provider-error")
            self.assertIsNone(prov_err.structured_content["control"]["session"])
            self.assertFalse(self.fixture.requests)

    async def test_ap14_ten_parallel_get_field_calls_succeed_with_unique_request_ids(self):
        async with Client(create_server(self.fixture.config)) as client:
            replies = await asyncio.gather(*(
                client.call_tool("get_field", {"reference_id": RID, "field": "Title"})
                for _ in range(10)
            ))
            self.assertEqual(len(replies), 10)
            for rep in replies:
                self.assertFalse(rep.is_error, rep)
                self.assertEqual(rep.structured_content["control"]["outcome"], "success")
                self.assertEqual(rep.structured_content["data"]["value"], "a\r\nb\rc")
            # The answers no longer repeat the request number, the orders sent to the bridge still carry it.
            self.assertEqual(len(self.fixture.requests), 10)
            self.assertEqual(len({order.get("requestId") for order in self.fixture.requests}), 10)

    async def test_ap17_control_hints_are_german_only_under_control_and_never_contain_untrusted_text(self):
        from citavi_bridge_mcp.hints import CONTROL_HINTS, hint_for_code
        from citavi_bridge_mcp.safety import BridgeError

        expected_codes = {
            "pdf-read-disabled",
            "pdf-gate-version-mismatch",
            "no-active-bridge-session",
            "other-session-active",
            "client-lock-unavailable",
            "manifest-binding-mismatch",
            "machine-settings-mismatch",
            "request-timeout",
        }
        self.assertEqual(set(CONTROL_HINTS), expected_codes)
        for code_name in expected_codes:
            def failing_provider(c=code_name):
                raise BridgeError(c)

            async with Client(create_server(failing_provider)) as client:
                reply = await client.call_tool("bridge_status", {})
                self.assertTrue(reply.is_error)
                ctrl = reply.structured_content["control"]
                data = reply.structured_content["data"]
                self.assertEqual(ctrl["code"], code_name)
                self.assertEqual(ctrl["hint"], hint_for_code(code_name))
                self.assertNotIn("hint", data)

        # Untrusted bridge error must NEVER leak into control.hint or anywhere under control:
        marker = "INJECTED_UNTRUSTED_HINT_MARKER_999"

        def untrusted_err(c):
            r = self.fixture.response(c)
            r.attrib.update(ok="false")
            ET.SubElement(r, "error").text = marker
            self.fixture.send(c, r)

        self.fixture.callback = untrusted_err
        async with Client(create_server(self.fixture.config)) as client:
            reply = await client.call_tool("bridge_status", {})
            self.assertTrue(reply.is_error)
            self.assertEqual(reply.structured_content["data"]["bridge_error"], marker)
            self.assertNotIn(marker, str(reply.structured_content["control"]))
            self.assertNotIn("hint", reply.structured_content["data"])

        # Tool descriptions teach Claude the 4 mandatory rules:
        async with Client(create_server(self.fixture.config)) as client:
            listing = await client.list_tools()
            by_name = {t.name: t.description or "" for t in listing.tools}
            self.assertIn("bridge_status", by_name["bridge_status"])
            self.assertIn("list_references", by_name["get_field"])
            self.assertIn("failed-or-unknown", by_name["bridge_status"])
            self.assertIn("nichts aendern", by_name["bridge_status"])


if __name__ == "__main__":
    unittest.main()
