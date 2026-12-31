"""Regression tests closing all 2 P1 and 1 P2 findings from the mcp-0.3.0-rc3 review (mcp-0.3.0-rc4)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from mcp import Client

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bootstrap
from fixtures import activate_fixture, read_claimed
import host_adapter as host
import setup
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from citavi_bridge_mcp.index import build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError, ClientLock
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_transport import ALLOWED_WRITE_MODES, PlanWriteTransport
from fixtures import Fixture


def _alive(_pid):
    return "alive", datetime(2000, 1, 1, tzinfo=timezone.utc)


class Rc4ReviewRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rc4-reg-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # P1-1: LocalTest completely disabled across setup, machine_settings, server, and transport
    # ------------------------------------------------------------------

    def test_p1_1_local_test_write_mode_rejected_everywhere(self):
        self.assertNotIn("LocalTest", ALLOWED_WRITE_MODES)
        self.assertNotIn("LocalTest", setup.SUPPORTED_SETUP_WRITE_MODES)

        conn = self.root / "conn-local-disabled"
        with self.assertRaises(ValueError):
            setup.initialize(conn, "a" + "1" * 32, "CitaviBridgeTest-Local", sys.executable, root=REPO, write_mode="LocalTest")

        # Existing LocalTest machine.json rejected by host.machine_settings AND setup.update
        conn.mkdir(parents=True, exist_ok=True)
        (conn / "Inputs").mkdir(exist_ok=True)
        kit_id = host.kit_identity(REPO)
        legacy_local = {
            "schema": 1,
            "kit_id": kit_id,
            "kit_root": str(REPO),
            "project_name": "CitaviBridgeTest-Local",
            "project_type": "DesktopSQLite",
            "project_path": r"C:\Temp\CitaviBridgeTest-Local.ctv6",
            "read_only": False,
            "write_mode": "LocalTest",
            "bridge_root": str(conn / "bridge-data"),
            "input_roots": [str(conn / "Inputs")],
            "uv_executable": sys.executable,
            "claude_executable": None,
        }
        (conn / "machine.json").write_text(json.dumps(legacy_local), encoding="utf-8")
        with self.assertRaises(BridgeError) as ctx:
            host.machine_settings(conn, kit_id)
        self.assertEqual(ctx.exception.code, "machine-settings-mismatch")

        with self.assertRaises(ValueError):
            setup.update(conn, root=REPO, sync_envs=False)

        # Direct PlanWriteTransport and create_server reject LocalTest with 0 published requests
        fixture = Fixture(self.root / "fx-local", cloud=False)
        self.addCleanup(fixture.close)
        with self.assertRaises(BridgeError) as ctx2:
            create_server(fixture.config, toolsets="write", write_mode="LocalTest")
        self.assertEqual(ctx2.exception.code, "write-mode-not-authorized")

        transport = PlanWriteTransport(fixture.config, write_mode="LocalTest")
        with self.assertRaises(BridgeError) as ctx3:
            transport.prepare_write_plan('<proposal operation="assign-keywords" />')
        self.assertEqual(ctx3.exception.code, "write-mode-not-authorized")
        self.assertEqual(fixture.requests, [])

    # ------------------------------------------------------------------
    # P1-2: Macro window title preserves real mode & project name;
    #       adapter_read_only is consistent across status, offline, errors & write tools
    # ------------------------------------------------------------------

    async def test_p1_2_macro_title_and_adapter_read_only_consistent_in_write_and_readonly_modes(self):
        cloud_id = "c" + "7" * 32
        conn = self.root / "conn-orig"
        machine = setup.initialize(
            conn, cloud_id, "Dissertation Original", sys.executable, root=REPO,
            write_mode="CloudOriginalWrites", confirm_original_writes=True,
        )
        macro_text = (conn / "Citavi-Verbinden.cs").read_text(encoding="utf-8")
        self.assertIn("CloudOriginalWritesEnabled = true", macro_text)
        self.assertNotIn('form.Text="Citavi verbinden - CLOUD READONLY"', macro_text)
        self.assertNotIn('Citavi verbinden - READONLY', macro_text)
        self.assertIn('string baseTitle=string.IsNullOrWhiteSpace(form.Text)?"Citavi-Bruecke":form.Text;', macro_text)
        self.assertIn('form.Text=(ok?"Verbunden":"Fehler")+" - "+baseTitle;', macro_text)

        # Write-capable snippet uses citavi-bridge (not citavi-readonly)
        snippet = json.loads((conn / "claude-code.mcp.json").read_text(encoding="utf-8"))
        self.assertIn("citavi-bridge", snippet["mcpServers"])
        self.assertNotIn("citavi-readonly", snippet["mcpServers"])

        # Readonly setup preserves citavi-readonly for backward compatibility
        conn_ro = self.root / "conn-ro"
        setup.initialize(conn_ro, cloud_id, "Dissertation Original", sys.executable, root=REPO, write_mode="readonly")
        snippet_ro = json.loads((conn_ro / "claude-code.mcp.json").read_text(encoding="utf-8"))
        self.assertIn("citavi-readonly", snippet_ro["mcpServers"])

        # Build offline index for the project
        idx_path = conn / "Index" / "citavi-index.sqlite3"
        build_index_from_snapshot(
            idx_path,
            f'<CitaviExchangeData ConnectionIdentifier="cloud:{cloud_id}"><References><Reference id="11111111-1111-1111-1111-111111111111"><Title>Titel</Title></Reference></References></CitaviExchangeData>'.encode("utf-8"),
            allowed_roots=(idx_path.parent,),
        )

        kit_id = host.kit_identity(REPO)
        # 1) Before session activation: provider error, invalid-arg error, and offline tool ALL report adapter_read_only=False!
        server_unb = host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write,search")
        async with Client(server_unb) as client:
            tool_names = {t.name for t in (await client.list_tools()).tools}
            self.assertIn("apply_write_plan", tool_names)

            no_sess = (await client.call_tool("bridge_status", {})).structured_content["control"]
            self.assertEqual(no_sess["code"], "no-active-bridge-session")
            self.assertIs(no_sess["adapter_read_only"], False)
            self.assertEqual(no_sess["write_mode"], "CloudOriginalWrites")

            bad_arg = (await client.call_tool("list_references", {"bogus": 1})).structured_content["control"]
            self.assertEqual(bad_arg["code"], "unknown-tool-arguments")
            self.assertIs(bad_arg["adapter_read_only"], False)

            off_st = (await client.call_tool("index_status", {})).structured_content["control"]
            self.assertEqual(off_st["outcome"], "success")
            self.assertNotIn("adapter_read_only", off_st)
            self.assertEqual(off_st["write_mode"], "CloudOriginalWrites")

        # 2) With active CloudOriginalWrites session (checkbox unchecked -> bridge_writes_enabled=False,
        #    and checkbox checked -> bridge_writes_enabled=True): adapter_read_only MUST stay False in both!
        token = "a" * 32
        sdir = conn / "bridge-data" / token
        sdir.mkdir(parents=True)
        m = ET.Element(
            "bridge", version="6", attemptProtocol="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
            planProtocol="1", cloudMode="CloudOriginalWrites", state="open",
            session=token, directory=str(sdir),
            projectKey="k1", projectName="Dissertation Original", projectType="DesktopCloud",
            projectPath=f"cloud:{cloud_id}", processId="55555",
            startedUtc=datetime.now(timezone.utc).isoformat(),
        )
        (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
        (conn / "Launches" / f"{token}.xml").write_bytes(
            ET.tostring(ET.Element("launch", session=token, project_key="k1", process_id="55555"), encoding="utf-8")
        )
        activate_fixture(bootstrap, conn, token, "k1", 55555, root=REPO)

        checkbox_state = {"checked": False}
        import threading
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
                        session=token, projectKey="k1", projectPath=f"cloud:{cloud_id}",
                        readScope="cloud-sdk-cache", remoteVerified="false",
                        name="Dissertation Original", type="DesktopCloud", total="1",
                        writes="true" if checkbox_state["checked"] else "false", dirty="false",
                    )
                    (sdir / f"{cmd.attrib['requestId']}.response.xml").write_bytes(ET.tostring(rep, encoding="utf-8"))

        th = threading.Thread(target=responder, daemon=True)
        th.start()
        try:
            async with Client(host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write")) as client:
                c1 = (await client.call_tool("bridge_status", {"verbose": True})).structured_content["control"]
                self.assertEqual(c1["outcome"], "success")
                self.assertIs(c1["adapter_read_only"], False)
                self.assertIs(c1["bridge_writes_enabled"], False)

                checkbox_state["checked"] = True
                c2 = (await client.call_tool("bridge_status", {"verbose": True})).structured_content["control"]
                self.assertEqual(c2["outcome"], "success")
                self.assertIs(c2["adapter_read_only"], False)
                self.assertIs(c2["bridge_writes_enabled"], True)

            # When toolsets does NOT include "write", write tools are not registered -> adapter_read_only=True!
            async with Client(host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="core")) as client_ro:
                c3 = (await client_ro.call_tool("bridge_status", {})).structured_content["control"]
                self.assertIs(c3["adapter_read_only"], True)
        finally:
            stop.set()
            th.join(3)

    # ------------------------------------------------------------------
    # P2-1: Real two-kit offline upgrade rollback restores BOTH Python-Umgebung & Desktop-Python
    # ------------------------------------------------------------------

    @unittest.skipUnless(
        os.environ.get("CITAVI_TEST_UV") and os.environ.get("CITAVI_TEST_UV_CACHE"),
        "Set CITAVI_TEST_UV and CITAVI_TEST_UV_CACHE for real two-kit offline env rollback test",
    )
    def test_p2_1_failed_update_rolls_back_both_python_environments_to_previous_kit(self):
        uv = Path(os.environ["CITAVI_TEST_UV"]).resolve(strict=True)
        cache_src = Path(os.environ["CITAVI_TEST_UV_CACHE"]).resolve(strict=True)

        # Create two distinct valid kits (kit_a and kit_b with different provider module hashes & kit_id)
        from tools.build import regenerate_manifests

        def copy_kit(dest: Path) -> Path:
            dest.mkdir(parents=True)
            for item in ("pyproject.toml", "uv.lock", "host_adapter.py", "bootstrap.py", "setup.py",
                         "macro_addon.cs.in", "README.md", "LICENSE", "NOTICE.md", "PORTABLE.md", ".gitattributes", ".gitignore"):
                shutil.copy2(REPO / item, dest / item)
            for folder in ("src", "docs", "desktop", "bridge"):
                shutil.copytree(REPO / folder, dest / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (dest / "tests").mkdir()
            shutil.copy2(REPO / "tests/test_client.py", dest / "tests/test_client.py")
            regenerate_manifests(dest)
            return dest

        kit_a = copy_kit(self.root / "kit_a")
        kit_b = copy_kit(self.root / "kit_b")
        # Modify a provider module in kit_b so kit_a and kit_b have genuinely distinct loaded_code() & kit_id!
        hints_b = kit_b / "src/citavi_bridge_mcp/hints.py"
        hints_b.write_text(hints_b.read_text(encoding="utf-8") + "\n# kit_b marker\n", encoding="utf-8")
        regenerate_manifests(kit_b)

        id_a = json.loads((kit_a / "kit-files.json").read_text())["kit_id"]
        id_b = json.loads((kit_b / "kit-files.json").read_text())["kit_id"]
        self.assertNotEqual(id_a, id_b)

        conn = self.root / "conn-upgrade"
        shutil.copytree(cache_src, conn / "Cache/uv")

        # Step 1: Initialize with kit_a using REAL offline uv sync into BOTH Python-Umgebung & Desktop-Python
        init_cmd = [
            sys.executable, "-B", "-c",
            "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
            "setup.initialize(Path(sys.argv[1]), 'a' + '2'*32, 'UpgradeTest', Path(sys.argv[2]), root=Path(sys.argv[3]), sync_envs=True, offline=True)",
            str(conn), str(uv), str(kit_a),
        ]
        subprocess.run(init_cmd, cwd=kit_a, check=True)
        before_machine = (conn / "machine.json").read_bytes()
        self.assertEqual(json.loads(before_machine)["kit_id"], id_a)

        def assert_both_envs_match(kit_dir: Path, expected_kit_id: str) -> None:
            for env_name in ("Python-Umgebung", "Desktop-Python"):
                py = conn / env_name / "Scripts" / "python.exe"
                proc = subprocess.run(
                    [str(py), "-B", "-c", "import host_adapter; print(host_adapter.kit_identity())"],
                    cwd=kit_dir, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{env_name} failed for {kit_dir.name}: {proc.stderr or proc.stdout}")
                self.assertEqual(proc.stdout.strip().splitlines()[-1], expected_kit_id)

        assert_both_envs_match(kit_a, id_a)

        # Step 2: Lock Citavi-Verbinden.cs and run REAL offline update to kit_b -> MUST fail AND roll back BOTH venvs!
        with ClientLock(conn / "Citavi-Verbinden.cs", wait_seconds=0):
            upd_fail = subprocess.run(
                [
                    sys.executable, "-B", "-c",
                    "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                    "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=True, offline=True)",
                    str(conn), str(kit_b),
                ],
                cwd=kit_b, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(upd_fail.returncode, 0)

        # Both machine.json AND both Python environments MUST still work with kit_a, with 0 leftover backups/staging!
        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
        assert_both_envs_match(kit_a, id_a)
        self.assertEqual(list(conn.glob("*.rollback-*")), [])
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        self.assertFalse((conn / "setup-transaction.json").exists())

        # Step 3: Unlock and retry update to kit_b -> MUST succeed and both envs now match kit_b!
        subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=True, offline=True)",
                str(conn), str(kit_b),
            ],
            cwd=kit_b, check=True,
        )
        self.assertEqual(json.loads((conn / "machine.json").read_bytes())["kit_id"], id_b)
        assert_both_envs_match(kit_b, id_b)
        self.assertEqual(list(conn.glob("*.rollback-*")), [])
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        self.assertFalse((conn / "setup-transaction.json").exists())


if __name__ == "__main__":
    unittest.main()
