"""Tests for OS-level bridge process liveness and PID-reuse checks (AP-13)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

from citavi_bridge_mcp.process_check import probe_windows_process, session_state


def _manifest(state: str = "open", pid: int = 12345, started: datetime | None = None) -> ET.Element:
    stamp = (started or datetime.now(timezone.utc)).isoformat().replace("+00:00", "Z")
    return ET.Element("bridge", state=state, processId=str(pid), startedUtc=stamp)


class ProcessCheckTests(unittest.TestCase):
    def test_closed_manifest_returns_closed_without_probing(self):
        called = False

        def fail_probe(_pid: int):
            nonlocal called
            called = True
            return ("alive", datetime.now(timezone.utc))

        self.assertEqual(session_state(_manifest(state="closed"), probe=fail_probe), "closed")
        self.assertFalse(called)
        # P1-1: Unexpected / corrupt states must NEVER be treated as closed -> fail closed as unknown!
        for bad_state in ("", "starting", "closing", "broken", "OPEN", "Closed"):
            with self.subTest(bad_state=bad_state):
                self.assertEqual(session_state(_manifest(state=bad_state), probe=fail_probe), "unknown")
                self.assertFalse(called)

    @unittest.skipUnless(os.name == "nt", "Windows ctypes OpenProcess/GetProcessTimes check")
    def test_real_live_process_is_open(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
        try:
            # startedUtc written AFTER process launch -> creation_utc <= started_utc => open
            started = datetime.now(timezone.utc) + timedelta(seconds=1)
            self.assertEqual(session_state(_manifest(pid=proc.pid, started=started)), "open")
        finally:
            proc.terminate()
            proc.wait(timeout=10)

    @unittest.skipUnless(os.name == "nt", "Windows ctypes OpenProcess/GetProcessTimes check")
    def test_real_exited_process_is_dead(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=10)
        started = datetime.now(timezone.utc) + timedelta(seconds=1)
        self.assertEqual(session_state(_manifest(pid=proc.pid, started=started)), "dead")

    @unittest.skipUnless(os.name == "nt", "Windows ctypes OpenProcess/GetProcessTimes check")
    def test_real_reused_pid_detected_as_dead(self):
        # A live process whose OS creation time is strictly AFTER the manifest's startedUtc
        # proves the PID was reused by a newer process after the original macro died.
        old_started = datetime.now(timezone.utc) - timedelta(hours=1)
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
        try:
            status, created = probe_windows_process(proc.pid)
            self.assertEqual(status, "alive")
            self.assertIsNotNone(created)
            self.assertGreater(created, old_started)
            self.assertEqual(session_state(_manifest(pid=proc.pid, started=old_started)), "dead")
        finally:
            proc.terminate()
            proc.wait(timeout=10)

    def test_simulated_reused_pid_and_access_error_fail_closed(self):
        now = datetime.now(timezone.utc)
        reused = lambda _pid: ("alive", now + timedelta(seconds=5))
        self.assertEqual(session_state(_manifest(pid=12345, started=now), probe=reused), "dead")

        access_denied = lambda _pid: ("unknown", None)
        self.assertEqual(session_state(_manifest(pid=12345, started=now), probe=access_denied), "unknown")

        def boom(_pid):
            raise PermissionError("access denied")

        self.assertEqual(session_state(_manifest(pid=12345, started=now), probe=boom), "unknown")

    def test_dict_manifest_and_malformed_fields_fail_closed(self):
        now = datetime.now(timezone.utc)
        ok_probe = lambda _pid: ("alive", now - timedelta(seconds=2))
        self.assertEqual(
            session_state({"state": "open", "process_id": 12345, "started_utc": now.isoformat()}, probe=ok_probe),
            "open",
        )
        self.assertEqual(session_state({"state": "open", "process_id": 0, "started_utc": now.isoformat()}), "unknown")
        self.assertEqual(session_state({"state": "open", "process_id": 12345, "started_utc": "not-a-date"}), "unknown")


if __name__ == "__main__":
    unittest.main()
