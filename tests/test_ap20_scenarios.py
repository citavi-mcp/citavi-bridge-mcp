"""AP-20 end-to-end Claude-App scenarios (A-E, parallel, crash) and 2,000-reference load test."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(REPO / "tests") not in sys.path:
    sys.path.insert(0, str(REPO / "tests"))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bootstrap
from fixtures import activate_fixture
import host_adapter as host
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from citavi_bridge_mcp.server import create_server
from fixtures import Fixture, RID
from mcp import Client


class Ap20ScenarioAndLoadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ap20-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def _activate_session(self, connection: Path, fixture: Fixture, token: str, pid: int, kit_id: str):
        sdir = fixture.bridge / token
        sdir.mkdir(parents=True, exist_ok=True)
        fixture.session = sdir
        fixture.config = replace(
            fixture.config,
            session=token,
            process_id=pid,
            implementation_version=BRIDGE_IMPLEMENTATION_VERSION,
        )
        fixture.manifest.set("state", "open")
        fixture.manifest.set("session", token)
        fixture.manifest.set("directory", str(sdir))
        fixture.manifest.set("processId", str(pid))
        fixture.manifest.set("implementationVersion", BRIDGE_IMPLEMENTATION_VERSION)
        fixture.write_manifest()
        (connection / "Launches" / (token + ".xml")).write_bytes(
            ET.tostring(
                ET.Element(
                    "launch",
                    session=token,
                    project_key=fixture.config.project_key,
                    process_id=str(pid),
                ),
                encoding="utf-8",
            )
        )
        with patch.object(bootstrap, "kit_identity", return_value=kit_id):
            return activate_fixture(bootstrap, connection, token, fixture.config.project_key, pid)

    async def test_ap20_full_scenarios_a_through_e_parallel_and_crash(self):
        kit_id = "a" * 64
        conn = self.base / "ConnApp"
        conn.mkdir()
        for d in ("Launches", "Sessions", "Logs"):
            (conn / d).mkdir()
        fixture = Fixture(self.base / "fake", cloud=True)
        self.addCleanup(fixture.close)
        bridge = conn / "bridge-data"
        fixture.bridge.rename(bridge)
        fixture.bridge = bridge
        fixture.session = bridge / fixture.config.session
        fixture.config = replace(
            fixture.config,
            bridge_root=bridge,
            implementation_version=BRIDGE_IMPLEMENTATION_VERSION,
        )
        machine = {
            "schema": 1,
            "kit_id": kit_id,
            "project_type": "DesktopCloud",
            "read_only": True,
            "project_name": fixture.config.project_name,
            "cloud_id": fixture.config.project_path[6:],
            "bridge_root": str(bridge),
            "input_roots": [str(fixture.inputs)],
            "uv_executable": sys.executable,
        }
        (conn / "machine.json").write_text(json.dumps(machine), encoding="utf-8")

        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        pid_states = {1001: ("alive", alive_before), 1002: ("alive", alive_before), 1003: ("alive", alive_before)}

        server = host.build_server(conn, kit_id, machine, probe=lambda pid: pid_states.get(pid, ("dead", None)))
        async with Client(server) as client:
            # Scenario A: No active session -> 5 core + 2 setup tools visible, German hint, 0 files in bridge-data
            tools = await client.list_tools()
            self.assertEqual(
                {t.name for t in tools.tools},
                {"bridge_status", "list_references", "get_field", "export_snapshot", "plan_word_chapters", "setup_status", "setup_initialize", "setup_update", "setup_rebind"},
            )
            ra = await client.call_tool("bridge_status", {})
            self.assertTrue(ra.is_error)
            self.assertEqual(ra.structured_content["control"]["code"], "no-active-bridge-session")
            self.assertIn("Citavi-Verbinden.cs", ra.structured_content["control"]["hint"])

            # Scenario B: Activate S1 and call status/list/get_field without restarting server
            s1 = "1" * 32
            self._activate_session(conn, fixture, s1, 1001, kit_id)
            fixture.start()
            rb = await client.call_tool("bridge_status", {"verbose": True})
            self.assertFalse(rb.is_error, rb)
            self.assertEqual(rb.structured_content["control"]["session"], s1)
            self.assertNotIn("session_changed", rb.structured_content["control"])
            rl = await client.call_tool("list_references", {"offset": 0, "limit": 5})
            self.assertFalse(rl.is_error, rl)

            # Scenario C: 10 parallel get_field calls -> 10x success, unique request IDs
            parallel_replies = await asyncio.gather(*(
                client.call_tool("get_field", {"reference_id": RID, "field": "Title"})
                for _ in range(10)
            ))
            self.assertTrue(all(not r.is_error for r in parallel_replies))
            fields = [order for order in fixture.requests if order.get("operation") == "get-field"]
            self.assertEqual((len(fields), len({order.get("requestId") for order in fields})), (10, 10))

            # Scenario D: Close S1, start S2 -> automatic takeover with session_changed=True once
            fixture.manifest.set("state", "closed")
            fixture.write_manifest()
            fixture.close()
            s2 = "2" * 32
            self._activate_session(conn, fixture, s2, 1002, kit_id)
            fixture.stop.clear()
            fixture.start()
            rd = await client.call_tool("bridge_status", {})
            self.assertFalse(rd.is_error, rd)
            self.assertEqual(rd.structured_content["control"]["session"], s2)
            self.assertTrue(rd.structured_content["control"]["session_changed"])
            self.assertEqual(rd.structured_content["control"]["previous_session"], s1)

            # Scenario Crash: S2 crashes (manifest remains open, PID 1002 dies)
            fixture.close()
            pid_states[1002] = ("dead", None)
            rcrash_wait = await client.call_tool("bridge_status", {})
            self.assertTrue(rcrash_wait.is_error)
            self.assertEqual(rcrash_wait.structured_content["control"]["code"], "no-active-bridge-session")

            # Restart macro as S3 -> automatic takeover with session_changed=True
            s3 = "3" * 32
            self._activate_session(conn, fixture, s3, 1003, kit_id)
            fixture.stop.clear()
            fixture.start()
            rcrash_ok = await client.call_tool("bridge_status", {})
            self.assertFalse(rcrash_ok.is_error, rcrash_ok)
            self.assertEqual(rcrash_ok.structured_content["control"]["session"], s3)
            self.assertTrue(rcrash_ok.structured_content["control"]["session_changed"])
            self.assertEqual(rcrash_ok.structured_content["control"]["previous_session"], s2)

            # Scenario E: Export snapshot writes to Sessions/<s3>/Outputs
            re_snap = await client.call_tool("export_snapshot", {"name": "ap20-snap"})
            self.assertFalse(re_snap.is_error, re_snap)
            out_path = Path(re_snap.structured_content["data"]["path"])
            self.assertTrue(out_path.is_file())
            self.assertEqual(out_path.parent, conn / "Sessions" / s3 / "Outputs")

    async def test_ap20_load_2000_references_paginated_by_200(self):
        fixture = Fixture(self.base / "load2k", cloud=True)
        self.addCleanup(fixture.close)
        total = 2000
        refs = [
            (str(uuid.UUID(int=0x20000000000000000000000000000000 + i)),
             f"Mueller/Schneider, Kommentar zum Schweizerischen Obligationenrecht Art. {i:04d} (2026)")
            for i in range(1, total + 1)
        ]

        def handle_2k(c):
            op = c.get("operation")
            r = fixture.response(c)
            if op == "list":
                off = int(c.get("offset", "0"))
                lim = int(c.get("limit", "50"))
                r.set("total", str(total))
                for rid, title in refs[off:off + lim]:
                    ET.SubElement(r, "reference", id=rid).text = title
                fixture.send(c, r)
            else:
                fixture.normal(c)

        fixture.start(callback=handle_2k)
        seen_ids: list[str] = []
        page_sizes: list[int] = []
        t0 = time.perf_counter()
        async with Client(create_server(fixture.config)) as client:
            for offset in range(0, total, 200):
                reply = await client.call_tool("list_references", {"offset": offset, "limit": 200})
                self.assertFalse(reply.is_error, reply)
                payload = reply.structured_content
                page_sizes.append(len(json.dumps(payload, ensure_ascii=True).encode("utf-8")))
                self.assertEqual(payload["control"]["total"], total)
                batch = payload["data"]["references"]
                self.assertEqual(len(batch), 200)
                seen_ids.extend(item["id"] for item in batch)
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(seen_ids), total)
        self.assertEqual(len(set(seen_ids)), total)
        self.assertLess(max(page_sizes), 64 * 1024)
        self.assertLess(elapsed, 15.0)
        # Emit concise benchmark summary for AP-20 records
        print(f"AP20_LOAD_2000: pages=10 total=2000 max_page_bytes={max(page_sizes)} elapsed_s={elapsed:.3f}")


if __name__ == "__main__":
    unittest.main()
