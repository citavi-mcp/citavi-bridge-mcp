"""Unit and MCP integration tests for double-gated 2-step PlanWriteTransport (Stufe 2d)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_transport import (
    ALLOWED_PLAN_OPERATIONS,
    PlanWriteTransport,
    hash_dotnet_outer_xml,
    validate_archive_evidence,
)
from fixtures import Fixture

CLOUD_PATH = "cloud:a123456789012345678901234567890123"


def _archive_evidence_xml(config, *, created: datetime, inspected: datetime, crc_ok: str = "true") -> bytes:
    c_str = created.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    i_str = inspected.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<archiveEvidence schema="1" projectKey="{config.project_key}" '
        f'projectPath="{config.project_path}" projectName="{config.project_name}" '
        f'archiveCreatedUtc="{c_str}" inspectedUtc="{i_str}" '
        f'referenceIdsVerified="true" attachmentMappingVerified="true" crcVerified="{crc_ok}" />'
    ).encode("utf-8")


class WriteTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-ts2d-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve(), cloud=True)
        self.fixture.manifest.set("planProtocol", "1")
        self.fixture.manifest.set("cloudMode", "CloudTestWrites")
        self.fixture.write_manifest()
        self.addCleanup(self.fixture.close)
        self.now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)

    def _responder(self, cmd: ET.Element):
        op = cmd.get("operation")
        req_id = cmd.attrib["requestId"]
        res = self.fixture.response(cmd)
        if op == "prepare-write-plan":
            prop = cmd.find("proposal")
            assert prop is not None
            plan_op = prop.get("operation", "")
            plan_xml = (
                f'<?xml version="1.0" encoding="utf-8"?>'
                f'<writePlan schema="1" version="10.1-rc15" '
                f'projectKey="{self.fixture.config.project_key}" '
                f'projectPath="{self.fixture.config.project_path}" '
                f'originSession="{self.fixture.config.session}" '
                f'preparationRequestId="{req_id}" sdkSaveDuringApply="false">'
                f'<before><CitaviExchangeData ConnectionIdentifier="{self.fixture.config.project_path}"><References /></CitaviExchangeData></before>'
                f'<command operation="{plan_op}" requestId="{uuid.uuid4().hex}" />'
                f'</writePlan>'
            ).encode("utf-8")
            dest = self.fixture.session / f"{req_id}.write-plan.xml"
            dest.write_bytes(plan_xml)
            sha = hash_dotnet_outer_xml(plan_xml)
            res.set("planFile", str(dest))
            res.set("planSha256", sha)
            res.set("state", "plan-prepared-no-project-mutation")
        elif op == "apply-write-plan":
            assert cmd.find("writePlan") is not None
            assert cmd.find("archiveEvidence") is not None
            res.set("planSha256", cmd.get("planSha256", ""))
            res.set("planJournal", str(self.fixture.session / f"{req_id}.plan.journal.xml"))
            res.set("state", "plan-target-verified-save-required")
            res.set("saveRequired", "true")
            res.set("diffVerified", "true")
            res.set("highlightDiffVerified", "true")
        elif op == "save":
            res.set("saved", "true")
            res.set("verification", "local-sqlite" if self.fixture.config.project_type == "DesktopSQLite" else "cloud-sdk")
            res.set("remoteVerified", "false")
        elif op == "rebaseline-write-state":
            assert cmd.find("archiveEvidence") is not None
            snap = self.fixture.session / f"{req_id}.rebaseline-snapshot.xml"
            snap.write_bytes(b"<CitaviExchangeData><References/></CitaviExchangeData>")
            res.set("state", "rebaselined")
            res.set("file", str(snap))
        else:
            self.fixture.normal(cmd)
            return
        self.fixture.send(cmd, res)

    async def test_double_gate_prevents_write_registration_unless_both_enabled(self):
        # Gate 1 only (toolsets="write", write_mode="readonly") -> ZERO write tools!
        s1 = create_server(self.fixture.config, toolsets="write", write_mode="readonly")
        async with Client(s1) as client:
            names1 = {t.name for t in (await client.list_tools()).tools}
            self.assertFalse(names1 & {"prepare_write_plan", "apply_write_plan", "save_project", "rebaseline_write_state"})

        # Gate 2 only (toolsets="core", write_mode="CloudTestWrites") -> ZERO write tools!
        s2 = create_server(self.fixture.config, toolsets="core", write_mode="CloudTestWrites")
        async with Client(s2) as client:
            names2 = {t.name for t in (await client.list_tools()).tools}
            self.assertFalse(names2 & {"prepare_write_plan", "apply_write_plan", "save_project", "rebaseline_write_state"})

        # Direct readonly transport refuses all write calls with 0 published requests
        ro = PlanWriteTransport(self.fixture.config, write_mode="readonly")
        with self.assertRaises(BridgeError) as ctx:
            ro.prepare_write_plan('<proposal operation="assign-keywords" />')
        self.assertEqual(ctx.exception.code, "write-mode-not-authorized")
        self.assertEqual(self.fixture.requests, [])

    async def test_only_targeted_attachment_removal_is_an_explicit_delete_operation(self):
        self.assertEqual(
            {op for op in ALLOWED_PLAN_OPERATIONS if "delete" in op or "remove" in op},
            {"remove-attachment"},
        )
        writer = PlanWriteTransport(self.fixture.config, write_mode="CloudTestWrites", now_fn=lambda: self.now)
        for bad_op in ("delete-reference", "delete-knowledge-item", "delete-task", "remove-category", "save"):
            with self.subTest(bad_op=bad_op):
                with self.assertRaises(BridgeError) as ctx:
                    writer.prepare_write_plan(f'<proposal operation="{bad_op}" />')
                self.assertEqual(ctx.exception.code, "operation-not-allowed-in-write-plan")
                self.assertEqual(ctx.exception.outcome, "rejected-before-publication")
        self.assertEqual(self.fixture.requests, [])

    async def test_archive_evidence_validation_rejects_stale_future_and_invalid(self):
        cfg = self.fixture.config
        fresh = _archive_evidence_xml(cfg, created=self.now - timedelta(hours=2), inspected=self.now - timedelta(hours=1))
        self.assertTrue(validate_archive_evidence(fresh, cfg, now=self.now).startswith(b"<archiveEvidence"))

        stale = _archive_evidence_xml(cfg, created=self.now - timedelta(hours=24, seconds=1), inspected=self.now - timedelta(minutes=5))
        with self.assertRaises(BridgeError) as ctx:
            validate_archive_evidence(stale, cfg, now=self.now)
        self.assertEqual(ctx.exception.code, "archive-evidence-stale")

        future = _archive_evidence_xml(cfg, created=self.now + timedelta(minutes=1), inspected=self.now + timedelta(minutes=2))
        with self.assertRaises(BridgeError) as ctx2:
            validate_archive_evidence(future, cfg, now=self.now)
        self.assertEqual(ctx2.exception.code, "archive-evidence-stale")

        bad_crc = _archive_evidence_xml(cfg, created=self.now - timedelta(hours=1), inspected=self.now, crc_ok="false")
        with self.assertRaises(BridgeError) as ctx3:
            validate_archive_evidence(bad_crc, cfg, now=self.now)
        self.assertEqual(ctx3.exception.code, "archive-evidence-invalid")

    async def test_full_2step_prepare_apply_save_rebaseline_and_rejection_guards(self):
        await self._roundtrip("CloudTestWrites")

    @unittest.skipUnless(os.name == "nt", "Windows local project path")
    async def test_local_2step_prepare_apply_save_rebaseline_and_rejection_guards(self):
        project_dir = tempfile.TemporaryDirectory(prefix="project-")
        self.addCleanup(project_dir.cleanup)
        project = Path(project_dir.name).resolve() / "project" / "Werk.ctv6"
        project.parent.mkdir()
        project.write_bytes(b"simulated project path")
        self.fixture.config = replace(self.fixture.config, project_type="DesktopSQLite", project_path=str(project))
        self.fixture.manifest.attrib.update(projectType="DesktopSQLite", projectPath=str(project), cloudMode="LocalWrites")
        self.fixture.write_manifest()
        await self._roundtrip("LocalWrites")

    async def _roundtrip(self, mode):
        self.fixture.start(self._responder)
        writer = PlanWriteTransport(self.fixture.config, write_mode=mode, now_fn=lambda: self.now)
        server = create_server(
            self.fixture.config,
            toolsets="write",
            write_mode=mode,
            write_provider=lambda: (writer, {"session": self.fixture.config.session}),
        )

        fresh_ev = self.fixture.inputs / "fresh-evidence.xml"
        fresh_ev.write_bytes(_archive_evidence_xml(
            self.fixture.config,
            created=self.now - timedelta(hours=1),
            inspected=self.now - timedelta(minutes=10),
        ))
        stale_ev = self.fixture.inputs / "stale-evidence.xml"
        stale_ev.write_bytes(_archive_evidence_xml(
            self.fixture.config,
            created=self.now - timedelta(hours=25),
            inspected=self.now - timedelta(hours=1),
        ))

        async with Client(server) as client:
            listing = await client.list_tools()
            names = {t.name for t in listing.tools}
            self.assertTrue({"prepare_change", "apply_write_plan", "save_project", "rebaseline_write_state"}.issubset(names))
            for tool in listing.tools:
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertIsNotNone(tool.output_schema)
            self.assertEqual(
                {tool.name for tool in listing.tools if tool.annotations.destructive_hint},
                {"prepare_remove_attachment", "apply_write_plan", "save_project", "rebaseline_write_state",
                 "run_pdf_import_batch", "make_change"},
            )

            # Step 1: prepare_write_plan (no project mutation)
            prep = await client.call_tool("prepare_write_plan", {
                "proposal_xml": '<proposal operation="assign-keywords"><target /></proposal>',
                "name": "kw-plan",
            })
            self.assertFalse(prep.is_error, prep.content)
            self.assertFalse(prep.structured_content["control"]["adapter_read_only"])
            self.assertEqual(prep.structured_content["control"]["state"], "plan-prepared-no-project-mutation")
            plan_path = prep.structured_content["data"]["plan_path"]
            plan_sha = prep.structured_content["data"]["plan_sha256"]
            self.assertTrue(Path(plan_path).is_file())

            # Negative guard A: wrong SHA-256 rejected BEFORE publication (0 new requests)
            req_count = len(self.fixture.requests)
            bad_sha = await client.call_tool("apply_write_plan", {
                "plan_path": plan_path,
                "expected_plan_sha256": "0" * 64,
                "archive_evidence_path": str(fresh_ev),
            })
            self.assertTrue(bad_sha.is_error)
            self.assertEqual(bad_sha.structured_content["control"]["code"], "plan-hash-mismatch")
            self.assertEqual(bad_sha.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertEqual(len(self.fixture.requests), req_count)

            # Negative guard B: non-existent archive evidence path rejected BEFORE publication
            no_ev = await client.call_tool("apply_write_plan", {
                "plan_path": plan_path,
                "expected_plan_sha256": plan_sha,
                "archive_evidence_path": str(self.fixture.inputs / "does-not-exist.xml"),
            })
            self.assertTrue(no_ev.is_error)
            self.assertEqual(no_ev.structured_content["control"]["code"], "invalid-input-file")
            self.assertEqual(len(self.fixture.requests), req_count)

            # Negative guard C: stale >=24h archive rejected BEFORE publication
            old_ev = await client.call_tool("apply_write_plan", {
                "plan_path": plan_path,
                "expected_plan_sha256": plan_sha,
                "archive_evidence_path": str(stale_ev),
            })
            self.assertTrue(old_ev.is_error)
            self.assertEqual(old_ev.structured_content["control"]["code"], "archive-evidence-stale")
            self.assertEqual(len(self.fixture.requests), req_count)

            # Negative guard D: crafted writePlan with delete operation rejected BEFORE publication
            evil_plan = self.fixture.inputs / "evil-delete-plan.xml"
            evil_bytes = (
                f'<?xml version="1.0" encoding="utf-8"?>'
                f'<writePlan schema="1" projectKey="{self.fixture.config.project_key}" '
                f'projectPath="{self.fixture.config.project_path}" '
                f'originSession="{self.fixture.config.session}">'
                f'<command operation="delete-reference" /></writePlan>'
            ).encode("utf-8")
            evil_plan.write_bytes(evil_bytes)
            evil_sha = hash_dotnet_outer_xml(evil_bytes)
            evil_res = await client.call_tool("apply_write_plan", {
                "plan_path": str(evil_plan),
                "expected_plan_sha256": evil_sha,
                "archive_evidence_path": str(fresh_ev),
            })
            self.assertTrue(evil_res.is_error)
            self.assertEqual(evil_res.structured_content["control"]["code"], "operation-not-allowed-in-write-plan")
            self.assertEqual(len(self.fixture.requests), req_count)

            # Step 2: apply_write_plan with valid SHA-256 + fresh <24h archive evidence
            applied = await client.call_tool("apply_write_plan", {
                "plan_path": plan_path,
                "expected_plan_sha256": plan_sha,
                "archive_evidence_path": str(fresh_ev),
            })
            self.assertFalse(applied.is_error, applied.content)
            self.assertTrue(applied.structured_content["control"]["applied"])
            self.assertTrue(applied.structured_content["control"]["requires_separate_save"])
            self.assertFalse(applied.structured_content["control"]["remoteVerified"])
            self.assertEqual(applied.structured_content["control"]["bridge_state"], "plan-target-verified-save-required")
            self.assertEqual(applied.structured_content["data"]["apply_outcome"], "target-verified-save-required")
            self.assertEqual(applied.structured_content["data"]["next_action"], "save_project")
            self.assertIs(applied.structured_content["data"]["saved"], False)

            # Step 3: separate explicit save_project
            saved = await client.call_tool("save_project", {
                "plan_sha256": plan_sha,
                "archive_evidence_path": str(fresh_ev),
            })
            self.assertFalse(saved.is_error, saved.content)
            self.assertTrue(saved.structured_content["control"]["saved"])
            self.assertFalse(saved.structured_content["control"]["remoteVerified"])

            # Step 4: rebaseline_write_state with fresh archive
            rebased = await client.call_tool("rebaseline_write_state", {
                "archive_evidence_path": str(fresh_ev),
            })
            self.assertFalse(rebased.is_error, rebased.content)
            self.assertTrue(rebased.structured_content["control"]["rebaselined"])

            # Undo proposal is also accepted
            undo_prep = await client.call_tool("prepare_write_plan", {
                "proposal_xml": '<proposal operation="undo-organize" />',
                "name": "undo-plan",
            })
            self.assertFalse(undo_prep.is_error, undo_prep.content)

    def test_machine_settings_enforces_write_mode_consistency(self):
        import sys
        repo_root = str(Path(__file__).resolve().parents[1])
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        import host_adapter as host
        kit_id = host.kit_identity()
        conn = Path(self.temp.name).resolve() / "conn"
        conn.mkdir()
        base = {
            "schema": 1,
            "kit_id": kit_id,
            "project_type": "DesktopCloud",
            "read_only": True,
            "project_name": "TestProj",
            "cloud_id": CLOUD_PATH[6:],
            "bridge_root": str(conn / "bridge-data"),
            "input_roots": [str(self.fixture.inputs)],
            "uv_executable": sys.executable,
        }
        # Valid default readonly
        (conn / "machine.json").write_text(json.dumps(base), encoding="utf-8")
        self.assertEqual(host.machine_settings(conn, kit_id)["read_only"], True)

        # Valid explicit CloudTestWrites with read_only=False (requires CitaviBridgeTest- prefix)
        (conn / "machine.json").write_text(
            json.dumps({**base, "project_name": "CitaviBridgeTest-Proj", "read_only": False, "write_mode": "CloudTestWrites"}),
            encoding="utf-8",
        )
        self.assertEqual(host.machine_settings(conn, kit_id)["write_mode"], "CloudTestWrites")

        # Contradictions MUST fail closed
        for bad in (
            {**base, "read_only": True, "write_mode": "CloudTestWrites"},
            {**base, "read_only": False, "write_mode": "readonly"},
            {**base, "read_only": False, "write_mode": "UnknownMode"},
            {**base, "read_only": False, "write_mode": "LocalTest", "project_type": "DesktopCloud"},
        ):
            (conn / "machine.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(BridgeError) as ctx:
                host.machine_settings(conn, kit_id)
            self.assertEqual(ctx.exception.code, "machine-settings-mismatch")


if __name__ == "__main__":
    unittest.main()
