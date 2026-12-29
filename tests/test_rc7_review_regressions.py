"""Regression tests closing all 2 P1, 6 P2, and 2 P3 findings from the RC6 audit (mcp-0.3.0-rc7)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from mcp import Client, MCPError

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bootstrap
import host_adapter as host
import setup
from citavi_bridge_mcp.index import INDEX_SCHEMA_VERSION, SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import FOLDED_TOOLS, create_server
from citavi_bridge_mcp.toolsets import READONLY_TOOLSETS, parse_toolsets
from citavi_bridge_mcp.write_proposals import EDITABLE_FIELDS, build_add_pdf_highlight_proposal, build_apply_batch_proposal
from citavi_bridge_mcp.write_transport import PlanWriteTransport, hash_dotnet_outer_xml
from fixtures import Fixture
from test_write_transport import _archive_evidence_xml


def _alive(_pid):
    return "alive", datetime(2000, 1, 1, tzinfo=timezone.utc)


class Rc7ReviewRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rc7-reg-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # P1-1: Explicit literal "write" token required; "all" alias NEVER enables write
    # ------------------------------------------------------------------

    async def test_p1_1_explicit_write_token_matrix_across_modes_and_aliases(self):
        self.assertEqual(parse_toolsets(""), ("core",))
        self.assertEqual(parse_toolsets("all-readonly"), READONLY_TOOLSETS)
        self.assertEqual(parse_toolsets("all"), READONLY_TOOLSETS)
        self.assertNotIn("write", parse_toolsets("all"))
        self.assertIn("write", parse_toolsets("write"))
        self.assertIn("write", parse_toolsets("all,write"))
        self.assertIn("write", parse_toolsets("all-readonly,write"))

        cloud_id = "c" + "9" * 32
        kit_id = host.kit_identity(REPO)

        # Matrix: both Cloud write modes & readonly x empty / core / all-readonly / all / write / all-readonly,write
        for mode, proj_name in (
            ("readonly", "Dissertation Original"),
            ("CloudTestWrites", "CitaviBridgeTest-Matrix"),
            ("CloudOriginalWrites", "Dissertation Original"),
        ):
            conn = self.root / f"conn-{mode}"
            machine = setup.initialize(conn, cloud_id, proj_name, sys.executable, root=REPO, write_mode=mode,
                                       confirm_original_writes=mode == "CloudOriginalWrites")
            # Since 1.4.1 the list follows the setting alone. The mode decides at each call.
            for ts_raw, expect_write, expect_count in (
                ("", False, 9),
                ("core", False, 9),
                ("all-readonly", False, 42),
                ("all", False, 42),
                ("write", True, 20),
                ("all-readonly,write", True, 53),
            ):
                srv = host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets=ts_raw)
                async with Client(srv) as client:
                    names = {t.name for t in (await client.list_tools()).tools}
                    self.assertEqual(len(names), expect_count, f"mode={mode} ts={ts_raw!r}")
                    self.assertTrue({"setup_status", "setup_initialize", "setup_update", "setup_rebind"}.issubset(names), f"mode={mode} ts={ts_raw!r}")
                    self.assertEqual("apply_write_plan" in names, expect_write, f"mode={mode} ts={ts_raw!r}")
                    self.assertEqual("prepare_change" in names, expect_write, f"mode={mode} ts={ts_raw!r}")
                    self.assertEqual("compare_write_state" in names, expect_write, f"mode={mode} ts={ts_raw!r}")
                    self.assertEqual("verify_archive_evidence" in names, expect_write, f"mode={mode} ts={ts_raw!r}")
                    self.assertEqual("prepare_remove_attachment" in names, expect_write, f"mode={mode} ts={ts_raw!r}")
                    # Planning tools are operations of prepare_change. Only a writing session answers to their names.
                    self.assertFalse(names & set(FOLDED_TOOLS.values()), f"mode={mode} ts={ts_raw!r}")
                    if expect_write and mode == "readonly":
                        refused = await client.call_tool("create_archive", {})
                        self.assertEqual(refused.structured_content["control"]["code"], "write-mode-not-authorized")
                    if expect_write:
                        planned = await client.call_tool("prepare_create_person", {})
                        self.assertEqual(planned.structured_content["control"]["code"], "missing-tool-arguments")
                    else:
                        for tool in ("prepare_change", "prepare_create_person", "prepare_attach_epub"):
                            try:
                                # A tool that only refuses the call would answer with a control block.
                                self.assertIsNone((await client.call_tool(tool, {})).structured_content, tool)
                            except MCPError:
                                pass

        # LocalTest rejected before any tool registration
        fx = Fixture(self.root / "fx-local-matrix", cloud=False)
        self.addCleanup(fx.close)
        for ts_raw in ("", "all-readonly", "all", "write"):
            with self.assertRaises(BridgeError) as ctx:
                create_server(fx.config, toolsets=ts_raw, write_mode="LocalTest")
            self.assertEqual(ctx.exception.code, "write-mode-not-authorized")
        self.assertEqual(fx.requests, [])

    # ------------------------------------------------------------------
    # P1-2 & P2-1: sdkSaveDuringApply, upload save count/outcome (with PDF, without PDF,
    #              aborted upload), diffVerified/highlightDiffVerified, native_request_id -> prepare_undo
    # ------------------------------------------------------------------

    async def test_p1_2_and_p2_1_sdk_upload_saves_verification_scope_and_native_request_id(self):
        fx = Fixture(self.root / "fx-outcomes", cloud=True)
        fx.manifest.set("planProtocol", "1")
        fx.manifest.set("cloudMode", "CloudTestWrites")
        fx.write_manifest()
        self.addCleanup(fx.close)

        scenario = {
            "sdk_save": "false",
            "apply_mode": "ok-clean",
            "native_req_id": uuid.uuid4().hex,
        }
        captured_undo_proposals: list[ET.Element] = []

        def responder(cmd: ET.Element):
            op = cmd.get("operation")
            req_id = cmd.attrib["requestId"]
            res = fx.response(cmd)
            if op == "prepare-write-plan":
                prop = cmd.find("proposal")
                assert prop is not None
                plan_op = prop.get("operation", "")
                if plan_op.startswith("undo"):
                    captured_undo_proposals.append(prop)
                native_id = scenario["native_req_id"]
                plan_xml = (
                    f'<?xml version="1.0" encoding="utf-8"?>'
                    f'<writePlan schema="1" version="10.1-rc15" '
                    f'projectKey="{fx.config.project_key}" '
                    f'projectPath="{fx.config.project_path}" '
                    f'originSession="{fx.config.session}" '
                    f'preparationRequestId="{req_id}" '
                    f'sdkSaveDuringApply="{scenario["sdk_save"]}">'
                    f'<before><CitaviExchangeData ConnectionIdentifier="{fx.config.project_path}"><References /></CitaviExchangeData></before>'
                    f'<command operation="{plan_op}" requestId="{native_id}" />'
                    f'</writePlan>'
                ).encode("utf-8")
                dest = fx.session / f"{req_id}.write-plan.xml"
                dest.write_bytes(plan_xml)
                res.set("planFile", str(dest))
                res.set("planSha256", hash_dotnet_outer_xml(plan_xml))
                res.set("state", "plan-prepared-no-project-mutation")
            elif op == "apply-write-plan":
                mode = scenario["apply_mode"]
                res.set("planSha256", cmd.get("planSha256", ""))
                res.set("planJournal", str(fx.session / f"{req_id}.plan.xml"))
                res.set("nativeRequestId", scenario["native_req_id"])
                res.set("saveRequired", "true")
                res.set("diffVerified", "true")
                res.set("highlightDiffVerified", "true")
                if mode == "ok-clean":
                    res.set("state", "plan-completed-sdk-not-saved")
                elif mode == "ok-pdf-upload":
                    res.set("state", "plan-completed-sdk-upload-saved-final-save-required")
                    res.set("sdkUploadSaveCount", "1")
                    res.set("uploadOutcome", "completed-sdk-observed")
                elif mode == "aborted-pdf-upload":
                    res.set("ok", "false")
                    res.set("state", "plan-failed-or-unknown")
                    res.set("sdkUploadSaveCount", "1")
                    res.set("uploadOutcome", "unknown-after-plan-attempt")
                    res.set("postDiffCompensation", "not-attempted")
                    ET.SubElement(res, "error").text = "Upload-Save-Nachweis abgebrochen"
                elif mode == "diff-unverified":
                    res.set("state", "plan-completed-sdk-not-saved")
                    res.set("diffVerified", "false")
                elif mode == "highlight-unverified":
                    res.set("state", "plan-completed-sdk-not-saved")
                    res.set("highlightDiffVerified", "false")
                elif mode == "diff-unknown":
                    res.set("state", "plan-completed-sdk-not-saved")
                    res.set("diffVerified", "indeterminate")
            else:
                fx.normal(cmd)
                return
            fx.send(cmd, res)

        fx.start(responder)
        fixed_now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        ev_file = fx.inputs / "archive-evidence.xml"
        ev_ts = datetime(2026, 12, 3, 11, 30, tzinfo=timezone.utc)
        ev_file.write_bytes(_archive_evidence_xml(fx.config, created=ev_ts, inspected=ev_ts))

        writer = PlanWriteTransport(fx.config, write_mode="CloudTestWrites", now_fn=lambda: fixed_now)
        srv = create_server(
            fx.config,
            toolsets="write",
            write_mode="CloudTestWrites",
            write_provider=lambda: (writer, {"session": fx.config.session}),
        )

        async with Client(srv) as client:
            # Case 1: Non-PDF plan (sdkSaveDuringApply=false)
            scenario.update({"sdk_save": "false", "apply_mode": "ok-clean", "native_req_id": uuid.uuid4().hex})
            prep1 = (await client.call_tool("prepare_write_plan", {"proposal_xml": '<proposal operation="apply-batch" />'})).structured_content
            self.assertIs(prep1["control"]["sdk_save_during_apply"], False)
            self.assertNotIn("save_warning", prep1["control"])
            self.assertIs(prep1["data"]["sdk_save_during_apply"], False)

            app1 = (await client.call_tool("apply_write_plan", {
                "plan_path": prep1["data"]["plan_path"],
                "expected_plan_sha256": prep1["data"]["plan_sha256"],
                "archive_evidence_path": str(ev_file),
            })).structured_content
            self.assertEqual(app1["control"]["outcome"], "success")
            self.assertIs(app1["control"]["sdk_save_during_apply"], False)
            self.assertEqual(app1["control"]["sdk_upload_save_count"], 0)
            self.assertEqual(app1["control"]["upload_outcome"], "none")
            self.assertIs(app1["control"]["requires_final_save"], True)
            self.assertIs(app1["control"]["remoteVerified"], False)
            self.assertEqual(app1["control"]["verification_scope"], "full")
            self.assertIs(app1["control"]["diff_verified"], True)
            self.assertIs(app1["control"]["highlight_diff_verified"], True)
            self.assertEqual(app1["control"]["native_request_id"], scenario["native_req_id"])

            # Case 2: PDF upload plan (sdkSaveDuringApply=true, sdkUploadSaveCount=1, final save still required)
            scenario.update({"sdk_save": "true", "apply_mode": "ok-pdf-upload", "native_req_id": uuid.uuid4().hex})
            prep2 = (await client.call_tool("prepare_write_plan", {"proposal_xml": '<proposal operation="import-record" />'})).structured_content
            self.assertIs(prep2["control"]["sdk_save_during_apply"], True)
            self.assertIn("save_warning", prep2["control"])
            self.assertIs(prep2["control"]["requires_final_save_after_apply"], True)

            app2 = (await client.call_tool("apply_write_plan", {
                "plan_path": prep2["data"]["plan_path"],
                "expected_plan_sha256": prep2["data"]["plan_sha256"],
                "archive_evidence_path": str(ev_file),
            })).structured_content
            self.assertEqual(app2["control"]["outcome"], "success")
            self.assertIs(app2["control"]["sdk_save_during_apply"], True)
            self.assertEqual(app2["control"]["sdk_upload_save_count"], 1)
            self.assertEqual(app2["control"]["upload_outcome"], "completed-sdk-observed")
            self.assertIs(app2["control"]["requires_final_save"], True)
            self.assertEqual(app2["control"]["bridge_state"], "plan-completed-sdk-upload-saved-final-save-required")
            self.assertIs(app2["control"]["remoteVerified"], False)

            # Case 3: Aborted PDF upload (ok=false, uploadOutcome=unknown-after-plan-attempt)
            scenario.update({"sdk_save": "true", "apply_mode": "aborted-pdf-upload", "native_req_id": uuid.uuid4().hex})
            prep3 = (await client.call_tool("prepare_write_plan", {"proposal_xml": '<proposal operation="import-record" />'})).structured_content
            app3_res = await client.call_tool("apply_write_plan", {
                "plan_path": prep3["data"]["plan_path"],
                "expected_plan_sha256": prep3["data"]["plan_sha256"],
                "archive_evidence_path": str(ev_file),
            })
            self.assertTrue(app3_res.is_error)
            app3 = app3_res.structured_content
            self.assertEqual(app3["control"]["outcome"], "failed-or-unknown")
            self.assertIs(app3["control"]["sdk_save_during_apply"], True)
            self.assertEqual(app3["control"]["sdk_upload_save_count"], 1)
            self.assertEqual(app3["control"]["upload_outcome"], "unknown-after-plan-attempt")
            self.assertEqual(app3["control"]["bridge_state"], "plan-failed-or-unknown")
            self.assertEqual(app3["control"]["verification_scope"], "unknown")
            self.assertIs(app3["control"]["remoteVerified"], False)
            self.assertIn("Upload-Save-Nachweis", app3["data"]["bridge_error"])

            # Case 4: P2-1 warning variants (diffVerified=false, highlightDiffVerified=false, unknown) + prepare_undo
            for mode, exp_scope, exp_dv, exp_hdv in (
                ("diff-unverified", "unverified", False, True),
                ("highlight-unverified", "partial-highlight-unexported", True, False),
                ("diff-unknown", "unknown", None, True),
            ):
                nid = uuid.uuid4().hex
                scenario.update({"sdk_save": "false", "apply_mode": mode, "native_req_id": nid})
                p_w = (await client.call_tool("prepare_write_plan", {"proposal_xml": '<proposal operation="add-pdf-highlight" />'})).structured_content
                a_w = (await client.call_tool("apply_write_plan", {
                    "plan_path": p_w["data"]["plan_path"],
                    "expected_plan_sha256": p_w["data"]["plan_sha256"],
                    "archive_evidence_path": str(ev_file),
                })).structured_content
                self.assertEqual(a_w["control"]["verification_scope"], exp_scope)
                self.assertIs(a_w["control"]["diff_verified"], exp_dv)
                self.assertIs(a_w["control"]["highlight_diff_verified"], exp_hdv)
                self.assertTrue(a_w["control"]["verification_warnings"])
                self.assertEqual(a_w["data"]["native_request_id"], nid)

                # Native journal ID directly usable in prepare_undo!
                undo_res = await client.call_tool("prepare_undo", {
                    "undo_operation": "undo-knowledge",
                    "undo_request_id": a_w["data"]["native_request_id"],
                })
                self.assertFalse(undo_res.is_error, undo_res.content)
                self.assertEqual(captured_undo_proposals[-1].get("undoRequestId"), nid)

    # ------------------------------------------------------------------
    # P2-2: Desktop .mcpb manifest accurately describes default read-only + optional writes
    # ------------------------------------------------------------------

    async def test_p2_2_desktop_manifest_matches_actual_unpacked_package_behavior(self):
        from tools.build import build_kit

        out_mcpb = self.root / "verify-rc7.mcpb"
        build_kit(REPO, out_mcpb)
        with zipfile.ZipFile(out_mcpb) as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        # Package identity stays stable for upgrades; display_name/description reflect reality accurately
        self.assertEqual(manifest["name"], "citavi-file-bridge-readonly")
        self.assertEqual(manifest["display_name"], "Citavi Bridge")
        self.assertNotEqual(manifest["display_name"], "Citavi Bridge – Read Only")
        self.assertTrue(manifest["tools_generated"])
        self.assertIn("Ab Werk liest die Erweiterung nur", manifest["description"])
        self.assertIn("CloudTestWrites", manifest["long_description"])
        self.assertIn("write", manifest["long_description"])

    # ------------------------------------------------------------------
    # P2-3 & P3-1: KnowledgeItemCategories with :position, bare IDs, multi-category,
    #              schema v2 rejection of stale v1 index, and unified FTS5/filter ß/SS search
    # ------------------------------------------------------------------

    def test_p2_3_and_p3_1_ki_categories_with_positions_schema_v2_and_fts_eszett(self):
        r1 = "11111111-1111-1111-1111-111111111111"
        p1 = "aaaa1111-1111-1111-1111-111111111111"
        c1 = "dddd1111-1111-1111-1111-111111111111"
        c2 = "dddd2222-2222-2222-2222-222222222222"
        ki_pos = "99991111-1111-1111-1111-111111111111"
        ki_bare = "99992222-2222-2222-2222-222222222222"
        ki_multi = "99993333-3333-3333-3333-333333333333"
        ki_uncat = "99994444-4444-4444-4444-444444444444"

        snap = f"""<?xml version="1.0" encoding="utf-8"?>
