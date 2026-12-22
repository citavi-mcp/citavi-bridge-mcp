"""Tests for v0.5.0 features:
- verify_archive_evidence: directory path -> newest .ctv6archive, outcome='success' (isError=False)
- rejected-before-mutation + <drift> parsing on compare_write_state / pre-mutation errors
- prepare_field_edits (multi-title/multi-field batch), Date field
- prepare_set_reference_periodical, prepare_rename_person (+abbreviation), prepare_merge_persons, prepare_import_record (InternetDocument)
- describe_write_schemas
- dynamic server name (Citavi Bridge (CloudOriginalWrites) vs Citavi Bridge (Read-Only))
- index staleness warning (>4h)
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mcp import Client

from citavi_bridge_mcp.archive_evidence import verify_and_write_archive_evidence
from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_proposals import (
    EDITABLE_FIELDS,
    WRITE_PROPOSAL_SCHEMAS,
    build_field_edits_proposal,
    build_import_record_proposal,
    build_merge_persons_proposal,
    build_rename_person_proposal,
    build_set_reference_periodical_proposal,
)
from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml
from fixtures import Fixture


REF1 = "11111111-1111-1111-1111-111111111111"
REF2 = "22222222-2222-2222-2222-222222222222"
REF3 = "33333333-3333-3333-3333-333333333333"
PER1 = "44444444-4444-4444-4444-444444444444"
PER2 = "55555555-5555-5555-5555-555555555555"
JOUR1 = "66666666-6666-6666-6666-666666666666"


def _make_archive(path: Path, project_name: str, ref_ids: list[str], created_utc: datetime) -> None:
    db_tmp = path.with_suffix(".ctv6")
    conn = sqlite3.connect(str(db_tmp))
    try:
        conn.execute('CREATE TABLE "Reference" (ID BLOB PRIMARY KEY, Title TEXT)')
        conn.execute('CREATE TABLE "Location" (ID BLOB PRIMARY KEY, ReferenceID BLOB, Address TEXT)')
        for rid in ref_ids:
            conn.execute('INSERT INTO "Reference" (ID, Title) VALUES (?, ?)', (uuid.UUID(rid).bytes_le, "Test"))
        conn.commit()
    finally:
        conn.close()
    db_bytes = db_tmp.read_bytes()
    db_tmp.unlink()
    info = json.dumps({
        "OriginalProjectName": project_name,
        "ArchiveDateTime": created_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
    }).encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("ArchiveInfo.json", info)
        zf.writestr(f"{project_name}.ctv6", db_bytes)


class V050ProposalsAndSchemasTests(unittest.TestCase):
    def test_date_is_editable_and_batch_proposal_works(self):
        self.assertIn("Date", EDITABLE_FIELDS)
        xml_text = build_field_edits_proposal([
            {"reference_id": REF1, "field": "Title", "value": "Neuer Titel"},
            {"reference_id": REF1, "field": "Year", "value": "2026"},
            {"reference_id": REF2, "field": "PageRange", "value": "12-34"},
            {"reference_id": REF2, "field": "Number", "value": "4"},
            {"reference_id": REF3, "field": "Date", "value": "2026-12-09"},
        ])
        root = ET.fromstring(xml_text)
        self.assertEqual(root.attrib["operation"], "apply-batch")
        changes = root.findall("change")
        self.assertEqual(len(changes), 5)
        self.assertEqual(changes[4].attrib["field"], "Date")
        self.assertEqual(changes[4].findtext("value"), "2026-12-09")

    def test_duplicate_field_in_batch_rejected(self):
        with self.assertRaises(BridgeError) as ctx:
            build_field_edits_proposal([
                {"reference_id": REF1, "field": "Title", "value": "A"},
                {"reference_id": REF1, "field": "Title", "value": "B"},
            ])
        self.assertEqual(ctx.exception.code, "duplicate-field-edit")

    def test_periodical_person_merge_and_import_proposals(self):
        p_xml = ET.fromstring(build_set_reference_periodical_proposal(REF1, JOUR1))
        self.assertEqual(p_xml.attrib["operation"], "set-reference-periodical")
        self.assertEqual(p_xml.find("relations").attrib["periodicalId"], JOUR1)

        r_xml = ET.fromstring(
            build_rename_person_proposal(PER1, "", "Bundesgericht", abbreviation="BGer", maximum_affected_references=30)
        )
        self.assertEqual(r_xml.attrib["operation"], "rename-person")
        self.assertEqual(r_xml.find("people").attrib["Abbreviation"], "BGer")

        m_xml = ET.fromstring(build_merge_persons_proposal(PER1, PER2))
        self.assertEqual(m_xml.attrib["operation"], "merge-persons")
        self.assertEqual(m_xml.find("people").attrib["sourceId"], PER1)
        self.assertEqual(m_xml.find("people").attrib["targetId"], PER2)

        imp_xml = ET.fromstring(
            build_import_record_proposal(
                "InternetDocument",
                {"Title": "Webquelle", "OnlineAddress": "https://example.org", "AccessDate": "2026-12-09", "Date": "2026-12-01"},
                authors=[{"last": "Muster", "first": "Max"}],
            )
        )
        self.assertEqual(imp_xml.attrib["operation"], "import-record")
        self.assertEqual(imp_xml.find("record").attrib["type"], "InternetDocument")
        self.assertEqual(imp_xml.find("record").attrib["metadataOnly"], "true")

    def test_write_proposal_schemas_present(self):
        self.assertIn("Date", WRITE_PROPOSAL_SCHEMAS["editable_fields"])
        self.assertIn("InternetDocument", WRITE_PROPOSAL_SCHEMAS["import_reference_types"])
        self.assertIn("apply-batch", WRITE_PROPOSAL_SCHEMAS["xml_examples"])


class V050ArchiveDirectoryTests(unittest.TestCase):
    def test_directory_path_picks_newest_archive(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            fixture = Fixture(root, cloud=True)
            self.addCleanup(fixture.close)
            inputs = fixture.inputs
            outputs = fixture.output
            snap = outputs / "snapshot.xml"
            snap.write_text(
                f'<?xml version="1.0" encoding="utf-8"?><CitaviExchangeData ConnectionIdentifier="{fixture.config.project_path}">'
                f'<References><Reference id="{REF1}"><Title>Test</Title></Reference></References></CitaviExchangeData>',
                encoding="utf-8",
            )
            now = datetime.now(timezone.utc)
            old_arc = inputs / "older.ctv6archive"
            new_arc = inputs / "newer.ctv6archive"
            _make_archive(old_arc, fixture.config.project_name, [REF2], now - timedelta(hours=2))  # wrong ref ID
            _make_archive(new_arc, fixture.config.project_name, [REF1], now - timedelta(minutes=5))  # matches snapshot
            import os
            os.utime(old_arc, (now.timestamp() - 3600, now.timestamp() - 3600))
            os.utime(new_arc, (now.timestamp(), now.timestamp()))

            res = verify_and_write_archive_evidence(
                fixture.config,
                archive_path=str(inputs),
                snapshot_or_plan_path=str(snap),
            )
            self.assertEqual(Path(res["archive_path"]).name, "newer.ctv6archive")
            self.assertTrue(Path(res["evidence_path"]).is_file())


class V050ServerAndTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-v050-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve(), cloud=True)
        self.fixture.manifest.set("planProtocol", "1")
        self.fixture.manifest.set("cloudMode", "CloudOriginalWrites")
        self.fixture.write_manifest()
        self.addCleanup(self.fixture.close)

    def _responder(self, cmd: ET.Element):
        op = cmd.get("operation", "")
        req_id = cmd.attrib["requestId"]
        res = self.fixture.response(cmd)
        if op == "compare-write-state":
            res.set("ok", "false")
            res.set("mutationAttempted", "false")
            res.set("failurePhase", "before-mutation")
            ET.SubElement(res, "error").text = "PLANABWEICHUNG: Nur Lesen; Abweichungen klaeren."
            drift = ET.SubElement(
                res,
                "drift",
                addedCount="1",
                removedCount="0",
                modifiedCount="1",
            )
            ET.SubElement(drift, "addedRef", id=REF2)
            ET.SubElement(drift, "modifiedRef", id=REF1, fields="Title,Year")
        elif op == "prepare-write-plan":
            prop = cmd.find("proposal")
            plan_op = prop.get("operation", "") if prop is not None else "apply-batch"
            plan_xml = (
                f'<?xml version="1.0" encoding="utf-8"?>'
                f'<writePlan schema="1" version="10.1-rc15" '
                f'projectKey="{self.fixture.config.project_key}" '
                f'projectPath="{self.fixture.config.project_path}" '
                f'originSession="{self.fixture.config.session}" '
                f'preparationRequestId="{req_id}" sdkSaveDuringApply="false">'
                f'<before><CitaviExchangeData ConnectionIdentifier="{self.fixture.config.project_path}"><References /></CitaviExchangeData></before>'
                f'<command operation="{plan_op}" requestId="a1b2c3d4" />'
                f'</writePlan>'
            ).encode("utf-8")
            dest = self.fixture.session / f"{req_id}.write-plan.xml"
            dest.write_bytes(plan_xml)
            res.set("planFile", str(dest))
            res.set("planSha256", hash_dotnet_outer_xml(plan_xml))
            res.set("state", "plan-prepared-no-project-mutation")
        elif op == "apply-write-plan":
            res.set("planSha256", cmd.get("planSha256", ""))
            res.set("planJournal", str(self.fixture.session / f"{req_id}.plan.journal.xml"))
        else:
            self.fixture.normal(cmd)
            return
        self.fixture.send(cmd, res)

    def test_server_name_reflects_write_mode(self):
        ro_server = create_server(self.fixture.config, toolsets="core", write_mode="readonly")
        wr_server = create_server(self.fixture.config, toolsets="core,write", write_mode="CloudOriginalWrites")
        self.assertEqual(ro_server.name, "Citavi Bridge (Read-Only)")
        self.assertEqual(wr_server.name, "Citavi Bridge (CloudOriginalWrites)")

    async def test_rejected_before_mutation_with_drift_and_describe_schemas(self):
        self.fixture.start(self._responder)
        server = create_server(self.fixture.config, toolsets="core,write", write_mode="CloudOriginalWrites")

        async with Client(server) as client:
            cmp_res = await client.call_tool("compare_write_state", {})
            self.assertTrue(cmp_res.is_error)
            ctrl = cmp_res.structured_content["control"]
            self.assertEqual(ctrl["outcome"], "rejected-before-mutation")
            self.assertEqual(ctrl["code"], "plan-drift-detected")
            self.assertTrue(ctrl["safe_to_retry_after_fix"])
            self.assertFalse(ctrl["project_mutated"])
            drift = cmp_res.structured_content["data"]["drift"]
            self.assertEqual(drift["added_count"], 1)
            self.assertEqual(drift["added_ref_ids"], [REF2])
            self.assertEqual(drift["modified_refs"][0]["fields"], ["Title", "Year"])

            sch_res = await client.call_tool("describe_write_schemas", {})
            self.assertFalse(sch_res.is_error)
            self.assertIn("Date", sch_res.structured_content["data"]["editable_fields"])

            # verify_archive_evidence returns outcome='success' (is_error=False)
            now = datetime.now(timezone.utc)
            snap = self.fixture.output / "snap-1.xml"
            snap.write_text(
                f'<?xml version="1.0" encoding="utf-8"?><CitaviExchangeData ConnectionIdentifier="{self.fixture.config.project_path}">'
                f'<References><Reference id="{REF1}"><Title>Test</Title></Reference></References></CitaviExchangeData>',
                encoding="utf-8",
            )
            arc = self.fixture.inputs / "backup.ctv6archive"
            _make_archive(arc, self.fixture.config.project_name, [REF1], now - timedelta(minutes=2))
            ev_res = await client.call_tool("verify_archive_evidence", {"archive_path": str(self.fixture.inputs)})
            self.assertFalse(ev_res.is_error)
            self.assertEqual(ev_res.structured_content["control"]["outcome"], "success")

            # prepare_field_edits works end-to-end
            prep = await client.call_tool("prepare_field_edits", {
                "edits": [
                    {"reference_id": REF1, "field": "Title", "value": "Neu"},
                    {"reference_id": REF1, "field": "Date", "value": "2026-12-09"},
                ],
            })
            self.assertFalse(prep.is_error)
            plan_path = prep.structured_content["data"]["plan_path"]
            plan_sha = prep.structured_content["data"]["plan_sha256"]

            # apply_write_plan can omit archive_evidence_path (uses 24h bridge anchor)
            app = await client.call_tool("apply_write_plan", {
                "plan_path": plan_path,
                "expected_plan_sha256": plan_sha,
            })
            self.assertFalse(app.is_error)
            self.assertFalse(app.structured_content["control"]["checkbox_auto_reset"])

    def test_index_stale_warning_when_older_than_4h(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            snap = root / "snap.xml"
            snap.write_text(
                f'<?xml version="1.0" encoding="utf-8"?><CitaviExchangeData ConnectionIdentifier="cloud:h1">'
                f'<References><Reference id="{REF1}" ReferenceType="Book"><Title>Test</Title></Reference></References></CitaviExchangeData>',
                encoding="utf-8",
            )
            idx_path = root / "idx.sqlite3"
            build_index_from_snapshot(
                idx_path,
                snap.read_bytes(),
                allowed_roots=(root,),
                project_name="Test",
            )
            idx = SnapshotIndex(idx_path, allowed_roots=(root,), expected_project_matcher=lambda cid: True)
            # Backdate indexed_utc by 6 hours
            old_ts = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat().replace("+00:00", "Z")
            conn = sqlite3.connect(str(idx_path))
            try:
                conn.execute("UPDATE meta SET value = ? WHERE key = 'indexed_utc'", (old_ts,))
                conn.commit()
            finally:
                conn.close()
            ctrl, _ = idx.status()
            self.assertTrue(ctrl.get("index_stale"))
            self.assertIn("sync_index", ctrl.get("index_stale_warning", ""))


if __name__ == "__main__":
    unittest.main()
