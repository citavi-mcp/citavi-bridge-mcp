"""Exercise local identity and the setup/read/write boundary with synthetic files only."""
from dataclasses import replace
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from mcp import Client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import host_adapter
import setup
from citavi_bridge_mcp.safety import BridgeError, local_project
from citavi_bridge_mcp.guided_setup import build_setup_server
from citavi_bridge_mcp.write_transport import PlanWriteTransport
from fixtures import Fixture, read_claimed
from citavi_bridge_mcp.hints import hint_for_code
from tools import update_stable


@unittest.skipUnless(os.name == "nt", "Windows Citavi installation")
class LocalModes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="v11")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.project = self.base / "literatur" / "Bücher.ctv6"
        self.project.parent.mkdir()
        self.project.write_bytes(b"synthetic path only")
        self.connection = self.base / "connection"
        self.connection.mkdir()

    def select(self, local=True):
        node = ET.Element("citaviSelection", name="Werk & Band",
                          type="DesktopSQLite" if local else "DesktopCloud",
                          target=str(self.project) if local else "a" * 32)
        selection = self.connection / "Citavi-Projekt.xml"
        selection.write_bytes(ET.tostring(node, encoding="utf-8"))
        return selection

    async def test_selection_guided_and_update(self):
        self.select()
        kit = host_adapter.kit_identity(ROOT)
        server = build_setup_server(self.connection, kit, root=ROOT, initial_state="needs_initialization", sync_envs=False)
        async with Client(server) as client:
            bad = await client.call_tool("setup_initialize", {"use_selection": True, "write_mode": "LocalWrites"})
            self.assertTrue(bad.is_error)
            out = await client.call_tool("setup_initialize", {"use_selection": True})
            self.assertFalse(out.is_error, out.structured_content)
            steps = " ".join(out.structured_content["data"]["next_steps"])
            for text in ("genau einen Startweg", "Extras → Citavi Bridge verbinden", "Makro-ZIP",
                         r"LocalReadOnly\CitaviBridge-Makro.cs", "Agenteninstallation", "Citavi-Verbinden.cs",
                         "machine.json", "Verbunden", "PDF-Inhalte"):
                self.assertIn(text, steps)
            self.assertNotIn("LocalWrites", steps)
        self.assert_binding("LocalReadOnly")

    def assert_binding(self, mode):
        identity = host_adapter.kit_identity(ROOT)
        old = host_adapter.machine_settings(self.connection, identity)
        self.assertEqual(old["write_mode"], mode)
        self.assertEqual(old["read_only"], mode == "LocalReadOnly")
        self.assertNotIn("cloud_id", old)
        self.assertEqual(old["project_type"], "DesktopSQLite")
        self.assertTrue(host_adapter.machine_project_matcher(old)(str(self.project)))
        self.assertFalse(host_adapter.machine_project_matcher(old)("cloud:" + "a"*32))
        self.assertIn('LocalMode = @"' + mode + '"', (self.connection / "Citavi-Verbinden.cs").read_text("utf-8-sig"))
        setup.update(self.connection, root=ROOT, sync_envs=False)
        self.assertEqual(host_adapter.machine_settings(self.connection, identity), old)
        for forged in [dict(write_mode="LocalTest"), dict(project_type="DesktopCloud"), dict(cloud_id="a"*32),
                       dict(write_mode="CloudOriginalWrites"), dict(read_only=not old["read_only"])]:
            with self.assertRaises(BridgeError):
                host_adapter._parse_and_validate_machine(self.connection, identity, json.dumps(dict(old, **forged)).encode())
        self.assertEqual(self.project.read_bytes(), b"synthetic path only")

    async def test_writes_require_confirmation(self):
        args = (self.connection, str(self.project), "Bücher", Path(sys.executable))
        with self.assertRaises(ValueError):
            setup.initialize(*args, root=ROOT, sync_envs=False, write_mode="LocalWrites")
        self.assertFalse((self.connection / "machine.json").exists())
        setup.initialize(*args, root=ROOT, sync_envs=False, write_mode="LocalWrites", confirm_local_writes=True)
        self.assert_binding("LocalWrites")
        with self.assertRaises(ValueError):
            setup.rebind(self.connection, "a"*32, "Cloud", root=ROOT, sync_envs=False)

    def test_launch_hint_fits_control_limit(self):
        for name in ("Bücher & Gesetze", "Ö" * 512):
            hint = hint_for_code("no-active-bridge-session", configured_project_name=name)
            self.assertLessEqual(len(hint), 512)
            self.assertIn(name[:16], hint)
            for route in ("Add-on", "CitaviBridge-Makro.cs", "Citavi-Verbinden.cs", "Verbunden"):
                self.assertIn(route, hint)

    def test_responder_reopens_only_transiently_locked_file(self):
        claimed = self.base / "synthetic.claimed.xml"
        with patch.object(Path, "read_bytes", side_effect=[PermissionError(), b"<command/>"]) as opener:
            self.assertEqual(read_claimed(claimed), b"<command/>")
            self.assertEqual(opener.call_count, 2)
        with patch.object(Path, "read_bytes", side_effect=PermissionError()) as opener:
            with self.assertRaises(PermissionError):
                read_claimed(claimed)
            self.assertEqual(opener.call_count, 5)

    def test_invalid_paths(self):
        for path in ["relative.ctv6", str(self.project) + ":x.ctv6", str(self.project.with_suffix(".txt")),
                     str(self.project.parent) + "\\..\\literatur\\Bücher.ctv6",
                     r"\\server\share\test.ctv6", str(self.base / "missing.ctv6")]:
            with self.assertRaises(BridgeError):
                local_project(path)
        with self.assertRaises(BridgeError):
            local_project(str(self.project), self.project.parent / "connection")

    def test_cloud_selection_has_no_permissions(self):
        p = self.select(False)
        self.assertEqual(setup.project_selection(self.connection), ("Werk & Band", "a"*32, "readonly"))
        p.write_bytes(p.read_bytes().replace(b'<citaviSelection ', b'<citaviSelection write_mode="CloudOriginalWrites" '))
        with self.assertRaises(ValueError):
            setup.project_selection(self.connection)

    def test_manifest_is_bound(self):
        fixture = Fixture(self.connection)
        conf = replace(fixture.config, project_path=str(self.project))
        fixture.manifest.attrib.update(projectPath=str(self.project), cloudMode="LocalWrites", planProtocol="1")
        fixture.write_manifest()
        t = PlanWriteTransport(conf, write_mode="LocalWrites")
        t._require_write_authorized()
        t.check_manifest()
        for mode in ["CloudTestWrites", "CloudOriginalWrites", "LocalTest", "readonly", "LocalReadOnly"]:
            with self.assertRaises(BridgeError):
                PlanWriteTransport(conf, write_mode=mode)._require_write_authorized()
            fixture.manifest.set("cloudMode", mode)
            fixture.write_manifest()
            with self.assertRaises(BridgeError):
                t.check_manifest()
        self.assertEqual(fixture.requests, [])

    def test_update_rejects_preview_and_moving_target(self):
        data = dict(draft=False, prerelease=False, tag_name="v0.12.0")
        for row in [dict(draft=True), dict(prerelease=True), dict(tag_name="v1.1.0/other")]:
            with patch.object(update_stable, "run", return_value=json.dumps({**data, **row})):
                with self.assertRaises(ValueError):
                    update_stable.latest()
        with patch.object(update_stable, "run", side_effect=["", "e"*40]):
            with self.assertRaises(ValueError):
                update_stable.stage(self.base, "v0.12.0", "f"*40)

    def test_client_merge_retains_choices(self):
        path = self.base / "desktop.json"
        new = self.base / "new"
        entry = setup.client_entry(self.connection, ROOT, Path(sys.executable))
        config = {"mcpServers": {"citavi-bridge": entry}}
        (self.connection / "claude-desktop.fragment.json").write_text(json.dumps(config))
        config["mcpServers"]["other"] = {"command": "existing"}
        config["preferences"] = {"theme": "dark"}
        entry["env"]["CITAVI_MCP_TOOLSETS"] = "all-readonly,write"
        path.write_bytes(json.dumps(config).encode())
        before, after = update_stable.desktop_patch(path, self.connection, ROOT, new)
        self.assertEqual(before, path.read_bytes())
        output = json.loads(after)
        self.assertEqual(output["preferences"], config["preferences"])
        self.assertEqual(output["mcpServers"]["other"], config["mcpServers"]["other"])
        self.assertEqual(output["mcpServers"]["citavi-bridge"]["env"], entry["env"])
        self.assertIn(str(new / "host_adapter.py"), output["mcpServers"]["citavi-bridge"]["args"])
        with self.assertRaises(ValueError):
            update_stable.desktop_patch(path, self.connection, new, ROOT)