<CitaviExchangeData ConnectionIdentifier="cloud:rc7ki000000000000000000000000000000">
  <Persons>
    <Person id="{p1}"><FirstName>Groß</FirstName><LastName>Straße</LastName></Person>
  </Persons>
  <Categories>
    <Category id="{c1}"><Name>Öffentliches Recht</Name><Classification>1</Classification></Category>
    <Category id="{c2}"><Name>Verfassungsrecht</Name><Classification>2</Classification></Category>
  </Categories>
  <References>
    <Reference id="{r1}">
      <ReferenceType>Book</ReferenceType>
      <Title>Straßenverkehrsordnung</Title>
      <Year>2025</Year>
    </Reference>
  </References>
  <ReferenceAuthors><OnetoN>{r1};{p1}</OnetoN></ReferenceAuthors>
  <KnowledgeItems>
    <KnowledgeItem id="{ki_pos}">
      <ReferenceID>{r1}</ReferenceID>
      <CoreStatement>Mit Position</CoreStatement>
      <Text>Regel zur Straße.</Text>
    </KnowledgeItem>
    <KnowledgeItem id="{ki_bare}">
      <ReferenceID>{r1}</ReferenceID>
      <CoreStatement>Ohne Position</CoreStatement>
      <Text>Zweiter Eintrag.</Text>
    </KnowledgeItem>
    <KnowledgeItem id="{ki_multi}">
      <ReferenceID>{r1}</ReferenceID>
      <CoreStatement>Mehrfach zugeordnet</CoreStatement>
      <Text>Beide Kategorien.</Text>
    </KnowledgeItem>
    <KnowledgeItem id="{ki_uncat}">
      <ReferenceID>{r1}</ReferenceID>
      <CoreStatement>Wirklich unkategorisiert</CoreStatement>
      <Text>Keine Kategorie.</Text>
    </KnowledgeItem>
  </KnowledgeItems>
  <KnowledgeItemCategories>
    <OnetoN>{ki_pos};{c1}:0</OnetoN>
    <OnetoN>{ki_bare};{c1}</OnetoN>
    <OnetoN>{ki_multi};{c1}:1;{c2}:2.5</OnetoN>
  </KnowledgeItemCategories>
