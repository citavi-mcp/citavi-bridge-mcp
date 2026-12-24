"""Regression tests closing all 4 P1 and 2 P2 findings from the mcp-0.3.0-rc2 review (mcp-0.3.0-rc3)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bootstrap
from fixtures import activate_fixture, read_claimed
import host_adapter as host
import setup
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION, BRIDGE_RELEASE
from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError, ClientLock
from citavi_bridge_mcp.write_transport import (
    PlanWriteTransport,
    dotnet_outer_xml_bytes,
    hash_dotnet_outer_xml,
    strip_xml_prolog,
)
from fixtures import Fixture

PARENT_ID = "10101010-1010-1010-1010-101010101010"
CONTRIB_ID = "20202020-2020-2020-2020-202020202020"
PERSON_ED = "30303030-3030-3030-3030-303030303030"
PERSON_AU = "40404040-4040-4040-4040-404040404040"
PUB_ID = "50505050-5050-5050-5050-505050505050"


def _alive(_pid):
    return "alive", datetime(2000, 1, 1, tzinfo=timezone.utc)


def _fresh_archive_xml(config, now: datetime) -> bytes:
    c = (now - timedelta(hours=1)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    i = (now - timedelta(minutes=5)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<archiveEvidence schema="1" projectKey="{config.project_key}" '
        f'projectPath="{config.project_path}" projectName="{config.project_name}" '
        f'archiveCreatedUtc="{c}" inspectedUtc="{i}" '
        f'referenceIdsVerified="true" attachmentMappingVerified="true" crcVerified="true" />'
    ).encode("utf-8")


class Rc3ReviewRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rc3-reg-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # P1-1: Plan-Hash compatibility with .NET XmlElement.OuterXml + wire &#xD;
    # ------------------------------------------------------------------

    def test_p1_1_dotnet_outer_xml_hash_matches_net_with_cr_lf_umlauts_and_whitespace(self):
        plan_bytes = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<writePlan schema="1" attr="a&#xD;&#xA;&#x9;&quot;\'&lt;&gt;&amp;">\n'
            '  <before>\n'
            '    <PageCount>&lt;c&gt;18&lt;/c&gt;&#xD;\n&lt;in&gt;true&lt;/in&gt;</PageCount>\n'
            '    <Title>Umlaute: äöüÄÖÜß "Zitat" \'einfach\' &amp; Leerraum   </Title>\n'
            '    <EmptySelf />\n'
            '    <EmptyExplicit></EmptyExplicit>\n'
            '  </before>\n'
            '  <command operation="assign-keywords" />\n'
            '</writePlan>\n'
        ).encode("utf-8")

        outer = dotnet_outer_xml_bytes(plan_bytes).decode("utf-8")
        self.assertIn("<PageCount>&lt;c&gt;18&lt;/c&gt;\r\n&lt;in&gt;true&lt;/in&gt;</PageCount>", outer)
        self.assertIn('attr="a&#xD;&#xA;\t&quot;\'&lt;&gt;&amp;"', outer)
        self.assertIn("<EmptySelf />", outer)
        self.assertIn("<EmptyExplicit></EmptyExplicit>", outer)
        self.assertIn('Umlaute: äöüÄÖÜß "Zitat" \'einfach\' &amp; Leerraum   ', outer)

        # Wire representation MUST preserve &#xD; so .NET LoadXml keeps CR intact!
        wire = strip_xml_prolog(plan_bytes).decode("utf-8")
        self.assertIn("&#xD;\n", wire)

        # Modifying a single byte changes the hash.
        tampered = plan_bytes.replace(b"18", b"19", 1)
        self.assertNotEqual(hash_dotnet_outer_xml(plan_bytes), hash_dotnet_outer_xml(tampered))

        # On Windows, verify directly against real .NET XmlDocument(PreserveWhitespace=true).DocumentElement.OuterXml!
        ps = shutil.which("powershell.exe") or shutil.which("pwsh")
        if os.name == "nt" and ps:
            plan_file = self.root / "roundtrip.write-plan.xml"
            plan_file.write_bytes(plan_bytes)
            script = (
                "$d = [xml]::new(); $d.PreserveWhitespace = $true; "
                f"$d.Load('{plan_file}'); "
                "$b = [Text.Encoding]::UTF8.GetBytes($d.DocumentElement.OuterXml); "
                "$s = [Security.Cryptography.SHA256]::Create().ComputeHash($b); "
                "Write-Output (([BitConverter]::ToString($s) -replace '-', '').ToLowerInvariant())"
            )
            proc = subprocess.run([ps, "-NoProfile", "-Command", script], capture_output=True, text=True, check=True)
            dotnet_sha = proc.stdout.strip().splitlines()[-1].strip()
            self.assertEqual(hash_dotnet_outer_xml(plan_bytes), dotnet_sha)

            # Verify wire fragment embedded in <command> STILL hashes identically after .NET LoadXml!
            cmd_file = self.root / "wire-command.xml"
            cmd_file.write_bytes(b'<?xml version="1.0" encoding="utf-8"?><command operation="apply-write-plan">' + strip_xml_prolog(plan_bytes) + b"</command>")
            script2 = (
                "$d = [xml]::new(); $d.PreserveWhitespace = $true; "
                f"$d.Load('{cmd_file}'); "
                "$b = [Text.Encoding]::UTF8.GetBytes($d.DocumentElement['writePlan'].OuterXml); "
                "$s = [Security.Cryptography.SHA256]::Create().ComputeHash($b); "
                "Write-Output (([BitConverter]::ToString($s) -replace '-', '').ToLowerInvariant())"
            )
            proc2 = subprocess.run([ps, "-NoProfile", "-Command", script2], capture_output=True, text=True, check=True)
            wire_dotnet_sha = proc2.stdout.strip().splitlines()[-1].strip()
            self.assertEqual(wire_dotnet_sha, dotnet_sha)

    # ------------------------------------------------------------------
    # P1-2: Offline-Index MUST reject foreign or missing ConnectionIdentifier
    # ------------------------------------------------------------------

    async def test_p1_2_offline_index_rejects_foreign_and_missing_project_identity(self):
        conn = self.root / "conn-idx"
        cloud_id = "c" + "1" * 32
        machine = setup.initialize(conn, cloud_id, "CitaviBridgeTest-Idx", sys.executable, root=REPO)
        kit_id = host.kit_identity(REPO)

        idx_path = conn / "Index" / "citavi-index.sqlite3"
        # Build a valid index belonging to a DIFFERENT cloud project!
        foreign_xml = (
            b'<CitaviExchangeData ConnectionIdentifier="h999999999999999999999999999999">'
            b'<References><Reference id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa">'
            b'<Title>ForeignSecretTitle</Title></Reference></References></CitaviExchangeData>'
        )
        build_index_from_snapshot(idx_path, foreign_xml, allowed_roots=(idx_path.parent,))

        server = host.build_server(conn, kit_id, machine, root=REPO, toolsets="search,semantic")
        async with Client(server) as client:
            for tool_name, args in (
                ("index_status", {}),
                ("search_references", {"query": "ForeignSecretTitle"}),
                ("export_bibtex", {}),
                ("export_csl_json", {}),
                ("semantic_search", {"query": "ForeignSecretTitle"}),
            ):
                with self.subTest(tool=tool_name):
                    res = await client.call_tool(tool_name, args)
                    self.assertTrue(res.is_error)
                    self.assertEqual(res.structured_content["control"]["code"], "index-project-mismatch")
                    self.assertEqual(res.structured_content["data"], {})

        # Missing connection_identifier in SQLite meta also fails closed!
        db = sqlite3.connect(str(idx_path))
        try:
            db.execute("UPDATE meta SET value = '' WHERE key = 'connection_identifier'")
            db.commit()
        finally:
            db.close()
        async with Client(host.build_server(conn, kit_id, machine, root=REPO, toolsets="search")) as client:
            res = await client.call_tool("search_references", {"query": "ForeignSecretTitle"})
            self.assertTrue(res.is_error)
            self.assertEqual(res.structured_content["control"]["code"], "index-project-mismatch")

        # Matching project's index works 100% offline!
        own_xml = (
            f'<CitaviExchangeData ConnectionIdentifier="cloud:{cloud_id}">'
            '<References><Reference id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb">'
            '<Title>OwnOfflineTitle</Title></Reference></References></CitaviExchangeData>'
        ).encode("utf-8")
        build_index_from_snapshot(idx_path, own_xml, allowed_roots=(idx_path.parent,))
        async with Client(host.build_server(conn, kit_id, machine, root=REPO, toolsets="search")) as client:
            res = await client.call_tool("search_references", {"query": "OwnOfflineTitle"})
            self.assertFalse(res.is_error)
            self.assertEqual(res.structured_content["data"]["references"][0]["title"], "OwnOfflineTitle")

    # ------------------------------------------------------------------
    # P1-3: Write modes consistent from setup -> macro -> bootstrap -> manifest -> transport
    # ------------------------------------------------------------------

    async def test_p1_3_all_write_modes_end_to_end_and_manifest_mismatch_rejected(self):
        kit_id = host.kit_identity(REPO)
        cases = [
            ("CloudTestWrites", "a" + "2" * 32, "CitaviBridgeTest-Cloud", "CloudWritesEnabled = true", "CloudOriginalWritesEnabled = false"),
            ("CloudOriginalWrites", "b" + "3" * 32, "Dissertation Original", "CloudWritesEnabled = false", "CloudOriginalWritesEnabled = true"),
        ]
        for mode, cloud_id, proj_name, lit1, lit2 in cases:
            with self.subTest(write_mode=mode):
                conn = self.root / f"conn-{mode}"
                machine = setup.initialize(
                    conn, cloud_id, proj_name, sys.executable, root=REPO,
                    write_mode=mode, confirm_original_writes=mode == "CloudOriginalWrites",
                )
                self.assertEqual(machine["write_mode"], mode)
                self.assertIs(machine["read_only"], False)
                self.assertEqual(machine["project_type"], "DesktopCloud")
                macro_text = (conn / "Citavi-Verbinden.cs").read_text(encoding="utf-8")
                self.assertIn(lit1, macro_text)
                self.assertIn(lit2, macro_text)
                self.assertIn('AllowedProjectType = @"DesktopCloud"', macro_text)

                # Simulate bridge manifest for this session
                token = uuid.uuid4().hex
                sess_dir = conn / "bridge-data" / token
                sess_dir.mkdir(parents=True)
                actual_path = f"cloud:{cloud_id}"
                started = datetime.now(timezone.utc).isoformat()
                manifest_el = ET.Element(
                    "bridge", version="6", attemptProtocol="1",
                    implementationVersion=BRIDGE_IMPLEMENTATION_VERSION, bridgeVersion=BRIDGE_RELEASE,
                    planProtocol="1", cloudMode=mode, state="open",
                    session=token, directory=str(sess_dir),
                    projectKey="k1", projectName=proj_name, projectType="DesktopCloud",
                    projectPath=actual_path, processId="12345", startedUtc=started,
                )
                (sess_dir / "manifest.xml").write_bytes(ET.tostring(manifest_el, encoding="utf-8"))
                (conn / "Launches" / f"{token}.xml").write_bytes(
                    ET.tostring(ET.Element("launch", session=token, project_key="k1", process_id="12345"), encoding="utf-8")
                )

                # Negative check: mismatched cloudMode in manifest fails BEFORE bootstrap activates!
                manifest_el.set("cloudMode", "CloudReadOnly")
                (sess_dir / "manifest.xml").write_bytes(ET.tostring(manifest_el, encoding="utf-8"))
                with self.assertRaises(BridgeError) as bad_ctx:
                    activate_fixture(bootstrap, conn, token, "k1", 12345, root=REPO)
                self.assertEqual(bad_ctx.exception.code, "write-mode-manifest-mismatch")

                # Restore matching cloudMode -> bootstrap succeeds!
                manifest_el.set("cloudMode", mode)
                (sess_dir / "manifest.xml").write_bytes(ET.tostring(manifest_el, encoding="utf-8"))
                cfg = activate_fixture(bootstrap, conn, token, "k1", 12345, root=REPO)
                self.assertEqual(cfg.project_type, "DesktopCloud")
                self.assertEqual(cfg.project_path, actual_path)

                # Negative check: if manifest later reports wrong cloudMode or lacks planProtocol,
                # PlanWriteTransport rejects BEFORE publishing any request!
                manifest_el.set("cloudMode", "CloudReadOnly")
                (sess_dir / "manifest.xml").write_bytes(ET.tostring(manifest_el, encoding="utf-8"))
                server = host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write")
                async with Client(server) as client:
                    bad = await client.call_tool("prepare_write_plan", {
                        "proposal_xml": '<proposal operation="assign-keywords" />',
                    })
                    self.assertTrue(bad.is_error)
                    self.assertEqual(bad.structured_content["control"]["code"], "write-mode-manifest-mismatch")
                    self.assertEqual(bad.structured_content["control"]["outcome"], "rejected-before-publication")
                    self.assertEqual(list(sess_dir.glob("*.request.xml")), [])

                # Restore matching manifest and run fake bridge responder -> full Prepare -> Apply -> Save succeeds!
                manifest_el.set("cloudMode", mode)
                (sess_dir / "manifest.xml").write_bytes(ET.tostring(manifest_el, encoding="utf-8"))
                ev_path = conn / "Inputs" / "fresh-ev.xml"
                ev_path.write_bytes(_fresh_archive_xml(cfg, datetime.now(timezone.utc)))
                stop = threading.Event()
                seen_ops = []

                def responder():
                    while not stop.wait(0.01):
                        for req in sess_dir.glob("*.request.xml"):
                            claimed = req.with_name(req.name.replace(".request.xml", ".claimed.xml"))
                            try:
                                req.rename(claimed)
                            except FileNotFoundError:
                                continue
                            cmd = ET.fromstring(read_claimed(claimed))
                            op = cmd.get("operation")
                            seen_ops.append(op)
                            req_id = cmd.attrib["requestId"]
                            reply = ET.Element(
                                "result", ok="true", requestId=req_id, attemptId=cmd.attrib["attemptId"],
                                session=token, projectKey="k1", projectPath=actual_path,
                            )
                            if op == "prepare-write-plan":
                                plan_xml = (
                                    f'<?xml version="1.0" encoding="utf-8"?>'
                                    f'<writePlan schema="1" projectKey="k1" projectPath="{actual_path}" '
                                    f'originSession="{token}"><command operation="assign-keywords" /></writePlan>'
                                ).encode("utf-8")
                                pf = sess_dir / f"{req_id}.write-plan.xml"
                                pf.write_bytes(plan_xml)
                                reply.set("planFile", str(pf))
                                reply.set("planSha256", hash_dotnet_outer_xml(plan_xml))
                                reply.set("state", "plan-prepared-no-project-mutation")
                            elif op == "apply-write-plan":
                                assert cmd.find("writePlan") is not None
                                assert cmd.find("archiveEvidence") is not None
                                reply.set("planSha256", cmd.get("planSha256", ""))
                                reply.set("planJournal", str(sess_dir / f"{req_id}.journal.xml"))
                            elif op == "save":
                                reply.set("saved", "true")
                                reply.set("verification", "cloud-sdk")
                                reply.set("remoteVerified", "false")
                            elif op == "snapshot":
                                # save_project refreshes the local index after the SDK save.
                                snapshot = sess_dir / f"{req_id}.snapshot.xml"
                                exchange = ET.Element("CitaviExchangeData", ConnectionIdentifier=actual_path)
                                ET.SubElement(exchange, "References")
                                snapshot.write_bytes(ET.tostring(exchange, encoding="utf-8"))
                                reply.attrib.update(file=str(snapshot), readScope="cloud-sdk-cache", remoteVerified="false")
                            (sess_dir / f"{req_id}.response.xml").write_bytes(ET.tostring(reply, encoding="utf-8"))

                th = threading.Thread(target=responder, daemon=True)
                th.start()
                try:
                    async with Client(host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write")) as client:
                        prep = await client.call_tool("prepare_write_plan", {
                            "proposal_xml": '<proposal operation="assign-keywords" />',
                        })
                        self.assertFalse(prep.is_error, prep.content)
                        plan_path = prep.structured_content["data"]["plan_path"]
                        plan_sha = prep.structured_content["data"]["plan_sha256"]

                        appl = await client.call_tool("apply_write_plan", {
                            "plan_path": plan_path,
                            "expected_plan_sha256": plan_sha,
                            "archive_evidence_path": str(ev_path),
                        })
                        self.assertFalse(appl.is_error, appl.content)
                        self.assertTrue(appl.structured_content["control"]["applied"])

                        saved = await client.call_tool("save_project", {
                            "plan_sha256": plan_sha,
                            "archive_evidence_path": str(ev_path),
                        })
                        self.assertFalse(saved.is_error, saved.content)
                        self.assertTrue(saved.structured_content["control"]["saved"])
                        self.assertFalse(saved.structured_content["control"]["remoteVerified"])
                        self.assertTrue(saved.structured_content["data"]["index_refreshed"])
                        self.assertEqual(seen_ops, ["prepare-write-plan", "apply-write-plan", "save", "snapshot"])
                finally:
                    stop.set()
                    th.join(3)

    # ------------------------------------------------------------------
    # P1-4: Activation-synchronized publication prevents publishing to S1 after S2 commits
    # ------------------------------------------------------------------

    async def test_p1_4_session_switch_during_temp_flush_blocks_publication_for_read_and_write(self):
        cloud_id = "d" + "4" * 32
        conn = self.root / "conn-race"
        machine = setup.initialize(
            conn, cloud_id, "CitaviBridgeTest-Race", sys.executable, root=REPO,
            write_mode="CloudTestWrites",
        )
        kit_id = host.kit_identity(REPO)

        def make_session(token: str, pid: int):
            sdir = conn / "bridge-data" / token
            sdir.mkdir(parents=True)
            m = ET.Element(
                "bridge", version="6", attemptProtocol="1",
                implementationVersion=BRIDGE_IMPLEMENTATION_VERSION, bridgeVersion=BRIDGE_RELEASE,
                planProtocol="1", cloudMode="CloudTestWrites", state="open",
                session=token, directory=str(sdir),
                projectKey="k1", projectName="CitaviBridgeTest-Race", projectType="DesktopCloud",
                projectPath=f"cloud:{cloud_id}", processId=str(pid),
                startedUtc=datetime.now(timezone.utc).isoformat(),
            )
            (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
            (conn / "Launches" / f"{token}.xml").write_bytes(
                ET.tostring(ET.Element("launch", session=token, project_key="k1", process_id=str(pid)), encoding="utf-8")
            )
            return activate_fixture(bootstrap, conn, token, "k1", pid, root=REPO), sdir

        # 1. Read path race test (exact repro of review.py::publication)
        s1_cfg, s1_dir = make_session("a" * 32, 11111)
        pending = threading.Event()
        resume = threading.Event()
        orig_fsync = os.fsync

        def pause_once(fd):
            orig_fsync(fd)
            if not pending.is_set() and list(s1_dir.glob("*.request.xml.*.tmp")):
                pending.set()
                assert resume.wait(10)

        server = host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write")
        async with Client(server) as client:
            with patch.object(os, "fsync", pause_once):
                task = asyncio.create_task(client.call_tool("bridge_status", {}))
                try:
                    self.assertTrue(await asyncio.to_thread(pending.wait, 5))
                    self.assertEqual(list(s1_dir.glob("*.request.xml")), [])
                    make_session("b" * 32, 22222)
                finally:
                    resume.set()
                res = await task
            ctrl = res.structured_content["control"]
            self.assertTrue(res.is_error)
            self.assertEqual(ctrl["outcome"], "rejected-before-publication")
            self.assertEqual(ctrl["code"], "other-session-active")
            self.assertEqual(list(s1_dir.glob("*.request.xml")), [])

        # 2. Write path race test (same synchronization on PlanWriteTransport)
        s2_dir = conn / "bridge-data" / ("b" * 32)
        pending2 = threading.Event()
        resume2 = threading.Event()

        def pause_write(fd):
            orig_fsync(fd)
            if not pending2.is_set() and list(s2_dir.glob("*.request.xml.*.tmp")):
                pending2.set()
                assert resume2.wait(10)

        server2 = host.build_server(conn, kit_id, machine, root=REPO, probe=_alive, toolsets="write")
        async with Client(server2) as client:
            with patch.object(os, "fsync", pause_write):
                task2 = asyncio.create_task(client.call_tool("prepare_write_plan", {
                    "proposal_xml": '<proposal operation="assign-keywords" />',
                }))
                try:
                    self.assertTrue(await asyncio.to_thread(pending2.wait, 5))
                    self.assertEqual(list(s2_dir.glob("*.request.xml")), [])
                    make_session("c" * 32, 33333)
                finally:
                    resume2.set()
                res2 = await task2
            ctrl2 = res2.structured_content["control"]
            self.assertTrue(res2.is_error)
            self.assertEqual(ctrl2["outcome"], "rejected-before-publication")
            self.assertEqual(ctrl2["code"], "other-session-active")
            self.assertEqual(list(s2_dir.glob("*.request.xml")), [])

    # ------------------------------------------------------------------
    # P2-1: Atomic setup.update rollback on locked macro + clean stale activation retirement
    # ------------------------------------------------------------------

    async def test_p2_1_locked_macro_rolls_back_update_and_retry_retires_stale_activation(self):
        cloud_id = "e" + "5" * 32
        conn = self.root / "conn-upd"
        old_machine = setup.initialize(conn, cloud_id, "Projekt Update", sys.executable, root=REPO)
        old_kit_id = old_machine["kit_id"]

        # Create & activate a session under old_kit_id, then close its manifest.
        token = "f" * 32
        sdir = conn / "bridge-data" / token
        sdir.mkdir(parents=True)
        m = ET.Element(
            "bridge", version="6", attemptProtocol="1",
            implementationVersion=BRIDGE_IMPLEMENTATION_VERSION, bridgeVersion=BRIDGE_RELEASE,
            cloudMode="CloudReadOnly", state="open",
            session=token, directory=str(sdir),
            projectKey="k1", projectName="Projekt Update", projectType="DesktopCloud",
            projectPath=f"cloud:{cloud_id}", processId="44444",
            startedUtc=datetime.now(timezone.utc).isoformat(),
        )
        (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
        (conn / "Launches" / f"{token}.xml").write_bytes(
            ET.tostring(ET.Element("launch", session=token, project_key="k1", process_id="44444"), encoding="utf-8")
        )
        activate_fixture(bootstrap, conn, token, "k1", 44444, root=REPO)
        m.set("state", "closed")
        (sdir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))

        macro = conn / "Citavi-Verbinden.cs"
        macro.write_text("previous macro content", encoding="utf-8")
        new_id = "9" * 64

        with patch.object(setup, "kit_identity", return_value=new_id), patch.object(host, "kit_identity", return_value=new_id):
            # Lock Citavi-Verbinden.cs -> update MUST fail and leave machine.json at old_kit_id!
            with ClientLock(macro, wait_seconds=0):
                with self.assertRaises(OSError):
                    setup.update(conn, root=REPO, sync_envs=False)
            self.assertEqual(json.loads((conn / "machine.json").read_bytes())["kit_id"], old_kit_id)
            self.assertEqual(macro.read_text(encoding="utf-8"), "previous macro content")

            # After unlocking, retry succeeds and cleanly retires stale closed activation.json!
            setup.update(conn, root=REPO, sync_envs=False)
            self.assertEqual(json.loads((conn / "machine.json").read_bytes())["kit_id"], new_id)
            self.assertNotEqual(macro.read_text(encoding="utf-8"), "previous macro content")
            self.assertFalse((conn / "activation.json").exists())
            self.assertTrue(list((conn / "Logs").glob("activation-before-update-*.json")))

            # Starting server now returns clean no-active-bridge-session WITH German hint!
            server = host.build_server(conn, root=REPO, probe=_alive)
            async with Client(server) as client:
                reply = await client.call_tool("bridge_status", {})
                ctrl = reply.structured_content["control"]
                self.assertEqual(ctrl["code"], "no-active-bridge-session")
                self.assertIn("hint", ctrl)
                self.assertIn("Citavi-Verbinden.cs", ctrl["hint"])

    # ------------------------------------------------------------------
    # P2-2: Contribution single-reference export resolves parent booktitle & container-title
    # ------------------------------------------------------------------

    def test_p2_2_contribution_export_resolves_parent_booktitle_and_container_title(self):
        snap = f"""<?xml version="1.0" encoding="utf-8"?>
