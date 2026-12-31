"""Regression and acceptance tests for RC18:
- Correctable project binding (setup_status in operational mode, setup_rebind with machine.json backup & live reload)
- Citavi Web URL cloud_id normalization (/projects/<id>, stripping #/p/references/<uuid> and Bidi controls)
- project-cloud-id-mismatch detection via bridge_status without exposing untrusted names in control.hint
- Optional open-session pre-check in setup_initialize
- Read-only compare_write_state tool and richer safety status in bridge_status
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from mcp import Client

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

import bootstrap
from fixtures import activate_fixture, read_claimed
import host_adapter as host
import setup
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION, BRIDGE_RELEASE
from citavi_bridge_mcp.guided_setup import build_setup_server
from citavi_bridge_mcp.safety import BridgeError, extract_cloud_id
from citavi_bridge_mcp.server import create_server
from fixtures import Fixture

WRONG_CID = "a" + "1" * 34
RIGHT_CID = "r" + "9" * 44
OTHER_CID = "b" + "2" * 34


def _alive(_pid):
    return ("alive", datetime.now(timezone.utc) - timedelta(seconds=60))


def _dead(_pid):
    return ("dead", None)


class CloudIdNormalizationTests(unittest.TestCase):
    def test_extract_cloud_id_handles_projects_url_fragment_query_and_bidi(self):
        ref_uuid = "62ead595-d4f8-45be-9592-28b729d797d3"
        self.assertEqual(
            extract_cloud_id(f"https://citaviweb.citavi.com/projects/{RIGHT_CID}#/p/references/{ref_uuid}"),
            RIGHT_CID,
        )
        self.assertEqual(
            extract_cloud_id(f"https://citaviweb.citavi.com/projects/{RIGHT_CID}?tab=1#/p/references/{ref_uuid}"),
            RIGHT_CID,
        )
        self.assertEqual(
            extract_cloud_id(f"\u2066https://citaviweb.citavi.com/projects/{RIGHT_CID}#/p/references/{ref_uuid}\u2069"),
            RIGHT_CID,
        )
        self.assertEqual(extract_cloud_id(f"\u2068cloud:{RIGHT_CID}\u2069"), RIGHT_CID)

    def test_extract_cloud_id_rejects_invalid_and_ambiguous_inputs(self):
        for bad in (
            "",
            "   ",
            "https://citaviweb.citavi.com/projects/SHORT",
            f"https://citaviweb.citavi.com/projects/SHORT/other/{RIGHT_CID}",
            f"https://citaviweb.citavi.com/projects/{WRONG_CID}/projects/{RIGHT_CID}",
            f"https://citaviweb.citavi.com/a/{WRONG_CID}/b/{RIGHT_CID}",
            "https://[::1:bad-port/projects/" + RIGHT_CID,
            RIGHT_CID[:5] + "\u2066" + RIGHT_CID[5:],
            RIGHT_CID[:5] + "\u061c" + RIGHT_CID[5:],
            "12345678901234567890123456789012",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(BridgeError) as ctx:
                    extract_cloud_id(bad)
                self.assertEqual(ctx.exception.code, "invalid-cloud-id")


class OperationalRebindAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-rc18-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.conn = self.base / "conn"
        self.uv = self.base / "uv.exe"
        self.uv.write_bytes(b"fake-uv")
        self.kit_id = host.kit_identity(REPO)

    def _activate_cloud_session(self, conn: Path, cloud_id: str, project_name: str, token: str, *, pid: int = 44444, write_mode: str = "CloudTestWrites"):
        sdir = conn / "bridge-data" / token
        sdir.mkdir(parents=True, exist_ok=True)
        started = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        m = ET.Element(
            "bridge",
            version="6",
            attemptProtocol="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
            bridgeVersion=BRIDGE_RELEASE,
            planProtocol="1",
            cloudMode="CloudReadOnly" if write_mode == "readonly" else write_mode,
            session=token,
            directory=str(sdir),
            projectKey=cloud_id,
            projectName=project_name,
            projectType="DesktopCloud",
            projectPath=f"cloud:{cloud_id}",
            total="55",
            processId=str(pid),
            startedUtc=started,
            state="open",
        )
        m_bytes = ET.tostring(m, encoding="utf-8", xml_declaration=True)
        (sdir / "manifest.xml").write_bytes(m_bytes)
        (conn / "bridge-data" / "testproject-session.xml").write_bytes(m_bytes)
        launch = ET.Element("launch", session=token, project_key=cloud_id, process_id=str(pid))
        (conn / "Launches" / f"{token}.xml").write_bytes(ET.tostring(launch, encoding="utf-8", xml_declaration=True))
        activate_fixture(bootstrap, conn, token, cloud_id, pid, root=REPO)
        return sdir

    compare_kind = "cloud-revision-only"

    async def test_acceptance_wrong_cloud_id_detected_and_rebound_without_reload(self):
        # 1. Initialize connection with WRONG cloud_id
        machine = setup.initialize(
            self.conn,
            WRONG_CID,
            "CitaviBridgeTest-C5-Matrix",
            self.uv,
            root=REPO,
            write_mode="CloudTestWrites",
        )

        # 2. Macro runs against open Citavi project with RIGHT_CID and writes last-startup-rejection.xml
        rej = ET.Element(
            "startupRejection",
            schema="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
            recordedUtc=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            processId="9876",
            configuredProjectName="CitaviBridgeTest-C5-Matrix",
            configuredProjectType="DesktopCloud",
            configuredCloudId=WRONG_CID,
            observedProjectName="CitaviBridgeTest-C5-Matrix [UNTRUSTED]",
            observedProjectType="DesktopCloud",
            observedCloudId=RIGHT_CID,
            reason="cloud-id-mismatch",
        )
        (self.conn / "bridge-data" / "last-startup-rejection.xml").write_bytes(
            ET.tostring(rej, encoding="utf-8", xml_declaration=True)
        )

        # Start ONE operational MCP server (never reloaded during the entire acceptance flow!)
        server = host.build_server(
            self.conn,
            self.kit_id,
            machine,
            root=REPO,
            probe=_alive,
            toolsets="all-readonly,write",
        )
        async with Client(server) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertIn("setup_status", names)
            self.assertIn("setup_rebind", names)
            self.assertIn("compare_write_state", names)

            # 3. setup_status works in operational mode and reports project_name, cloud_id, write_mode
            st = (await client.call_tool("setup_status", {})).structured_content
            self.assertEqual((st["control"]["outcome"], st["control"]["setup_state"]), ("success", "ready"))
            self.assertEqual(st["data"]["project_name"], "CitaviBridgeTest-C5-Matrix")
            self.assertEqual(st["data"]["cloud_id"], WRONG_CID)
            self.assertEqual(st["data"]["write_mode"], "CloudTestWrites")
            # Only verbose names the trace values and the checksum of every module.
            self.assertIn("write_mode", st["control"])
            self.assertFalse({"session", "adapter_code"} & set(st["control"]))
            full = (await client.call_tool("setup_status", {"verbose": True})).structured_content
            self.assertIn("session", full["control"])
            self.assertIs(full["control"]["setup_mode"], False)
            self.assertIn("server.py", full["control"]["adapter_code"]["modules"])

            # 4. bridge_status detects project-cloud-id-mismatch with BOTH IDs + setup_rebind hint (untrusted name kept in data only)
            bs_err = await client.call_tool("bridge_status", {})
            self.assertTrue(bs_err.is_error)
            ctrl = bs_err.structured_content["control"]
            data = bs_err.structured_content["data"]
            self.assertEqual(ctrl["code"], "project-cloud-id-mismatch")
            self.assertEqual(ctrl["configured_cloud_id"], WRONG_CID)
            self.assertEqual(ctrl["observed_cloud_id"], RIGHT_CID)
            self.assertIn("setup_rebind", ctrl["hint"])
            self.assertIn(WRONG_CID, ctrl["hint"])
            self.assertIn(RIGHT_CID, ctrl["hint"])
            self.assertNotIn("[UNTRUSTED]", ctrl["hint"])
            self.assertEqual(data["observed_project_name"], "CitaviBridgeTest-C5-Matrix [UNTRUSTED]")

            # 5. Guardrail: switching to CloudOriginalWrites without confirm_original_writes=True is rejected
            orig_denied = await client.call_tool("setup_rebind", {
                "cloud_id": RIGHT_CID,
                "project_name": "Dissertation",
                "write_mode": "CloudOriginalWrites",
            })
            self.assertTrue(orig_denied.is_error)
            self.assertEqual(orig_denied.structured_content["control"]["code"], "original-writes-confirmation-required")
            self.assertEqual(json.loads((self.conn / "machine.json").read_text(encoding="utf-8"))["cloud_id"], WRONG_CID)

            # 6. Correct binding via setup_rebind with full Citavi Web URL + fragment + Bidi controls
            web_url = f"\u2066https://citaviweb.citavi.com/projects/{RIGHT_CID}#/p/references/62ead595-d4f8-45be-9592-28b729d797d3\u2069"
            reb = await client.call_tool("setup_rebind", {
                "cloud_id": web_url,
                "project_name": "\u2068CitaviBridgeTest-C5-Matrix\u2069",
            })
            self.assertFalse(reb.is_error, reb.content)
            rc = reb.structured_content["control"]
            rd = reb.structured_content["data"]
            self.assertEqual(rc["outcome"], "success")
            self.assertIs(rc["reload_required"], False)
            self.assertEqual(rd["cloud_id"], RIGHT_CID)
            self.assertEqual(rd["normalized_cloud_id"], RIGHT_CID)
            self.assertIs(rd["input_was_normalized"], True)
            self.assertEqual(rd["previous_binding"]["cloud_id"], WRONG_CID)
            self.assertTrue(Path(rd["backup_machine_path"]).is_file())
            self.assertFalse((self.conn / "bridge-data" / "last-startup-rejection.xml").exists())
            self.assertIn(RIGHT_CID, (self.conn / "Citavi-Verbinden.cs").read_text(encoding="utf-8"))

            # 7. setup_status immediately reflects the rebound ID without reloading
            st2 = (await client.call_tool("setup_status", {})).structured_content
            self.assertEqual(st2["data"]["cloud_id"], RIGHT_CID)

            # 8. Start Citavi bridge session for RIGHT_CID and call bridge_status on the SAME server (NO reload!)
            token = "a" * 32
            sdir = self._activate_cloud_session(self.conn, RIGHT_CID, "CitaviBridgeTest-C5-Matrix", token)

            # Respond to status & compare-write-state in background thread
            import threading

            def _responder():
                handled = set()
                deadline = datetime.now(timezone.utc) + timedelta(seconds=10)
                while datetime.now(timezone.utc) < deadline and len(handled) < 2:
                    for req in sdir.glob("*.request.xml"):
                        rid = req.name[:-len(".request.xml")]
                        if rid in handled:
                            continue
                        claimed = sdir / f"{rid}.claimed.xml"
                        try:
                            req.rename(claimed)
                        except OSError:
                            continue
                        cmd = ET.fromstring(read_claimed(claimed))
                        op = cmd.attrib["operation"]
                        res = ET.Element(
                            "result",
                            ok="true",
                            requestId=rid,
                            attemptId=cmd.attrib["attemptId"],
                            session=token,
                            projectKey=RIGHT_CID,
                            projectPath=f"cloud:{RIGHT_CID}",
                            readScope="cloud-sdk-cache",
                            remoteVerified="false",
                        )
                        if op == "status":
                            res.set("name", "CitaviBridgeTest-C5-Matrix")
                            res.set("type", "DesktopCloud")
                            res.set("total", "55")
                            res.set("writes", "False")
                            res.set("dirty", "False")
                            res.set("permanentSaveBlocked", "false")
                            res.set("comparisonRequired", "true")
                            res.set("initialPlanBinding", "false")
                            res.set("safetyPlanId", "f1d987f0c20f4a52ba9f7e340d391dd6")
                            ET.SubElement(
                                res,
                                "cloudReadiness",
                                writeAllowed="False",
                                writeCheckbox="False",
                                writeBlockReason="cloud-safety-comparison-required",
                            )
                        elif op == "compare-write-state":
                            snap = sdir / f"{rid}.snapshot.xml"
                            snap.write_bytes(b"<CitaviExchangeData/>")
                            res.set("file", str(snap))
                            res.set("state", "stored-plan-checkpoint-matched")
                            res.set("comparisonKind", self.compare_kind)
                            res.set("permanentSaveBlocked", "false")
                            res.set("comparisonRequired", "false")
                            res.set("safetyPlanId", "f1d987f0c20f4a52ba9f7e340d391dd6")
                        (sdir / f"{rid}.response.xml").write_bytes(ET.tostring(res, encoding="utf-8", xml_declaration=True))
                        handled.add(rid)
                    import time
                    time.sleep(0.02)

            t = threading.Thread(target=_responder, daemon=True)
            t.start()
            try:
                bs_ok = await client.call_tool("bridge_status", {})
                self.assertFalse(bs_ok.is_error, bs_ok.content)
                self.assertEqual(bs_ok.structured_content["data"]["cloud_id"], RIGHT_CID)
                self.assertIs(bs_ok.structured_content["control"]["comparison_required"], True)
                self.assertEqual(bs_ok.structured_content["control"]["write_block_reason"], "cloud-safety-comparison-required")
                self.assertIn("compare_write_state", bs_ok.structured_content["control"]["hint"])

                cmp_ok = await client.call_tool("compare_write_state", {})
                self.assertFalse(cmp_ok.is_error, cmp_ok.content)
                self.assertIs(cmp_ok.structured_content["control"]["project_mutated"], False)
                self.assertIs(cmp_ok.structured_content["control"]["comparison_required"], False)
                self.assertEqual(cmp_ok.structured_content["control"]["comparison_kind"], self.compare_kind)
                self.assertEqual(cmp_ok.structured_content["data"]["state"], "stored-plan-checkpoint-matched")
            finally:
                t.join(timeout=5)

    async def test_compare_accepts_local_cache_only(self):
        self.compare_kind = "local-cache-only"
        await self.test_acceptance_wrong_cloud_id_detected_and_rebound_without_reload()

    async def test_setup_initialize_precheck_detects_open_session_cloud_id_mismatch(self):
        conn = self.base / "precheck-conn"
        (conn / "bridge-data").mkdir(parents=True)
        started = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        m = ET.Element(
            "bridge",
            version="6",
            attemptProtocol="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
            session="b" * 32,
            directory=str(conn / "bridge-data" / ("b" * 32)),
            projectKey=RIGHT_CID,
            projectName="CitaviBridgeTest-Live",
            projectType="DesktopCloud",
            projectPath=f"cloud:{RIGHT_CID}",
            processId="22222",
            startedUtc=started,
            state="open",
        )
        (conn / "bridge-data" / "testproject-session.xml").write_bytes(ET.tostring(m, encoding="utf-8", xml_declaration=True))
        srv = build_setup_server(
            conn,
            self.kit_id,
            root=REPO,
            initial_state="needs_initialization",
            sync_envs=False,
            probe=_alive,
        )
        async with Client(srv) as client:
            res = await client.call_tool("setup_initialize", {
                "cloud_id": WRONG_CID,
                "project_name": "CitaviBridgeTest-Live",
                "write_mode": "readonly",
            })
            self.assertTrue(res.is_error)
            self.assertEqual(res.structured_content["control"]["code"], "project-cloud-id-mismatch")
            self.assertEqual(res.structured_content["control"]["configured_cloud_id"], WRONG_CID)
            self.assertEqual(res.structured_content["control"]["observed_cloud_id"], RIGHT_CID)
            self.assertFalse((conn / "machine.json").exists())

    async def test_codex_p1_and_p2_regressions(self):
        from citavi_bridge_mcp.index import build_index_from_snapshot
        from citavi_bridge_mcp.safety import ClientLock

        # P1-2: CloudOriginalWrites confirmation does NOT transfer to another project
        conn_orig = self.base / "orig-rebind"
        setup.initialize(conn_orig, WRONG_CID, "Original A", self.uv, root=REPO, write_mode="CloudOriginalWrites",
                         confirm_original_writes=True)
        with self.assertRaises(BridgeError) as ctx_orig:
            setup.rebind(conn_orig, RIGHT_CID, "Original B", root=REPO)
        self.assertEqual(ctx_orig.exception.code, "original-writes-confirmation-required")
        res_ok = setup.rebind(conn_orig, RIGHT_CID, "Original B", confirm_original_writes=True, root=REPO)
        self.assertEqual(res_ok["machine"]["cloud_id"], RIGHT_CID)
        self.assertNotIn("Original B", res_ok["instruction"])

        # P1-3: Holding Citavi's testproject.lock blocks rebind cleanly before mutating machine.json
        with ClientLock(conn_orig / "bridge-data" / "testproject.lock", wait_seconds=0.0):
            with self.assertRaises(ValueError):
                setup.rebind(conn_orig, OTHER_CID, "Original C", confirm_original_writes=True, root=REPO)
        self.assertEqual(json.loads((conn_orig / "machine.json").read_text(encoding="utf-8"))["cloud_id"], RIGHT_CID)

        # P2-7 & P2-6: Oversized project name and embedded Bidi control rejected before writing
        with self.assertRaises(ValueError):
            setup.rebind(conn_orig, OTHER_CID, "X" * 600, confirm_original_writes=True, root=REPO)
        with self.assertRaises(ValueError):
            setup.rebind(conn_orig, OTHER_CID, "Bad\u2066Name", confirm_original_writes=True, root=REPO)

        # P1-1 & P1-6 & P2-4: Dynamic mode transitions, write-path error allowlist, non-readonly compare annotation
        conn_dyn = self.base / "dyn-modes"
        m_test = setup.initialize(conn_dyn, WRONG_CID, "CitaviBridgeTest-Dyn", self.uv, root=REPO, write_mode="CloudTestWrites")
        rej = ET.Element(
            "startupRejection",
            schema="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION,
            recordedUtc=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            processId="9876",
            configuredProjectName="CitaviBridgeTest-Dyn",
            configuredProjectType="DesktopCloud",
            configuredCloudId=WRONG_CID,
            observedProjectName="Injected Untrusted Name",
            observedProjectType="DesktopCloud",
            observedCloudId=RIGHT_CID,
            reason="cloud-id-mismatch",
        )
        (conn_dyn / "bridge-data" / "last-startup-rejection.xml").write_bytes(
            ET.tostring(rej, encoding="utf-8", xml_declaration=True)
        )
        srv_w = host.build_server(conn_dyn, self.kit_id, m_test, root=REPO, probe=_alive, toolsets="all-readonly,write")
        async with Client(srv_w) as client:
            # P2-4: compare_write_state MUST NOT advertise readOnlyHint=True
            tool_map = {t.name: t for t in (await client.list_tools()).tools}
            self.assertFalse(tool_map["compare_write_state"].annotations.read_only_hint)

            # P1-6: Calling compare_write_state during mismatch keeps observed_project_name out of control!
            cw_err = await client.call_tool("compare_write_state", {})
            self.assertTrue(cw_err.is_error)
            self.assertEqual(cw_err.structured_content["control"]["code"], "project-cloud-id-mismatch")
            self.assertNotIn("observed_project_name", cw_err.structured_content["control"])
            self.assertEqual(cw_err.structured_content["data"]["observed_project_name"], "Injected Untrusted Name")

            # P1-1: CloudTestWrites -> CloudOriginalWrites immediately updates control.write_mode everywhere
            r_orig = await client.call_tool("setup_rebind", {
                "cloud_id": RIGHT_CID,
                "project_name": "Original Project",
                "write_mode": "CloudOriginalWrites",
                "confirm_original_writes": True,
            })
            self.assertFalse(r_orig.is_error, r_orig.content)
            self.assertEqual(r_orig.structured_content["control"]["write_mode"], "CloudOriginalWrites")
            self.assertNotIn("Original Project", r_orig.structured_content["control"]["hint"])
            bs_orig = await client.call_tool("bridge_status", {})
            self.assertEqual(bs_orig.structured_content["control"]["write_mode"], "CloudOriginalWrites")

            # P1-1: CloudOriginalWrites -> readonly immediately flips adapter_read_only=True & blocks write calls
            r_ro = await client.call_tool("setup_rebind", {
                "cloud_id": RIGHT_CID,
                "project_name": "Original Project",
                "write_mode": "readonly",
            })
            self.assertFalse(r_ro.is_error, r_ro.content)
            self.assertIs(r_ro.structured_content["control"]["adapter_read_only"], True)
            self.assertIs(r_ro.structured_content["control"]["reload_required"], False)
            cw_blocked = await client.call_tool("compare_write_state", {})
            self.assertTrue(cw_blocked.is_error)
            self.assertEqual(cw_blocked.structured_content["control"]["code"], "write-mode-not-authorized")
            self.assertIs(cw_blocked.structured_content["control"]["adapter_read_only"], True)

        # P1-4: Second running host process detects CLI rebind on disk and rejects stale Project A index
        conn_multi = self.base / "multi-host"
        m_a = setup.initialize(conn_multi, WRONG_CID, "Proj A", self.uv, root=REPO, write_mode="readonly")
        idx_path = conn_multi / "Index" / "citavi-index.sqlite3"
        build_index_from_snapshot(
            idx_path,
            f'<CitaviExchangeData ConnectionIdentifier="cloud:{WRONG_CID}"><References><Reference id="11111111-1111-1111-1111-111111111111"><Title>SecretA</Title></Reference></References></CitaviExchangeData>'.encode("utf-8"),
            allowed_roots=(idx_path.parent,),
        )
        srv_host2 = host.build_server(conn_multi, self.kit_id, m_a, root=REPO, probe=_alive, toolsets="search")
        # External CLI rebinds to RIGHT_CID (and even if index file were restored for A, matcher rejects it)
        setup.rebind(conn_multi, RIGHT_CID, "Proj B", root=REPO)
        build_index_from_snapshot(
            idx_path,
            f'<CitaviExchangeData ConnectionIdentifier="cloud:{WRONG_CID}"><References><Reference id="11111111-1111-1111-1111-111111111111"><Title>SecretA</Title></Reference></References></CitaviExchangeData>'.encode("utf-8"),
            allowed_roots=(idx_path.parent,),
        )
        async with Client(srv_host2) as c2:
            st_idx = await c2.call_tool("index_status", {})
            self.assertTrue(st_idx.is_error)
            self.assertEqual(st_idx.structured_content["control"]["code"], "index-project-mismatch")

        # P2-3: Corrupt/unverifiable testproject-session.xml blocks setup_initialize
        conn_bad = self.base / "bad-precheck"
        (conn_bad / "bridge-data").mkdir(parents=True)
        (conn_bad / "bridge-data" / "testproject-session.xml").write_bytes(b"<not-valid-xml")
        srv_bad = build_setup_server(conn_bad, self.kit_id, root=REPO, initial_state="needs_initialization", sync_envs=False, probe=_alive)
        async with Client(srv_bad) as cb:
            res_bad = await cb.call_tool("setup_initialize", {"cloud_id": RIGHT_CID, "project_name": "Proj", "write_mode": "readonly"})
            self.assertTrue(res_bad.is_error)
            self.assertEqual(res_bad.structured_content["control"]["code"], "bridge-session-state-unverifiable")
            self.assertFalse((conn_bad / "machine.json").exists())

    async def test_p1_7_malformed_compare_write_state_reply_returns_failed_or_unknown(self):
        fx = Fixture(self.base / "fx-bad-cmp", cloud=True)
        self.addCleanup(fx.close)
        fx.manifest.set("cloudMode", "CloudTestWrites")
        fx.manifest.set("planProtocol", "1")
        fx.write_manifest()

        def _bad_responder(cmd: ET.Element):
            res = fx.response(cmd)
            res.set("readScope", "cloud-sdk-cache")
            res.set("remoteVerified", "false")
            # Omit comparisonRequired, comparisonKind, safetyPlanId, state!
            fx.send(cmd, res)

        fx.start(_bad_responder)
        srv = create_server(fx.config, toolsets="write", write_mode="CloudTestWrites")
        async with Client(srv) as client:
            reply = await client.call_tool("compare_write_state", {})
            self.assertTrue(reply.is_error)
            self.assertEqual(reply.structured_content["control"]["outcome"], "failed-or-unknown")
            self.assertEqual(reply.structured_content["control"]["code"], "invalid-compare-write-state-reply")

    def test_citavi7_sdk_enum_alignment(self):
        from citavi_bridge_mcp.write_proposals import (
            HIGHLIGHT_COLORS,
            QUOTATION_TYPES,
            TASK_IMPORTANCES,
            TASK_STATES,
            build_add_pdf_highlight_proposal,
            build_add_task_proposal,
            build_create_knowledge_item_proposal,
            build_update_task_proposal,
        )

        self.assertEqual(TASK_IMPORTANCES, frozenset({"Low", "Middle", "High"}))
        self.assertEqual(TASK_STATES, frozenset({"NotStarted", "Started", "Advanced", "Done"}))
        self.assertEqual(HIGHLIGHT_COLORS, frozenset({"Yellow", "Red", "Green", "Blue", "Orange"}))
        self.assertIn("QuickReference", QUOTATION_TYPES)
        self.assertNotIn("ImageQuotation", QUOTATION_TYPES)

        # Default task proposal uses real Citavi 7 SDK enum values
        task_xml = ET.fromstring(build_add_task_proposal("Pruefen"))
        t = task_xml.find("task")
        self.assertEqual(t.get("importance"), "Middle")
        self.assertEqual(t.get("state"), "NotStarted")

        # Legacy wrong values fail closed before reaching Citavi
        with self.assertRaises(BridgeError):
            build_add_task_proposal("Pruefen", importance="Normal")
        with self.assertRaises(BridgeError):
            build_add_task_proposal("Pruefen", state="Open")
        tid = "11111111-1111-1111-1111-111111111111"
        with self.assertRaises(BridgeError):
            build_update_task_proposal(tid, expected_state="Open", state="InProgress")
        upd = ET.fromstring(
            build_update_task_proposal(
                tid,
                expected_state="NotStarted",
                state="Started",
                expected_importance="Middle",
                importance="High",
            )
        ).find("task")
        self.assertEqual(upd.get("state"), "Started")
        self.assertEqual(upd.get("importance"), "High")

        # Highlight colors: bridge names + #rrggbb allowed, unsupported names rejected
        ki = "22222222-2222-2222-2222-222222222222"
        loc = "33333333-3333-3333-3333-333333333333"
        hl = ET.fromstring(build_add_pdf_highlight_proposal(ki, loc, color="#FFaa00", search_text="Test")).find("highlight")
        self.assertEqual(hl.get("color"), "#FFaa00")
        for bad_color in ("Cyan", "Magenta", "Gray", "#123", "#GGGGGG"):
            with self.assertRaises(BridgeError):
                build_add_pdf_highlight_proposal(ki, loc, color=bad_color, search_text="Test")

        # Quotation types: QuickReference accepted, non-SDK ImageQuotation rejected
        ref_id = "44444444-4444-4444-4444-444444444444"
        ki_xml = ET.fromstring(
            build_create_knowledge_item_proposal(
                reference_id=ref_id, core_statement="Kurzzitat", quotation_type="QuickReference"
            )
        )
        self.assertEqual(ki_xml.find("item").get("quotationType"), "QuickReference")
        with self.assertRaises(BridgeError):
            build_create_knowledge_item_proposal(
                reference_id=ref_id, core_statement="Bild", quotation_type="ImageQuotation"
            )

    async def test_codex_round2_p1_and_p2_regressions(self):
        import setup as setup_mod
        from citavi_bridge_mcp.guided_setup import _check_open_bridge_binding_conflict
        from citavi_bridge_mcp.safety import format_error_envelope
        from citavi_bridge_mcp.tools import invoke_offline

        # P2-10: Malformed project URLs rejected (double slash after projects, non-numeric port, empty authority)
        for bad_url in (
            f"https://citaviweb.citavi.com/projects//{RIGHT_CID}",
            f"https://citaviweb.citavi.com:abc/projects/{RIGHT_CID}",
            f"https:///projects/{RIGHT_CID}",
            f"http:///projects/{RIGHT_CID}",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(BridgeError):
                    extract_cloud_id(bad_url)

        # P1-6: Unified error formatter strips arbitrary bridge state/uploadOutcome and offline stale_machine from control
        err_w = format_error_envelope(
            BridgeError("bridge-reported-failure", "failed-or-unknown", bridge_state="arbitrary-text", upload_outcome="evil", bridge_error="boom"),
            adapter_read_only=False,
            write_mode="CloudTestWrites",
        )
        self.assertNotIn("bridge_state", err_w["control"])
        self.assertNotIn("upload_outcome", err_w["control"])
        self.assertEqual(err_w["data"]["bridge_state"], "arbitrary-text")
        self.assertEqual(err_w["data"]["upload_outcome"], "evil")
        self.assertEqual(err_w["data"]["bridge_error"], "boom")
        err_off = invoke_offline(lambda: (_ for _ in ()).throw(BridgeError("machine-settings-mismatch", stale_machine={"secret": "x"})), session=None)
        self.assertNotIn("stale_machine", err_off["control"])
        self.assertEqual(err_off["data"]["stale_machine"], {"secret": "x"})

        # P2-9: bridge_status with comparisonRequired=true and absent permanentSaveBlocked emits NO recovery hint
        fx_st = Fixture(self.base / "fx-status-noperm", cloud=True)
        self.addCleanup(fx_st.close)
        fx_st.manifest.set("cloudMode", "CloudTestWrites")
        fx_st.manifest.set("planProtocol", "1")
        fx_st.write_manifest()

        def _status_noperm(cmd: ET.Element):
            res = fx_st.response(cmd)
            res.set("readScope", "cloud-sdk-cache")
            res.set("remoteVerified", "false")
            res.set("name", fx_st.config.project_name)
            res.set("type", "DesktopCloud")
            res.set("total", "5")
            res.set("writes", "False")
            res.set("dirty", "False")
            res.set("comparisonRequired", "true")
            res.set("safetyPlanId", "a" * 32)
            # Deliberately omit permanentSaveBlocked!
            fx_st.send(cmd, res)

        fx_st.start(_status_noperm)
        srv_st = create_server(fx_st.config, toolsets="core,write", write_mode="CloudTestWrites")
        async with Client(srv_st) as c_st:
            r_st = (await c_st.call_tool("bridge_status", {})).structured_content
            self.assertIs(r_st["control"]["comparison_required"], True)
            self.assertNotIn("permanent_save_blocked", r_st["control"])
            self.assertNotIn("hint", r_st["control"])

        # P1-7: compare_write_state rejects whitespace file, mixed-case "FaLsE", missing cloud evidence, and missing snapshot file
        for bad_case in ("blank-file", "mixed-case-false", "missing-cloud-evidence", "missing-file"):
            fx_c = Fixture(self.base / f"fx-cmp-{bad_case}", cloud=True)
            self.addCleanup(fx_c.close)
            fx_c.manifest.set("cloudMode", "CloudTestWrites")
            fx_c.manifest.set("planProtocol", "1")
            fx_c.write_manifest()

            def _make_bad_cmp(case_name: str, fx_obj: Fixture):
                def _resp(cmd: ET.Element):
                    res = fx_obj.response(cmd)
                    if case_name == "missing-cloud-evidence":
                        res.attrib.pop("readScope", None)
                        res.attrib.pop("remoteVerified", None)
                    else:
                        res.set("readScope", "cloud-sdk-cache")
                        res.set("remoteVerified", "false")
                    res.set("state", "stored-plan-checkpoint-matched")
                    res.set("comparisonRequired", "FaLsE" if case_name == "mixed-case-false" else "false")
                    res.set("permanentSaveBlocked", "false")
                    res.set("comparisonKind", "exact")
                    res.set("safetyPlanId", "a" * 32)
                    rid = cmd.get("requestId")
                    snap = fx_obj.session / f"{rid}.snapshot.xml"
                    if case_name == "blank-file":
                        res.set("file", " ")
                    elif case_name == "missing-file":
                        res.set("file", str(snap))
                    else:
                        snap.write_bytes(b"<CitaviExchangeData/>")
                        res.set("file", str(snap))
                    fx_obj.send(cmd, res)
                return _resp

            fx_c.start(_make_bad_cmp(bad_case, fx_c))
            srv_c = create_server(fx_c.config, toolsets="write", write_mode="CloudTestWrites")
            async with Client(srv_c) as c_cmp:
                rep = await c_cmp.call_tool("compare_write_state", {})
                self.assertTrue(rep.is_error, f"Expected error for {bad_case}")
                self.assertEqual(rep.structured_content["control"]["outcome"], "failed-or-unknown")
                self.assertEqual(rep.structured_content["control"]["code"], "invalid-compare-write-state-reply")

        # P2-11 / Round-3 P2-7: Oversized input_roots (> 64 KiB) fails BEFORE creating connection dir or setup.lock
        big_conn = self.base / "oversized-init"
        real_inp = self.base / ("inp_real_" + "x" * 80)
        real_inp.mkdir()
        big_inputs = [str(real_inp)] * 900
        with self.assertRaises(ValueError):
            setup_mod.initialize(
                big_conn, RIGHT_CID, "CitaviBridgeTest-Big",
                uv=Path(sys.executable), root=REPO, input_roots=big_inputs,
                write_mode="readonly", sync_envs=False,
            )
        self.assertFalse(big_conn.exists())
        self.assertFalse((big_conn / "setup.lock").exists())
        self.assertFalse((big_conn / "setup-transaction.json").exists())

        # P2-3: confirm_original_writes="false" (truthy string) rejected by setup.rebind
        conn_r2 = self.base / "conn-r2"
        setup_mod.initialize(
            conn_r2, RIGHT_CID, "CitaviBridgeTest-R2",
            uv=Path(sys.executable), root=REPO, write_mode="readonly", sync_envs=False,
        )
        with self.assertRaises(BridgeError) as ctx_str_bool:
            setup_mod.rebind(
                conn_r2, RIGHT_CID, "Mein Originalprojekt",
                write_mode="CloudOriginalWrites", confirm_original_writes="false",  # type: ignore[arg-type]
                root=REPO, sync_envs=False,
            )
        self.assertEqual(ctx_str_bool.exception.code, "original-writes-confirmation-required")

        # P2-7: Truncated <bridge state="closed"/> rejected in BOTH guided precheck and locked setup.rebind
        (conn_r2 / "bridge-data" / "testproject-session.xml").write_bytes(b'<bridge state="closed"/>')
        pre = _check_open_bridge_binding_conflict(
            conn_r2, requested_cloud_id=RIGHT_CID, requested_project_name="CitaviBridgeTest-R2",
        )
        self.assertIsNotNone(pre)
        self.assertEqual(pre["code"], "bridge-session-state-unverifiable")
        with self.assertRaises(BridgeError) as ctx_corrupt:
            setup_mod.rebind(conn_r2, RIGHT_CID, "CitaviBridgeTest-R2", root=REPO, sync_envs=False)
        self.assertEqual(ctx_corrupt.exception.code, "bridge-session-state-unverifiable")
        (conn_r2 / "bridge-data" / "testproject-session.xml").unlink()

        # P2-4: initialize rejects contradicting read_only flag in existing machine.json & retires stale activation on same-binding init
        m_contradict = json.loads((conn_r2 / "machine.json").read_text(encoding="utf-8"))
        m_bad = dict(m_contradict, read_only=False)  # contradicts write_mode="readonly"
        (conn_r2 / "machine.json").write_text(json.dumps(m_bad), encoding="utf-8")
        with self.assertRaises(ValueError):
            setup_mod.initialize(
                conn_r2, RIGHT_CID, "CitaviBridgeTest-R2",
                uv=Path(sys.executable), root=REPO, write_mode="readonly", sync_envs=False,
            )
        # Restore valid machine with stale kit_id + stale activation.json -> same-binding initialize retires activation.json
        (conn_r2 / "machine.json").write_text(json.dumps({**m_contradict, "kit_id": "0" * 64}), encoding="utf-8")
        (conn_r2 / "activation.json").write_text(json.dumps({"schema": 1, "kit_id": "0" * 64, "session": "a" * 32}), encoding="utf-8")
        setup_mod.initialize(
            conn_r2, RIGHT_CID, "CitaviBridgeTest-R2",
            uv=Path(sys.executable), root=REPO, write_mode="readonly", sync_envs=False,
        )
        self.assertFalse((conn_r2 / "activation.json").exists())

        # P2-8: With toolsets="core", rebind readonly -> CloudTestWrites reports reload_required=False (consistent with setup_status),
        # AND unmodified generated Workspace/CLAUDE.md refreshes from citavi-readonly to citavi-bridge.
        self.assertIn("citavi-readonly", (conn_r2 / "Workspace" / "CLAUDE.md").read_text(encoding="utf-8"))
        srv_core = host.build_server(conn_r2, root=REPO, toolsets="core")
        async with Client(srv_core) as c_core:
            rb_core = (await c_core.call_tool("setup_rebind", {
                "cloud_id": RIGHT_CID,
                "project_name": "CitaviBridgeTest-R2",
                "write_mode": "CloudTestWrites",
            })).structured_content
            st_core = (await c_core.call_tool("setup_status", {})).structured_content
            self.assertIs(rb_core["control"]["reload_required"], False)
            self.assertNotIn("reload_required", st_core["control"])
        self.assertIn("citavi-bridge", (conn_r2 / "Workspace" / "CLAUDE.md").read_text(encoding="utf-8"))

        # P1-2: Deleting machine.json immediately revokes write authorization (never retains cached write mode)
        srv_w = host.build_server(conn_r2, root=REPO, toolsets="core,write")
        async with Client(srv_w) as c_w:
            (conn_r2 / "machine.json").unlink()
            st_gone = await c_w.call_tool("setup_status", {})
            self.assertTrue(st_gone.is_error)
            self.assertIs(st_gone.structured_content["control"]["adapter_read_only"], True)
            self.assertNotIn("write_mode", st_gone.structured_content["control"])
            cw_gone = await c_w.call_tool("compare_write_state", {})
            self.assertTrue(cw_gone.is_error)
            self.assertIs(cw_gone.structured_content["control"]["adapter_read_only"], True)
            self.assertNotIn("write_mode", cw_gone.structured_content["control"])

    async def test_codex_round3_p1_and_p2_regressions(self):
        """Regression guards for all Round-3 Codex P1 & P2 findings."""
        import threading
        import time
        import setup as setup_mod
        from citavi_bridge_mcp import setup_tx
        from citavi_bridge_mcp.guided_setup import _check_open_bridge_binding_conflict, build_setup_server
        from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
        from citavi_bridge_mcp.safety import ClientLock, format_error_envelope
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        # 1. P1-1: Stale in-memory write machine passed to build_server/SessionManager cannot cache readonly digest
        conn = self.base / "conn-r3"
        m_write = setup_mod.initialize(
            conn, RIGHT_CID, "CitaviBridgeTest-R3",
            uv=Path(sys.executable), root=REPO, write_mode="CloudTestWrites", sync_envs=False,
        )
        setup_mod.rebind(conn, RIGHT_CID, "CitaviBridgeTest-R3", write_mode="readonly", root=REPO, sync_envs=False)
        mgr_stale = host.SessionManager(conn, self.kit_id, m_write, probe=_alive)
        self.assertIs(mgr_stale.sync_machine_from_disk()["read_only"], True)
        srv_stale = host.build_server(conn, self.kit_id, m_write, root=REPO, probe=_alive, toolsets="core,write")
        async with Client(srv_stale) as c_stale:
            names_stale = {t.name for t in (await c_stale.list_tools()).tools}
            self.assertIn("apply_write_plan", names_stale)  # listed by the setting; the mode on disk refuses the call
            denied = await c_stale.call_tool("create_archive", {})
            self.assertEqual(denied.structured_content["control"]["code"], "write-mode-not-authorized")
            self.assertIs((await c_stale.call_tool("setup_status", {})).structured_content["control"]["adapter_read_only"], True)

        # 2. P1-5 & P2-4: First-use Index absent -> needs_sync() is True (NOT path-outside-allowed-roots)
        idx_first = SnapshotIndex(conn / "Index" / "citavi-index.sqlite3", allowed_roots=(conn,))
        self.assertTrue(idx_first.needs_sync())
        with self.assertRaises(BridgeError) as ctx_esc:
            SnapshotIndex(self.base / "outside.sqlite3", allowed_roots=(conn,)).needs_sync()
        self.assertEqual(ctx_esc.exception.code, "path-outside-allowed-roots")

        # 3. P1-3: recover_transaction respects bridge lifetime lock (testproject.lock)
        with ClientLock(conn / "bridge-data" / "testproject.lock", wait_seconds=0.0):
            with self.assertRaisesRegex(ValueError, "Close the existing bridge"):
                setup_mod.recover_transaction(conn)

        # 4. P1-4: setup_tx rejects forged backup_dir / non-32-hex tx_id / forged env backup name
        with self.assertRaises(ValueError):
            setup_tx.cleanup_tx_artifacts_locked(conn, {
                "schema": 1, "tx_id": "not-32-hex", "state": "committed", "backup_dir": ".setup-tx-not-32-hex",
                "files": [], "envs": [],
            })
        with self.assertRaises(ValueError):
            setup_tx.cleanup_tx_artifacts_locked(conn, {
                "schema": 1, "tx_id": "a" * 32, "state": "committed", "backup_dir": "Logs",
                "files": [], "envs": [],
            })
        with self.assertRaises(ValueError):
            setup_tx.cleanup_tx_artifacts_locked(conn, {
                "schema": 1, "tx_id": "a" * 32, "state": "committed", "backup_dir": None,
                "files": [], "envs": [{"name": "Python-Umgebung", "backup": "Workspace"}],
            })

        # 5. P2-1: Structurally corrupt machine.json (bad cloud_id, missing bridge_root, empty input_roots) rejected
        valid_m = json.loads((conn / "machine.json").read_text(encoding="utf-8"))
        for bad_patch in (
            {"cloud_id": "NOT_VALID_ID"},
            {"bridge_root": str(self.base / "wrong-bridge")},
            {"input_roots": []},
            {"input_roots": ["relative/path"]},
        ):
            (conn / "machine.json").write_text(json.dumps({**valid_m, **bad_patch}), encoding="utf-8")
            with self.assertRaises(BridgeError) as ctx_m:
                host.machine_settings_with_sha(conn, self.kit_id)
            self.assertEqual(ctx_m.exception.code, "machine-settings-mismatch")
        (conn / "machine.json").write_text(json.dumps(valid_m), encoding="utf-8")

        # 6. P2-3: Malformed closed cloud manifest (invalid projectPath or missing directory/projectName) rejected in BOTH paths
        bad_closed = (
            f'<bridge state="closed" session="{"c" * 32}" projectType="DesktopCloud" '
            f'projectPath="not-cloud" projectKey="k1" processId="1234" startedUtc="2026-12-07T10:00:00Z"/>'
        ).encode("utf-8")
        (conn / "bridge-data" / "testproject-session.xml").write_bytes(bad_closed)
        pre_bad = _check_open_bridge_binding_conflict(conn, requested_cloud_id=RIGHT_CID, requested_project_name="CitaviBridgeTest-R3")
        self.assertIsNotNone(pre_bad)
        self.assertEqual(pre_bad["code"], "bridge-session-state-unverifiable")
        with self.assertRaises(BridgeError) as ctx_closed:
            setup_mod.rebind(conn, RIGHT_CID, "CitaviBridgeTest-R3", root=REPO, sync_envs=False)
        self.assertEqual(ctx_closed.exception.code, "bridge-session-state-unverifiable")
        (conn / "bridge-data" / "testproject-session.xml").unlink()

        # 7. P2-2: Genuine SQLite project-type-mismatch marker is surfaced, AND invalid-token pointer never overrides it
        now_z = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        (conn / "bridge-data" / "testproject-session.xml").write_bytes(
            f'<bridge state="open" session="BADTOKEN" projectType="DesktopCloud" projectPath="cloud:{RIGHT_CID}" '
            f'projectName="CitaviBridgeTest-R3" processId="12345" startedUtc="{now_z}"/>'.encode("utf-8")
        )
        (conn / "bridge-data" / "last-startup-rejection.xml").write_bytes(
            f'<startupRejection schema="1" implementationVersion="{BRIDGE_IMPLEMENTATION_VERSION}" '
            f'reason="project-type-mismatch" configuredProjectType="DesktopCloud" configuredCloudId="{RIGHT_CID}" '
            f'configuredProjectName="CitaviBridgeTest-R3" observedProjectType="DesktopSQLite" '
            f'observedProjectName="LocalTest" recordedUtc="{now_z}"/>'.encode("utf-8")
        )
        mgr_diag = host.SessionManager(conn, self.kit_id, valid_m, probe=_alive)
        with self.assertRaises(BridgeError) as ctx_type:
            mgr_diag.acquire()
        self.assertEqual(ctx_type.exception.code, "project-type-mismatch")
        self.assertEqual(ctx_type.exception.details.get("observed_project_type"), "DesktopSQLite")
        (conn / "bridge-data" / "testproject-session.xml").unlink()
        (conn / "bridge-data" / "last-startup-rejection.xml").unlink()

        # 8. P2-6: Same-kit initialize with changed input_roots retires activation.json
        alt_inp = self.base / "alt-inputs-r3"
        alt_inp.mkdir()
        (conn / "activation.json").write_text(json.dumps({"schema": 1, "kit_id": self.kit_id, "session": "a" * 32}), encoding="utf-8")
        setup_mod.initialize(
            conn, RIGHT_CID, "CitaviBridgeTest-R3",
            uv=Path(sys.executable), root=REPO, input_roots=[alt_inp], write_mode="readonly", sync_envs=False,
        )
        self.assertFalse((conn / "activation.json").exists())

        # 9. P1-2: Acquired writer revoked before publication (machine.json changed to readonly) rejects with 0 requests
        setup_mod.rebind(conn, RIGHT_CID, "CitaviBridgeTest-R3", write_mode="CloudTestWrites", root=REPO, sync_envs=False)
        token_w = "e" * 32
        sdir_w = self._activate_cloud_session(conn, RIGHT_CID, "CitaviBridgeTest-R3", token_w, write_mode="CloudTestWrites")
        m_w_cur, m_w_sha = host.machine_settings_with_sha(conn, self.kit_id)
        mgr_w = host.SessionManager(conn, self.kit_id, m_w_cur, probe=_alive, machine_sha=m_w_sha)
        transport_w, _ = mgr_w.acquire_write("CloudTestWrites")
        # Now overwrite machine.json to readonly directly (simulating revocation while waiting on lock)
        revoked_m = dict(m_w_cur, read_only=True)
        revoked_m.pop("write_mode", None)
        (conn / "machine.json").write_text(json.dumps(revoked_m), encoding="utf-8")
        with self.assertRaises(BridgeError) as ctx_rev:
            transport_w.compare_write_state()
        self.assertEqual(ctx_rev.exception.code, "write-mode-not-authorized")
        self.assertEqual(list(sdir_w.glob("*.request.xml")), [])
        # Restore CloudTestWrites for P1-7 & P1-9 tests
        (conn / "machine.json").write_text(json.dumps(m_w_cur), encoding="utf-8")
        mgr_w2 = host.SessionManager(conn, self.kit_id, m_w_cur, probe=_alive, machine_sha=m_w_sha)
        t_ok, _ = mgr_w2.acquire_write("CloudTestWrites")

        # 10. P1-7: ok="true" apply_write_plan strips non-allowlisted state/uploadOutcome out of control into data
        from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml
        plan_xml_bytes = (
            f'<?xml version="1.0" encoding="utf-8"?>'
            f'<writePlan schema="1" version="{BRIDGE_IMPLEMENTATION_VERSION}" '
            f'projectKey="{RIGHT_CID}" projectPath="cloud:{RIGHT_CID}" '
            f'originSession="{token_w}" preparationRequestId="{"2" * 32}" sdkSaveDuringApply="false">'
            f'<command operation="assign-keywords" requestId="{"3" * 32}" />'
            f'</writePlan>'
        ).encode("utf-8")
        plan_file = alt_inp / "r3.write-plan.xml"
        plan_file.write_bytes(plan_xml_bytes)
        plan_sha = hash_dotnet_outer_xml(plan_xml_bytes)
        arch_ev = alt_inp / "r3-archive-evidence.xml"
        ev_now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        arch_ev.write_bytes(
            f'<?xml version="1.0" encoding="utf-8"?>'
            f'<archiveEvidence schema="1" projectKey="{RIGHT_CID}" projectPath="cloud:{RIGHT_CID}" '
            f'projectName="CitaviBridgeTest-R3" archiveCreatedUtc="{ev_now}" inspectedUtc="{ev_now}" '
            f'referenceIdsVerified="true" attachmentMappingVerified="true" crcVerified="true" />'.encode("utf-8")
        )
        def _fake_apply_reply():
            deadline = time.time() + 5.0
            while time.time() < deadline:
                reqs = list(sdir_w.glob("*.request.xml"))
                if reqs:
                    req = reqs[0]
                    claimed = req.with_name(req.name.replace(".request.xml", ".claimed.xml"))
                    req.rename(claimed)
                    cmd = ET.fromstring(read_claimed(claimed))
                    rep = ET.Element(
                        "result", ok="true", requestId=cmd.attrib["requestId"], attemptId=cmd.attrib["attemptId"],
                        session=token_w, projectKey=RIGHT_CID, projectPath=f"cloud:{RIGHT_CID}",
                        readScope="cloud-sdk-cache", remoteVerified="false",
                        planSha256=plan_sha,
                        state="evil-unlisted-state", uploadOutcome="evil-unlisted-upload",
                    )
                    (sdir_w / f"{cmd.attrib['requestId']}.response.xml").write_bytes(ET.tostring(rep, encoding="utf-8"))
                    return
                time.sleep(0.01)

        th_app = threading.Thread(target=_fake_apply_reply, daemon=True)
        th_app.start()
        try:
            res_a = t_ok.apply_write_plan(str(plan_file), plan_sha, archive_evidence_path=str(arch_ev))
        finally:
            th_app.join(3)
        ctrl_a, data_a = res_a["control"], res_a["data"]
        self.assertNotIn("bridge_state", ctrl_a)
        self.assertEqual(ctrl_a.get("upload_outcome"), "unknown")
        self.assertEqual(data_a.get("bridge_state"), "evil-unlisted-state")
        self.assertEqual(data_a.get("upload_outcome"), "evil-unlisted-upload")

        # 11. P1-9: compare_write_state rejects non-exact `file` UNC path lexically (all other fields valid!)
        def _fake_compare_unc():
            deadline = time.time() + 5.0
            while time.time() < deadline:
                reqs = list(sdir_w.glob("*.request.xml"))
                if reqs:
                    req = reqs[0]
                    claimed = req.with_name(req.name.replace(".request.xml", ".claimed.xml"))
                    req.rename(claimed)
                    cmd = ET.fromstring(read_claimed(claimed))
                    rid = cmd.attrib["requestId"]
                    (sdir_w / f"{rid}.snapshot.xml").write_bytes(b"<project/>")
                    rep = ET.Element(
                        "result", ok="true", requestId=rid, attemptId=cmd.attrib["attemptId"],
                        session=token_w, projectKey=RIGHT_CID, projectPath=f"cloud:{RIGHT_CID}",
                        readScope="cloud-sdk-cache", remoteVerified="false",
                        state="stored-plan-checkpoint-matched",
                        comparisonRequired="false",
                        permanentSaveBlocked="false",
                        comparisonKind="exact",
                        safetyPlanId="a" * 32,
                        file=r"\\untrusted-host\share\fake.xml",
                    )
                    (sdir_w / f"{rid}.response.xml").write_bytes(ET.tostring(rep, encoding="utf-8"))
                    return
                time.sleep(0.01)

        th_cmp = threading.Thread(target=_fake_compare_unc, daemon=True)
        th_cmp.start()
        try:
            with self.assertRaises(BridgeError) as ctx_unc:
                t_ok.compare_write_state()
            self.assertEqual(ctx_unc.exception.code, "invalid-compare-write-state-reply")
        finally:
            th_cmp.join(3)

        # 11b. Round-4 P1-7: save_project strips unlisted verification into data & prepare_write_plan rejects UNC planFile lexically
        def _fake_save_reply():
            deadline = time.time() + 5.0
            while time.time() < deadline:
                reqs = list(sdir_w.glob("*.request.xml"))
                if reqs:
                    req = reqs[0]
                    claimed = req.with_name(req.name.replace(".request.xml", ".claimed.xml"))
                    req.rename(claimed)
                    cmd = ET.fromstring(read_claimed(claimed))
                    rep = ET.Element(
                        "result", ok="true", requestId=cmd.attrib["requestId"], attemptId=cmd.attrib["attemptId"],
                        session=token_w, projectKey=RIGHT_CID, projectPath=f"cloud:{RIGHT_CID}",
                        readScope="cloud-sdk-cache", remoteVerified="false",
                        saved="true", verification="evil-unlisted-verification",
                    )
                    (sdir_w / f"{cmd.attrib['requestId']}.response.xml").write_bytes(ET.tostring(rep, encoding="utf-8"))
                    return
                time.sleep(0.01)

        th_save = threading.Thread(target=_fake_save_reply, daemon=True)
        th_save.start()
        try:
            save_res = t_ok.save_project(plan_sha)
        finally:
            th_save.join(3)
        self.assertEqual(save_res["control"].get("verification"), "unknown")
        self.assertEqual(save_res["data"].get("verification"), "evil-unlisted-verification")

        # 12. P2-5 + Round-4 lock-order test: build_index_from_snapshot with REAL match_snapshot_project_under_setup_lock
        #     after a real rebind to a different Cloud-ID rejects publication cleanly with zero lock inversion!
        (sdir_w / "manifest.xml").write_bytes(
            (sdir_w / "manifest.xml").read_bytes().replace(b'state="open"', b'state="closed"')
        )
        (conn / "bridge-data" / "testproject-session.xml").write_bytes((sdir_w / "manifest.xml").read_bytes())
        setup_mod.rebind(conn, WRONG_CID, "CitaviBridgeTest-R3-Rebound", write_mode="CloudTestWrites", root=REPO, sync_envs=False)
        snap_bytes = (
            f'<CitaviExchangeData ConnectionIdentifier="cloud:{RIGHT_CID}"><References/></CitaviExchangeData>'
        ).encode("utf-8")
        idx_target = conn / "Index" / "citavi-index.sqlite3"
        with self.assertRaises(BridgeError) as ctx_pub:
            build_index_from_snapshot(
                idx_target,
                snap_bytes,
                allowed_roots=(conn,),
                same_project=lambda v: v == f"cloud:{RIGHT_CID}",
                publish_lock_path=conn / "setup.lock",
                recheck_project=mgr_w2.match_snapshot_project_under_setup_lock,
            )
        self.assertEqual(ctx_pub.exception.code, "snapshot-project-mismatch")
        self.assertFalse(idx_target.exists())
        # Rebind back to RIGHT_CID for remaining assertions
        setup_mod.rebind(conn, RIGHT_CID, "CitaviBridgeTest-R3", write_mode="CloudTestWrites", root=REPO, sync_envs=False)

        # 12b. Round-4 P1-4/P2-3: Rollback rejects forged files[].rel outside TRACKED_REL_PATHS,
        #      and manifest validator rejects non-ASCII drive letter / non-ASCII superscript PID cleanly
        from citavi_bridge_mcp.safety import validate_bridge_manifest_element
        with self.assertRaises(ValueError):
            setup_tx.rollback_transaction_locked(conn, {
                "schema": 1, "tx_id": "b" * 32, "state": "in_progress", "backup_dir": f".setup-tx-{'b' * 32}",
                "files": [{"rel": "Logs/secret.txt", "existed": False, "backup": None}], "envs": [],
            })
        for bad_m in (
            ET.Element("bridge", state="closed", session="c" * 32, projectType="DesktopSQLite",
                       projectPath="Ä:\\bad.ctv6", projectName="Local", projectKey="k1",
                       processId="1234", startedUtc="2026-12-07T10:00:00Z"),
            ET.Element("bridge", state="closed", session="c" * 32, projectType="DesktopCloud",
                       projectPath=f"cloud:{RIGHT_CID}", projectName="Cloud", projectKey="k1",
                       processId="²", startedUtc="2026-12-07T10:00:00Z"),
            ET.Element("bridge", state="closed", session="c" * 32, projectType="DesktopCloud",
                       projectPath=f"cloud:{RIGHT_CID}", projectName="Cloud", projectKey="k1",
                       processId="9" * 5000, startedUtc="2026-12-07T10:00:00Z"),
        ):
            with self.assertRaises(BridgeError) as ctx_vm:
                validate_bridge_manifest_element(bad_m, rel_parts=("testproject-session.xml",))
            self.assertEqual(ctx_vm.exception.code, "bridge-session-state-unverifiable")
        from citavi_bridge_mcp.safety import exact_canonical_child
        with self.assertRaises(BridgeError) as ctx_colon:
            exact_canonical_child(conn, "MissingDir", "C:evil.txt", must_exist=False)
        self.assertEqual(ctx_colon.exception.code, "path-outside-allowed-roots")

        # 12c. Round-4 P2-6/P2-7: initialize retires orphaned activation.json when machine.json is absent,
        #      and accepts explicitly passing the new connection's own Inputs dir before creation
        fresh_conn = self.base / "fresh-orphan-r4"
        fresh_conn.mkdir()
        (fresh_conn / "Logs").mkdir()
        (fresh_conn / "activation.json").write_text(
            json.dumps({"schema": 1, "kit_id": self.kit_id, "session": "a" * 32}), encoding="utf-8"
        )
        setup_mod.initialize(
            fresh_conn, RIGHT_CID, "CitaviBridgeTest-Orphan",
            uv=Path(sys.executable), root=REPO, input_roots=[fresh_conn / "Inputs"],
            write_mode="readonly", sync_envs=False,
        )
        self.assertFalse((fresh_conn / "activation.json").exists())

        # 13. P2-8: All 4 newly aligned postDiffCompensation values pass allowlist into control
        for comp_val in (
            "compensated-unverified",
            "compensation-rejected-journal-mismatch",
            "compensation-blocked-by-guard",
            "not-available",
        ):
            env = format_error_envelope(BridgeError("write-plan-failed", post_diff_compensation=comp_val))
            self.assertEqual(env["control"].get("post_diff_compensation"), comp_val)

        # 14. P2-9: setup_rebind and setup_status agree on reload_required
        srv_g = build_setup_server(
            conn, self.kit_id, root=REPO, initial_state="update_required",
            existing_machine=m_w_cur, sync_envs=False, probe=_alive,
        )
        async with Client(srv_g) as cg:
            rb_g = (await cg.call_tool("setup_rebind", {
                "cloud_id": RIGHT_CID,
                "project_name": "CitaviBridgeTest-R3",
                "write_mode": "CloudTestWrites",
            })).structured_content
            st_g = (await cg.call_tool("setup_status", {})).structured_content
            self.assertIs(rb_g["control"]["reload_required"], False)
            self.assertNotIn("reload_required", st_g["control"])

        # 15. P1-6: Replacing audit.ndjson (both regular file AND directory) raises BridgeError('audit-log-replaced')
        srv_aud = host.build_server(conn, root=REPO, probe=_alive, toolsets="core")
        audit_files = sorted((conn / "Logs" / "Clients").glob("*/audit.ndjson"), key=lambda p: p.stat().st_mtime_ns)
        latest_audit = audit_files[-1]
        audit_mw = srv_aud.middleware[1]  # The outermost one only shortens answers.
        class _DummyCtx:
            method = "initialize"
            params = {"clientInfo": {"name": "test"}}
        # (a) Regular-file replacement
        latest_audit.unlink()
        latest_audit.write_bytes(b"replaced\n")
        with self.assertRaises(BridgeError) as ctx_aud1:
            await audit_mw(_DummyCtx(), lambda _c: None)
        self.assertEqual(ctx_aud1.exception.code, "audit-log-replaced")
        self.assertEqual(latest_audit.read_bytes(), b"replaced\n")
        # (b) Directory replacement
        latest_audit.unlink()
        latest_audit.mkdir()
        with self.assertRaises(BridgeError) as ctx_aud2:
            await audit_mw(_DummyCtx(), lambda _c: None)
        self.assertEqual(ctx_aud2.exception.code, "audit-log-replaced")
        latest_audit.rmdir()

        # 16. P2-11: Desktop manifest documents all 7 default tools (including setup_status and setup_rebind)
        manifest = json.loads((REPO / "desktop/manifest.template.json").read_text(encoding="utf-8"))
        tool_names = [t["name"] for t in manifest["tools"]]
        self.assertEqual(len(tool_names), 9)
        self.assertIn("setup_status", tool_names)
        self.assertIn("setup_rebind", tool_names)


if __name__ == "__main__":
    unittest.main()
