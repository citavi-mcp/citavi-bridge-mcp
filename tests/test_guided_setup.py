"""Tests for Claude-guided zero-copy .mcpb first-run setup and kit upgrades (mcp-0.3.0-rc9)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET

from mcp import Client

import sys
REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bootstrap
from fixtures import activate_fixture, read_claimed
import host_adapter as host
import setup
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from citavi_bridge_mcp.guided_setup import build_setup_server, extract_cloud_id
from citavi_bridge_mcp.safety import BridgeError


def _alive(_pid):
    return "alive", datetime(2000, 1, 1, tzinfo=timezone.utc)


class GuidedSetupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-guided-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_extract_cloud_id_accepts_raw_prefixed_and_citavi_web_url(self):
        cid = "c" + "7" * 32
        self.assertEqual(extract_cloud_id(cid), cid)
        self.assertEqual(extract_cloud_id("cloud:" + cid), cid)
        self.assertEqual(extract_cloud_id(f"https://citaviweb.citavi.com/project/{cid}/references?tab=1"), cid)
        for bad in ("", "short", "123456789012345678901234567890123", "https://citaviweb.citavi.com/project/invalid"):
            with self.assertRaises(BridgeError) as ctx:
                extract_cloud_id(bad)
            self.assertEqual(ctx.exception.code, "invalid-cloud-id")

    def test_resolve_startup_modes_and_hard_fail_guards(self):
        empty = self.root / "empty-conn"
        empty.mkdir()
        # Without allow_setup: missing machine.json still hard-fails (AP-15)
        with self.assertRaises(FileNotFoundError):
            host.resolve_startup(empty, root=REPO, allow_setup=False)

        # With allow_setup=True: empty folder enters needs_initialization
        mode, conn, ident, machine = host.resolve_startup(empty, root=REPO, allow_setup=True)
        self.assertEqual(mode, "needs_initialization")
        self.assertEqual(conn, empty)
        self.assertIsNone(machine)
        self.assertEqual(ident, host.kit_identity(REPO))

        # Corrupt machine.json STILL hard-fails even with allow_setup=True
        bad_dir = self.root / "corrupt-conn"
        bad_dir.mkdir()
        (bad_dir / "machine.json").write_text("{corrupt", encoding="utf-8")
        with self.assertRaises(BridgeError):
            host.resolve_startup(bad_dir, root=REPO, allow_setup=True)

        # Interrupted setup-transaction.json STILL hard-fails even with allow_setup=True
        tx_dir = self.root / "tx-conn"
        tx_dir.mkdir()
        (tx_dir / "setup-transaction.json").write_text(json.dumps({"schema": 1, "state": "in_progress"}), encoding="utf-8")
        with self.assertRaises(BridgeError) as ctx_tx:
            host.resolve_startup(tx_dir, root=REPO, allow_setup=True)
        self.assertEqual(ctx_tx.exception.code, "interrupted-setup-transaction")

        # Legacy LocalTest STILL hard-fails even with allow_setup=True
        loc_dir = self.root / "local-conn"
        loc_dir.mkdir()
        (loc_dir / "machine.json").write_text(json.dumps({
            "schema": 1, "kit_id": "0" * 64, "project_name": "CitaviBridgeTest-L",
            "project_type": "DesktopSQLite", "project_path": r"C:\Temp\x.ctv6",
            "read_only": False, "write_mode": "LocalTest",
        }), encoding="utf-8")
        with self.assertRaises(BridgeError) as ctx_loc:
            host.resolve_startup(loc_dir, root=REPO, allow_setup=True)
        self.assertEqual(ctx_loc.exception.code, "machine-settings-mismatch")

    async def test_guided_first_run_initialize_probe_and_upgrade_end_to_end(self):
        conn = self.root / "fresh-desktop-conn"
        conn.mkdir()
        cid = "c" + "4" * 32
        kit_id = host.kit_identity(REPO)

        srv = build_setup_server(
            conn,
            kit_id,
            root=REPO,
            initial_state="needs_initialization",
            sync_envs=False,
            probe=_alive,
        )
        async with Client(srv) as client:
            tool_names = {t.name for t in (await client.list_tools()).tools}
            self.assertEqual(tool_names, {"setup_status", "setup_initialize", "setup_update", "setup_rebind", "bridge_status",
                                          "list_references", "get_field", "export_snapshot", "plan_word_chapters"})

            st0 = (await client.call_tool("setup_status", {})).structured_content
            self.assertEqual(st0["control"]["setup_state"], "needs_initialization")
            self.assertTrue(st0["control"]["path_length_ok"])
            self.assertEqual([step["done"] for step in st0["data"]["checklist"]], [False, False, True, False])
            self.assertTrue(st0["data"]["next_steps"])

            # bridge_status before setup returns clear setup-required guidance
            bs0 = await client.call_tool("bridge_status", {})
            self.assertTrue(bs0.is_error)
            self.assertEqual(bs0.structured_content["control"]["code"], "setup-required")

            # LocalTest and wrong CloudTestWrites prefix are rejected cleanly
            bad_mode = await client.call_tool("setup_initialize", {
                "cloud_id": cid, "project_name": "CitaviBridgeTest-Demo", "write_mode": "LocalTest",
            })
            self.assertTrue(bad_mode.is_error)
            self.assertEqual(bad_mode.structured_content["control"]["code"], "unsupported-write-mode")

            bad_prefix = await client.call_tool("setup_initialize", {
                "cloud_id": cid, "project_name": "WrongName", "write_mode": "CloudTestWrites",
            })
            self.assertTrue(bad_prefix.is_error)
            self.assertFalse((conn / "machine.json").exists())

            # Initialize via Citavi Web URL directly in place (no manual file copying!)
            init_res = await client.call_tool("setup_initialize", {
                "cloud_id": f"https://citaviweb.citavi.com/project/{cid}",
                "project_name": "CitaviBridgeTest-Guided",
                "write_mode": "CloudTestWrites",
            })
            self.assertFalse(init_res.is_error, init_res.content)
            sc = init_res.structured_content
            self.assertEqual(sc["control"]["setup_state"], "ready")
            steps = " ".join(sc["data"]["next_steps"])
            for term in ("Alle Werkzeuge", "search,analysis", "check_project", "list_references_full",
                         "Add-on-ZIP", r"CloudTestWrites\CitaviBridge-Makro.cs", "Citavi-Verbinden.cs", "Verbunden", "PDF-Inhalte"):
                self.assertIn(term, steps)
            macro_path = Path(sc["data"]["macro_path"])
            self.assertTrue(macro_path.is_file())
            self.assertEqual(macro_path, conn / "Citavi-Verbinden.cs")
            self.assertTrue((conn / "machine.json").is_file())

            # Second setup_initialize MUST refuse retargeting
            re_init = await client.call_tool("setup_initialize", {
                "cloud_id": "d" + "5" * 32, "project_name": "OtherProject", "write_mode": "readonly",
            })
            self.assertTrue(re_init.is_error)
            self.assertEqual(re_init.structured_content["control"]["code"], "already-initialized")

            # Start synthetic Citavi bridge session and verify bridge_status succeeds immediately!
            token = "f" * 32
            sdir = conn / "bridge-data" / token
            sdir.mkdir(parents=True)
            m = ET.Element(
                "bridge", version="6", attemptProtocol="1",
                implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
                planProtocol="1", cloudMode="CloudTestWrites", state="open",
                session=token, directory=str(sdir),
                projectKey="k1", projectName="CitaviBridgeTest-Guided", projectType="DesktopCloud",
                projectPath=f"cloud:{cid}", processId="55555",
                startedUtc=datetime.now(timezone.utc).isoformat(),
            )
            (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
            (conn / "Launches" / f"{token}.xml").write_bytes(
                ET.tostring(ET.Element("launch", session=token, project_key="k1", process_id="55555"), encoding="utf-8")
            )
            activate_fixture(bootstrap, conn, token, "k1", 55555, root=REPO)

            stop = threading.Event()
            def responder():
                while not stop.wait(0.01):
                    for req in sdir.glob("*.request.xml"):
                        claimed = req.with_name(req.name.replace(".request.xml", ".claimed.xml"))
                        try:
                            req.rename(claimed)
                        except FileNotFoundError:
                            continue
                        cmd = ET.fromstring(read_claimed(claimed))
                        rep = ET.Element(
                            "result", ok="true", requestId=cmd.attrib["requestId"], attemptId=cmd.attrib["attemptId"],
                            session=token, projectKey="k1", projectPath=f"cloud:{cid}",
                            readScope="cloud-sdk-cache", remoteVerified="false",
                            name="CitaviBridgeTest-Guided", type="DesktopCloud", total="3",
                            writes="false", dirty="false",
                        )
                        (sdir / f"{cmd.attrib['requestId']}.response.xml").write_bytes(ET.tostring(rep, encoding="utf-8"))

            th = threading.Thread(target=responder, daemon=True)
            th.start()
            try:
                bs_ok = await client.call_tool("bridge_status", {"verbose": True})
                self.assertFalse(bs_ok.is_error, bs_ok.content)
                self.assertEqual(bs_ok.structured_content["control"]["outcome"], "success")
                self.assertFalse(bs_ok.structured_content["control"]["reload_recommended"])
                done = (await client.call_tool("setup_status", {"verbose": True})).structured_content["data"]["checklist"]
                self.assertEqual([step["done"] for step in done], [True] * 4)
                self.assertNotIn("checklist", (await client.call_tool("setup_status", {})).structured_content["data"])
                guide = conn / "KURZANLEITUNG.md"
                self.assertIn("Ganze Sitzung", guide.read_text(encoding="utf-8-sig"))
                guide.write_text("Meine Notizen", encoding="utf-8")
            finally:
                stop.set()
                th.join(3)

        # A new process: resolve_startup enters normal 'ready' mode!
        mode_ready, _, _, m_ready = host.resolve_startup(conn, root=REPO, allow_setup=True)
        self.assertEqual(mode_ready, "ready")
        self.assertEqual(m_ready["project_name"], "CitaviBridgeTest-Guided")

        # Guided upgrade: simulate older kit_id in machine.json (after closing previous bridge manifest)
        m.set("state", "closed")
        (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
        m_old = dict(m_ready)
        self.assertTrue(m_old.pop("kit_version"))
        m_old["kit_id"] = "0" * 64
        (conn / "machine.json").write_text(json.dumps(m_old), encoding="utf-8")

        mode_upd, _, _, stale_m = host.resolve_startup(conn, root=REPO, allow_setup=True)
        self.assertEqual(mode_upd, "update_required")
        self.assertEqual(stale_m["project_name"], "CitaviBridgeTest-Guided")

        srv_upd = build_setup_server(
            conn, kit_id, root=REPO, initial_state="update_required",
            existing_machine=stale_m, sync_envs=False, probe=_alive,
        )
        async with Client(srv_upd) as client_upd:
            info = (await client_upd.call_tool("setup_status", {})).structured_content
            self.assertIn("Verbindung " + m_ready["kit_version"], " ".join(info["data"]["next_steps"]))
            upd_res = await client_upd.call_tool("setup_update", {})
            self.assertEqual([step["step"] for step in upd_res.structured_content["data"]["checklist"]],
                             ["Citavi-Projekt gefunden", "Erster Lesetest bestanden"])
            self.assertEqual(guide.read_text(encoding="utf-8"), "Meine Notizen")
            self.assertFalse(upd_res.is_error, upd_res.content)
            self.assertEqual(upd_res.structured_content["control"]["setup_state"], "ready")
            self.assertIn("Alle Werkzeuge", " ".join(upd_res.structured_content["data"]["next_steps"]))
        self.assertEqual(json.loads((conn / "machine.json").read_text())["kit_id"], kit_id)
        self.assertEqual(json.loads((conn / "machine.json").read_text())["cloud_id"], cid)

    async def test_stdio_handshake_accepts_initialize_after_2026_discover_probe(self):
        """Regression for Claude Desktop 18 LocalMcpServerManager (Cowork/Code shared-pool):
        a pipelined 2026-07-28 server/discover probe (using the real SDK header key
        io.modelcontextprotocol/protocolVersion) followed by initialize on an open
        stdio pipe must never lock the server into modern-only mode or reject initialize.
        EOF shutdown is verified separately after all responses are received."""
        import asyncio
        import os

        conn = self.root / "EmptyProbe"
        conn.mkdir()
        env = {
            **os.environ,
            "CITAVI_MCP_ALLOW_SETUP": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "PYTHONPATH": str(REPO / "src"),
        }
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            str(REPO / "host_adapter.py"),
            "--connection-dir",
            str(conn),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        try:
            probe = {
                "jsonrpc": "2.0",
                "id": "server-discover-probe-1",
                "method": "server/discover",
                "params": {
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                        "io.modelcontextprotocol/clientInfo": {"name": "local-agent-mode-test", "version": "1.0.0"},
                    }
                },
            }
            init_req = {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "local-agent-mode-test", "version": "1.0.0"},
                },
            }
            # Send probe + initialize while keeping stdin OPEN
            proc.stdin.write((json.dumps(probe) + "\n" + json.dumps(init_req) + "\n").encode("utf-8"))
            await proc.stdin.drain()

            by_id: dict = {}
            async with asyncio.timeout(20):
                while "server-discover-probe-1" not in by_id or 0 not in by_id:
                    raw_line = await proc.stdout.readline()
                    self.assertTrue(raw_line, "server closed stdout before replying to probe+initialize")
                    line = raw_line.decode("utf-8").strip()
                    if line:
                        msg = json.loads(line)
                        by_id[msg.get("id")] = msg

            self.assertIn("error", by_id["server-discover-probe-1"])
            self.assertEqual(by_id["server-discover-probe-1"]["error"]["code"], -32601)
            self.assertIn("result", by_id[0], f"initialize rejected: {by_id[0]}")
            self.assertEqual(by_id[0]["result"]["protocolVersion"], "2025-11-25")

            # Now send initialized + tools/list while stdin remains OPEN
            notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            tools_req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            proc.stdin.write((json.dumps(notif) + "\n" + json.dumps(tools_req) + "\n").encode("utf-8"))
            await proc.stdin.drain()

            async with asyncio.timeout(20):
                while 1 not in by_id:
                    raw_line = await proc.stdout.readline()
                    self.assertTrue(raw_line, "server closed stdout before replying to tools/list")
                    line = raw_line.decode("utf-8").strip()
                    if line:
                        msg = json.loads(line)
                        by_id[msg.get("id")] = msg

            tool_names = {t["name"] for t in by_id[1]["result"]["tools"]}
            self.assertEqual(tool_names, {"setup_status", "setup_initialize", "setup_update", "setup_rebind", "bridge_status",
                                          "list_references", "get_field", "export_snapshot", "plan_word_chapters"})

            # Separate clean EOF shutdown check after all responses have been received
            proc.stdin.close()
            async with asyncio.timeout(10):
                rc = await proc.wait()
            self.assertEqual(rc, 0)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


if __name__ == "__main__":
    unittest.main()
