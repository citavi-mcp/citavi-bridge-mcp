"""Real MCP requests, isolated file responder and ZIP/SQLite evidence. No live project."""
import asyncio
from datetime import datetime, timezone, timedelta
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from mcp import Client
from fixtures import Fixture
from test_v050_features import _make_archive, REF1, REF2, REF3
from citavi_bridge_mcp import rebaseline
from citavi_bridge_mcp.config import BRIDGE_RELEASE
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.write_transport import PlanWriteTransport, _parse_drift


class Jobs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fx = f = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(f.close)
        self.release = threading.Event()
        self.release.set()
        self.addCleanup(self.release.set)
        f.manifest.attrib.update(planProtocol="1", cloudMode="CloudTestWrites", bridgeVersion=BRIDGE_RELEASE)
        f.write_manifest()
        self.log, self.ops = [], []
        self.pdf = True
        self.doc = (f'<CitaviExchangeData ConnectionIdentifier="{f.config.project_path}">'
                    f'<References><Reference id="{REF1}"><Title>Test</Title></Reference></References>'
                    '</CitaviExchangeData>').encode()
        f.start(self.respond)

    def server(self):
        return create_server(self.fx.config, toolsets="core,write", write_mode="CloudTestWrites",
                             job_audit=lambda event, **data: self.log.append((event, data)))

    def respond(self, cmd):
        f = self.fx
        op = cmd.get("operation")
        self.ops.append(op)
        reply = f.response(cmd)
        rid = cmd.get("requestId")
        if op == "status":
            reply.attrib.update(name=f.config.project_name, type=f.config.project_type, writes="true",
                                writeSelected="true", dirty="false", total="1", safetyMissing="false",
                                pdfReadAllowed=str(self.pdf).lower(), comparisonRequired="false",
                                permanentSaveBlocked="false", bridgeRelease=BRIDGE_RELEASE)
        elif op in ("create-archive", "snapshot"):
            snap = f.session / (rid + ".snapshot.xml")
            snap.write_bytes(self.doc)
            if op == "create-archive":
                self.release.wait(15)
                path = f.inputs / (rid + ".ctv6archive")
                _make_archive(path, f.config.project_name, [REF1], datetime.now(timezone.utc))
                reply.attrib.update(file=str(path), snapshotFile=str(snap),
                                    sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            else:
                reply.set("file", str(snap))
        elif op == "rebaseline-write-state":
            self.assertIsNotNone(cmd.find("archiveEvidence"))
            snap = f.session / (rid + ".rebaseline-snapshot.xml")
            snap.write_bytes(self.doc)
            reply.attrib.update(file=str(snap), state="rebaselined", checkboxAutoReset="false")
        else:
            return f.normal(cmd)
        f.send(cmd, reply)

    async def finish(self, client):
        for _ in range(200):
            resp = (await client.call_tool("bridge_status", {})).structured_content
            job = resp["data"]["rebaseline_job"]
            if job["state"] != "running":
                return resp["control"], job
            await asyncio.sleep(.03)
        self.fail("job did not finish")

    async def test_status_retries_transient_read_lock_but_rejects_persistent_lock(self):
        self.release.clear()
        async with Client(self.server()) as client:
            started = (await client.call_tool("rebaseline_write_state", {})).structured_content["data"]
            try:
                original = rebaseline.read_bytes
                attempts = []
                def locked(path, limit):
                    attempts.append(path)
                    if len(attempts) <= 2:
                        raise PermissionError("sharing violation during replacement")
                    return original(path, limit)

                with patch.object(rebaseline, "read_bytes", side_effect=locked):
                    reply = (await client.call_tool("bridge_status", {})).structured_content
                self.assertEqual(reply["data"]["rebaseline_job"]["job_id"], started["job_id"])
                self.assertFalse(reply["control"]["write_ready"])
                self.assertEqual(len(attempts), 3)
                with patch.object(rebaseline, "read_bytes", side_effect=PermissionError) as blocked:
                    denied = (await client.call_tool("bridge_status", {})).structured_content
                self.assertEqual(denied["control"]["code"], "invalid-rebaseline-job")
                self.assertFalse(denied["control"]["write_ready"])
                self.assertEqual(blocked.call_count, 5)
            finally:
                self.release.set()
                _, job = await self.finish(client)
            self.assertEqual(job["state"], "completed")
            self.assertEqual(self.ops.count("create-archive"), 1)
            self.assertEqual(self.ops.count("rebaseline-write-state"), 1)
            self.assertEqual(len(self.log), 1)

    async def test_fast_join_and_completion_after_starter_disconnects(self):
        self.release.clear()
        async with Client(self.server()) as client:
            first = await asyncio.wait_for(client.call_tool("rebaseline_write_state", {}), timeout=4)
            self.assertFalse(first.is_error, first.structured_content)
            start = first.structured_content["data"]
            self.assertEqual(start["state"], "running")
        async with Client(self.server()) as client:
            second = await client.call_tool("rebaseline_write_state", {})
            self.assertEqual(start["job_id"], second.structured_content["data"]["job_id"])
            status = (await client.call_tool("bridge_status", {})).structured_content
            self.assertFalse(status["control"]["write_ready"])
            self.assertEqual(status["control"]["index_expected_schema_version"], 5)
            self.assertFalse(status["control"]["index_schema_current"])
            self.assertEqual(status["data"]["rebaseline_job"]["phase"], "creating-archive")
            conflict = await client.call_tool("rebaseline_write_state", {"clear_permanent_save_block": True})
            self.assertTrue(conflict.is_error)
            self.release.set()
            ctrl, job = await self.finish(client)
            self.assertEqual(job["state"], "completed", job)
            self.assertTrue(job["result"]["control"]["rebaselined"])
            self.assertTrue(ctrl["write_ready"], ctrl)
            self.assertEqual(self.ops.count("create-archive"), 1)
            self.assertEqual(self.ops.count("rebaseline-write-state"), 1)
            self.assertEqual(len(self.log), 1)
            self.assertEqual(self.log[0][1]["job_id"], start["job_id"])

    def interrupted(self, age=0):
        f = self.fx
        transport = PlanWriteTransport(f.config, write_mode="CloudTestWrites")
        snap = f.output / "base.xml"
        snap.write_bytes(self.doc)
        path = f.inputs / "previous.ctv6archive"
        _make_archive(path, f.config.project_name, [REF1], datetime.now(timezone.utc) - timedelta(seconds=age))
        proof = transport.verify_archive_evidence(str(path), snapshot_or_plan_path=str(snap))["data"]
        rebaseline._write(f.config, dict(session=f.config.session, clear_block=False, state="running",
                                         started=time.time(), job_id="a"*32, phase="rebaselining",
                                         candidate=proof))
        self.assertEqual(rebaseline.status(f.config)["state"], "interrupted")

    async def test_resume_reverifies_archive_and_fresh_snapshot(self):
        self.interrupted()
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            _, job = await self.finish(client)
        self.assertEqual(job["state"], "completed", job)
        self.assertTrue(job["result"]["data"]["archive_reused"])
        self.assertIn("snapshot", self.ops)
        self.assertNotIn("create-archive", self.ops)

    async def test_changed_snapshot_gets_own_archive(self):
        self.interrupted()
        self.doc = self.doc.replace(b">Test<", b">Changed<")
        await self.assert_new_archive()

    async def test_expired_candidate_gets_own_archive(self):
        self.interrupted(age=320)
        await self.assert_new_archive()

    async def assert_new_archive(self):
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            _, job = await self.finish(client)
        self.assertEqual(job["state"], "completed", job)
        self.assertFalse(job["result"]["data"]["archive_reused"])
        self.assertEqual(self.ops.count("create-archive"), 1)

    async def test_revoked_pdf_gate_stops_resume_and_audits_error(self):
        self.interrupted()
        self.pdf = False
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            _, job = await self.finish(client)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["result"]["control"]["code"], "pdf-read-disabled")
        self.assertNotIn("rebaseline-write-state", self.ops)
        self.assertEqual(len(self.log), 1)

    async def test_tampered_archive_cannot_resume(self):
        self.interrupted()
        (self.fx.inputs / "previous.ctv6archive").write_bytes(b"broken")
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            _, job = await self.finish(client)
        self.assertEqual(job["state"], "failed")
        self.assertNotIn("rebaseline-write-state", self.ops)

    def test_link_drift_includes_old_and_new_members(self):
        node = ET.fromstring(f'<drift addedCount="0" removedCount="0" modifiedCount="0">'
                             f'<changedSection name="ReferenceReferences" modifiedIds="{REF1}" modifiedCount="1">'
                             f'<link parentId="{REF1}" before="{REF2};{REF3}" after="{REF3}"/>'
                             '</changedSection></drift>')
        change = _parse_drift(node, {})["changed_sections"][0]
        self.assertEqual(change["links"], [{"parent_id": REF1, "before": [REF2, REF3], "after": [REF3]}])
        node[0][0].set("parentId", REF3)
        with self.assertRaises(BridgeError):
            _parse_drift(node, {})