<CitaviExchangeData ConnectionIdentifier="cloud:testcontrib1234567890123456789012">
  <Persons>
    <Person id="{PERSON_ED}"><FirstName>Clara</FirstName><LastName>Herausgeber</LastName></Person>
    <Person id="{PERSON_AU}"><FirstName>David</FirstName><LastName>Autor</LastName></Person>
  </Persons>
  <Publishers>
    <Publisher id="{PUB_ID}"><Name>Mohr Siebeck</Name></Publisher>
  </Publishers>
  <References>
    <Reference id="{PARENT_ID}">
      <ReferenceType>BookEdited</ReferenceType>
      <Title>Handbuch des Verfahrensrechts</Title>
      <Subtitle>Band 1</Subtitle>
      <Year>2024</Year>
      <PlaceOfPublication>Tuebingen</PlaceOfPublication>
      <ISBN>978-3-16-148410-0</ISBN>
    </Reference>
    <Reference id="{CONTRIB_ID}">
      <ReferenceType>Contribution</ReferenceType>
      <Title>Mietrecht im Zivilprozess</Title>
      <PageRange>101-135</PageRange>
      <ParentReferenceID>{PARENT_ID}</ParentReferenceID>
    </Reference>
  </References>
  <ReferenceEditors><OnetoN>{PARENT_ID};{PERSON_ED}</OnetoN></ReferenceEditors>
  <ReferenceAuthors><OnetoN>{CONTRIB_ID};{PERSON_AU}</OnetoN></ReferenceAuthors>
  <ReferencePublishers><OnetoN>{PARENT_ID};{PUB_ID}</OnetoN></ReferencePublishers>