</CitaviExchangeData>
""".encode("utf-8")

        db = self.root / "ki-cats.sqlite3"
        build_index_from_snapshot(db, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(db, allowed_roots=(self.root,))

        # Tree counts, category filter, and list_uncategorized MUST all agree!
        _, tree = idx.list_categories_tree()
        by_id = {c["id"]: c for c in tree["categories"]}
        self.assertEqual(by_id[c1]["knowledge_item_count"], 3)
        self.assertEqual(by_id[c2]["knowledge_item_count"], 1)

        ctrl_c1, kis_c1 = idx.search_knowledge_items(category="öffentliches recht")
        self.assertEqual(ctrl_c1["total"], 3)
        self.assertEqual({k["id"] for k in kis_c1["knowledge_items"]}, {ki_pos, ki_bare, ki_multi})

        ctrl_c2, kis_c2 = idx.search_knowledge_items(category="verfassungsrecht")
        self.assertEqual(ctrl_c2["total"], 1)
        self.assertEqual(kis_c2["knowledge_items"][0]["id"], ki_multi)

        ctrl_u, uncat = idx.list_uncategorized(kind="knowledge_items")
        self.assertEqual(ctrl_u["total"], 1)
        self.assertEqual([k["id"] for k in uncat["items"]], [ki_uncat])

        # P3-1: Unified Unicode casefold across FTS5 full-text search AND field filters (Straße == STRASSE == strasse)
        self.assertEqual(idx.search_references(author="STRASSE")[0]["total"], 1)
        self.assertEqual(idx.search_references(query="STRASSE")[0]["total"], 1)
        self.assertEqual(idx.search_references(query="Straße")[0]["total"], 1)
        self.assertEqual(idx.search_references(query="strasse")[0]["total"], 1)
        self.assertEqual(idx.search_knowledge_items(query="STRASSE")[0]["total"], 1)
        self.assertEqual(idx.search_knowledge_items(query="Straße")[0]["total"], 1)

        # Schema v2 rejects stale schema v1 index fail-closed!
        self.assertEqual(INDEX_SCHEMA_VERSION, "5")
        conn_sql = sqlite3.connect(str(db))
        try:
            conn_sql.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
            conn_sql.commit()
        finally:
            conn_sql.close()
        with self.assertRaises(BridgeError) as ctx:
            idx.status()
        self.assertEqual(ctx.exception.code, "index-schema-mismatch")

    # ------------------------------------------------------------------
    # P2-4 & P2-5: EDITABLE_FIELDS 1:1 with bridge/CitaviBridge.cs.in Editable,
    #              and match_index=None vs 0 vs 1 in prepare_add_pdf_highlight
    # ------------------------------------------------------------------

    def test_p2_4_and_p2_5_editable_fields_match_bridge_and_highlight_match_index_zero(self):
        bridge_text = (REPO / "bridge/CitaviBridge.cs.in").read_text(encoding="utf-8-sig")
        m = re.search(r"static readonly string\[\] Editable\s*=\s*\{([^}]+)\};", bridge_text)
        self.assertIsNotNone(m, "Editable allowlist missing in bridge/CitaviBridge.cs.in")
        bridge_fields = frozenset(re.findall(r'"([^"]+)"', m.group(1)))
        self.assertEqual(EDITABLE_FIELDS, bridge_fields)
        self.assertIn("AccessDate", EDITABLE_FIELDS)
        self.assertIn("ShortTitle", EDITABLE_FIELDS)
        self.assertNotIn("Notes", EDITABLE_FIELDS)

        rid = "11111111-1111-1111-1111-111111111111"
        prop_ok = ET.fromstring(build_apply_batch_proposal(rid, "AccessDate", "2026-12-03"))
        self.assertEqual(prop_ok.find("change").get("field"), "AccessDate")
        for unsupported in ("Notes", "PageCount", "CustomField1", "SpecificField2", "LanguageCode"):
            with self.assertRaises(BridgeError) as ctx:
                build_apply_batch_proposal(rid, unsupported, "x")
            self.assertEqual(ctx.exception.code, "invalid-editable-field")

        # P2-5: distinguish match_index=None (omitted -> ambiguous) vs 0 (explicit first match) vs 1 (second match)
        ki_id = "99991111-1111-1111-1111-111111111111"
        loc_id = "33333333-3333-3333-3333-333333333333"
        h_none = ET.fromstring(build_add_pdf_highlight_proposal(ki_id, loc_id, search_text="Klausel")).find("highlight")
        self.assertNotIn("matchIndex", h_none.attrib)
        h_zero = ET.fromstring(build_add_pdf_highlight_proposal(ki_id, loc_id, search_text="Klausel", match_index=0)).find("highlight")
        self.assertEqual(h_zero.get("matchIndex"), "0")
        h_one = ET.fromstring(build_add_pdf_highlight_proposal(ki_id, loc_id, search_text="Klausel", match_index=1)).find("highlight")
        self.assertEqual(h_one.get("matchIndex"), "1")

    # ------------------------------------------------------------------
    # P2-6: Late Workspace/CLAUDE.md failure rollback AND mid-update crash recovery
    #       (verified with two kits & real Python interpreters when CITAVI_TEST_UV is set)
    # ------------------------------------------------------------------

    def test_p2_6_late_claude_md_failure_and_mid_update_crash_recovery(self):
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
        hints_b = kit_b / "src/citavi_bridge_mcp/hints.py"
        hints_b.write_text(hints_b.read_text(encoding="utf-8") + "\n# kit_b rc7 marker\n", encoding="utf-8")
        regenerate_manifests(kit_b)
        id_a = json.loads((kit_a / "kit-files.json").read_text())["kit_id"]
        id_b = json.loads((kit_b / "kit-files.json").read_text())["kit_id"]
        self.assertNotEqual(id_a, id_b)

        uv_env = os.environ.get("CITAVI_TEST_UV")
        cache_env = os.environ.get("CITAVI_TEST_UV_CACHE")
        use_real_envs = bool(uv_env and cache_env)
        uv_exe = Path(uv_env).resolve(strict=True) if use_real_envs else Path(sys.executable)

        conn = self.root / "conn-p2-6"
        if use_real_envs:
            shutil.copytree(Path(cache_env).resolve(strict=True), conn / "Cache/uv")

        # Initialize with kit_a
        subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                "setup.initialize(Path(sys.argv[1]), 'a' + '4'*32, 'RecoveryTest', Path(sys.argv[2]), "
                "root=Path(sys.argv[3]), sync_envs=(sys.argv[4]=='1'), offline=True)",
                str(conn), str(uv_exe), str(kit_a), "1" if use_real_envs else "0",
            ],
            cwd=kit_a,
            check=True,
        )
        before_machine = (conn / "machine.json").read_bytes()
        before_macro = (conn / "Citavi-Verbinden.cs").read_bytes()

        def assert_envs_match(kit_dir: Path, expected_id: str) -> None:
            if not use_real_envs:
                return
            for env_name in ("Python-Umgebung", "Desktop-Python"):
                py = conn / env_name / "Scripts" / "python.exe"
                proc = subprocess.run(
                    [str(py), "-B", "-c", "import host_adapter; print(host_adapter.kit_identity())"],
                    cwd=kit_dir, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{env_name} mismatch: {proc.stderr or proc.stdout}")
                self.assertEqual(proc.stdout.strip().splitlines()[-1], expected_id)

        assert_envs_match(kit_a, id_a)

        # (a) Late failure: remove Workspace/CLAUDE.md and fail its write inside update ->
        #     update to kit_b MUST fail and roll back ALL files AND BOTH Python environments to kit_a!
        claude_md = conn / "Workspace/CLAUDE.md"
        claude_md.unlink()
        late_fail_script = (
            "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path\n"
            "orig_pub = setup.publish_new\n"
            "def fail_claude_md(path, data, *a, **kw):\n"
            "    if Path(path).name == 'CLAUDE.md':\n"
            "        raise PermissionError('simulated late CLAUDE.md write failure')\n"
            "    return orig_pub(path, data, *a, **kw)\n"
            "setup.publish_new = fail_claude_md\n"
            "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=(sys.argv[3]=='1'), offline=True)\n"
        )
        fail_a = subprocess.run(
            [sys.executable, "-B", "-c", late_fail_script, str(conn), str(kit_b), "1" if use_real_envs else "0"],
            cwd=kit_b, capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(fail_a.returncode, 0)

        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
        self.assertEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)
        self.assertFalse(claude_md.exists())
        self.assertFalse((conn / "setup-transaction.json").exists())
        self.assertEqual(list(conn.glob("*.rollback-*")), [])
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        assert_envs_match(kit_a, id_a)

        # (b) Hard crash mid-update (os._exit right after overwriting Citavi-Verbinden.cs & syncing envs,
        #     before machine.json commits!):
        crash_script = (
            "import os, sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
            "orig = setup.replace_activation\n"
            "def crash_after_macro(path, data):\n"
            "    orig(path, data)\n"
            "    if path.name == 'Citavi-Verbinden.cs':\n"
            "        os._exit(99)\n"
            "setup.replace_activation = crash_after_macro\n"
            "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=(sys.argv[3]=='1'), offline=True)\n"
        )
        crashed = subprocess.run(
            [sys.executable, "-B", "-c", crash_script, str(conn), str(kit_b), "1" if use_real_envs else "0"],
            cwd=kit_b, capture_output=True, text=True, check=False,
        )
        self.assertEqual(crashed.returncode, 99)
        self.assertTrue((conn / "setup-transaction.json").is_file())
        self.assertNotEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)
        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)

        # Startup MUST fail closed (interrupted-setup-transaction) while crash state exists!
        probe_fail = subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys; sys.path.insert(0, 'src'); from pathlib import Path; import host_adapter; from citavi_bridge_mcp.safety import BridgeError\n"
                "try:\n"
                "    host_adapter.startup_context(sys.argv[1], root=Path(sys.argv[2]))\n"
                "    sys.exit(1)\n"
                "except BridgeError as exc:\n"
                "    print(exc.code)\n",
                str(conn), str(kit_a),
            ],
            cwd=kit_a, capture_output=True, text=True, check=True,
        )
        self.assertEqual(probe_fail.stdout.strip().splitlines()[-1], "interrupted-setup-transaction")

        # Recovery restores exact kit_a (all files + both real Python environments + 0 leftover backups)!
        rec_out = subprocess.run(
            [sys.executable, "-B", str(kit_a / "setup.py"), "recover", "--connection-dir", str(conn)],
            cwd=kit_a, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(rec_out.stdout.strip())["action"], "rolled-back")
        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
        self.assertEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)
        self.assertFalse((conn / "setup-transaction.json").exists())
        self.assertEqual(list(conn.glob("*.rollback-*")), [])
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        assert_envs_match(kit_a, id_a)

        # Clean retry of update to kit_b now succeeds end-to-end across all files & both interpreters!
        subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=(sys.argv[3]=='1'), offline=True)",
                str(conn), str(kit_b), "1" if use_real_envs else "0",
            ],
            cwd=kit_b, check=True,
        )
        self.assertEqual(json.loads((conn / "machine.json").read_bytes())["kit_id"], id_b)
        self.assertFalse((conn / "setup-transaction.json").exists())
        self.assertEqual(list(conn.glob("*.rollback-*")), [])
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        assert_envs_match(kit_b, id_b)


if __name__ == "__main__":
    unittest.main()