</CitaviExchangeData>
""".encode("utf-8")

        db_path = self.root / "contrib-index.sqlite3"
        build_index_from_snapshot(db_path, snap, allowed_roots=(self.root,))
        idx = SnapshotIndex(
            db_path,
            allowed_roots=(self.root,),
            expected_project_matcher=lambda cid: cid == "cloud:testcontrib1234567890123456789012",
        )

        # Single-reference export (ONLY CONTRIB_ID requested!) must still resolve PARENT_ID!
        _, bib_data = idx.export_bibtex(reference_ids=[CONTRIB_ID])
        bib = bib_data["bibtex"]
        self.assertIn("@incollection{", bib)
        self.assertIn("booktitle = {{Handbuch des Verfahrensrechts: Band 1}}", bib)
        self.assertIn("editor = {Herausgeber, Clara}", bib)
        self.assertIn("publisher = {Mohr Siebeck}", bib)
        self.assertIn("address = {Tuebingen}", bib)
        self.assertIn("year = {2024}", bib)

        _, csl_data = idx.export_csl_json(reference_ids=[CONTRIB_ID])
        item = csl_data["items"][0]
        self.assertEqual(item["type"], "chapter")
        self.assertEqual(item["container-title"], "Handbuch des Verfahrensrechts: Band 1")
        self.assertEqual(item["editor"], [{"family": "Herausgeber", "given": "Clara"}])
        self.assertEqual(item["publisher"], "Mohr Siebeck")
        self.assertEqual(item["publisher-place"], "Tuebingen")
        self.assertEqual(item["issued"], {"date-parts": [[2024]]})


if __name__ == "__main__":
    unittest.main()
