"""Offline portable-host regression suite; no Citavi, Claude, or account access."""
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
ROOT = ROOT.parent if ROOT.name == "tests" else ROOT
KIT = ROOT / "kit" if (ROOT / "kit").is_dir() else ROOT
sys.path[:0] = [str(KIT / "src"), str(KIT / "tests"), str(ROOT)]
import host_adapter as host
import bootstrap
from fixtures import activate_fixture
spec = importlib.util.spec_from_file_location("portable_setup", ROOT / "setup.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
from fixtures import Fixture
from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from citavi_bridge_mcp.safety import BridgeError, ClientLock

KIT_ID = "a" * 64


class PortableTests(unittest.TestCase):
    def setUp(self):
        short = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents/Codex/tm11"
        try:
            self.temp = tempfile.TemporaryDirectory(dir=short) if short.exists() else tempfile.TemporaryDirectory()
        except OSError:
            self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.connection = self.base / "Verbindung ä"
        self.connection.mkdir()
        for directory in ("Launches", "Sessions", "Logs"):
            (self.connection / directory).mkdir()
        self.fixture = Fixture(self.base / "fake", cloud=True)
        self.addCleanup(self.fixture.close)
        bridge = self.connection / "bridge-data"
        self.fixture.bridge.rename(bridge)
        self.fixture.bridge = bridge
        self.fixture.session = bridge / self.fixture.config.session
        self.fixture.config = replace(self.fixture.config, bridge_root=bridge,
                                      implementation_version=BRIDGE_IMPLEMENTATION_VERSION)
        self.fixture.manifest.set("directory", str(self.fixture.session))
        self.fixture.manifest.set("implementationVersion", BRIDGE_IMPLEMENTATION_VERSION)
        self.fixture.write_manifest()
        self.machine = {"schema": 1, "kit_id": KIT_ID, "project_type": "DesktopCloud",
                        "read_only": True, "project_name": self.fixture.config.project_name,
                        "cloud_id": self.fixture.config.project_path[6:],
                        "bridge_root": str(bridge), "input_roots": [str(self.fixture.inputs)],
                        "uv_executable": sys.executable}
        self.write_json(self.connection / "machine.json", self.machine)
        self.receipt()
        for module in (host, bootstrap, setup):
            mocked = patch.object(module, "kit_identity", return_value=KIT_ID)
            mocked.start()
            self.addCleanup(mocked.stop)

    @staticmethod
    def write_json(path, value):
        path.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")

    def receipt(self, **changes):
        config = self.fixture.config
        attrs = {"session": config.session, "project_key": config.project_key,
                 "process_id": str(config.process_id), **changes}
        (self.connection / "Launches" / (config.session + ".xml")).write_bytes(
            ET.tostring(ET.Element("launch", attrs), encoding="utf-8"))

    def activate(self):
        c = self.fixture.config
        return activate_fixture(bootstrap, self.connection, c.session, c.project_key, c.process_id)

    def selected(self):
        return host.select_activation(self.connection)

    def test_ready_requires_fresh_claim_and_bound_reply(self):
        self.receipt()
        c = self.fixture.config
        ready = self.connection / "Sessions" / c.session / "READY.json"
        pointer = self.connection / "activation.json"
        def activate():
            return bootstrap.activate(self.connection, c.session, c.project_key, c.process_id)
        with patch.object(bootstrap, "PROBE_TIMEOUT_SECONDS", 1):
            self.assert_code("request-timeout", activate)
        self.assertFalse(pointer.exists())
        self.assertFalse(ready.exists())
        self.assertEqual(len(list(self.fixture.session.glob("*.request.xml.cancelled"))), 1)
        def answer(command):
            self.assertFalse(ready.exists())
            self.assertFalse(pointer.exists())
            self.fixture.normal(command)
        self.fixture.start(answer)
        self.assertEqual(activate().session, c.session)
        self.assertEqual([r.get("operation") for r in self.fixture.requests], ["status"])
        self.assertTrue(ready.is_file())
        self.assertEqual(self.selected()[0].session, c.session)

    def test_wrong_probe_cannot_replace_activation(self):
        self.receipt()
        c = self.fixture.config
        pointer = self.connection / "activation.json"
        pointer.write_bytes(b"previous")
        def answer(command):
            reply = self.fixture.response(command)
            reply.attrib.update(name="Other", type=c.project_type)
            self.fixture.send(command, reply)
        self.fixture.start(answer)
        self.assert_code("activation-probe-mismatch", lambda: bootstrap.activate(
            self.connection, c.session, c.project_key, c.process_id))
        self.assertEqual(pointer.read_bytes(), b"previous")
        self.assertFalse((self.connection / "Sessions" / c.session / "READY.json").exists())

    def assert_code(self, expected, operation):
        with self.assertRaises(BridgeError) as caught:
            operation()
        self.assertEqual(expected, caught.exception.code)

    def test_activate_and_select_round_trip(self):
        config = self.activate()
        selected, digest = self.selected()
        self.assertEqual(config, selected)
        self.assertEqual(64, len(digest))
        ready = json.loads((config.output_root.parent / "READY.json").read_bytes())
        self.assertFalse(ready["remoteVerified"])
        self.assertFalse(ready["reconnect_required"])

    def test_closed_session_rejected(self):
        self.activate()
        self.fixture.manifest.set("state", "closed")
        self.fixture.write_manifest()
        self.assert_code("manifest-binding-mismatch", self.selected)

    def test_identity_changes_rejected(self):
        self.activate()
        for field, value in {"session": "b" * 32, "projectKey": "wrong", "projectName": "Other",
                             "projectType": "DesktopSQLite", "projectPath": "cloud:h" + "3" * 30,
                             "processId": "999", "startedUtc": "2000-01-01T00:00:00Z",
                             "implementationVersion": "9.2"}.items():
            with self.subTest(field=field):
                original = self.fixture.manifest.get(field)
                self.fixture.manifest.set(field, value)
                self.fixture.write_manifest()
                self.assert_code("manifest-binding-mismatch", self.selected)
                self.fixture.manifest.set(field, original)
                self.fixture.write_manifest()

    def test_binding_hash_rejected_before_parse(self):
        config = self.activate()
        binding = config.output_root.parent / "binding.json"
        binding.write_bytes(binding.read_bytes() + b" ")
        self.assert_code("binding-hash-mismatch", self.selected)

    def test_activation_cannot_redirect_binding(self):
        self.activate()
        path = self.connection / "activation.json"
        value = json.loads(path.read_bytes())
        value["binding_path"] = "../binding.json"
        self.write_json(path, value)
        self.assert_code("invalid-activation", self.selected)

    def test_activation_binding_identity_mismatch(self):
        self.activate()
        path = self.connection / "activation.json"
        value = json.loads(path.read_bytes())
        value["process_id"] += 1
        self.write_json(path, value)
        self.assert_code("activation-binding-mismatch", self.selected)

    def test_ready_receipt_required(self):
        config = self.activate()
        path = config.output_root.parent / "READY.json"
        value = json.loads(path.read_bytes())
        value["binding_sha256"] = "0" * 64
        self.write_json(path, value)
        self.assert_code("activation-not-committed", self.selected)

    def test_machine_cannot_retarget_binding(self):
        self.activate()
        self.machine["cloud_id"] = "h" + "4" * 30
        self.write_json(self.connection / "machine.json", self.machine)
        self.assert_code("binding-not-authorized-by-machine", self.selected)

    def test_launch_mismatch_never_publishes_activation(self):
        self.receipt(process_id="789")
        self.assert_code("launch-receipt-mismatch", self.activate)
        self.assertFalse((self.connection / "activation.json").exists())
        self.assertEqual([], list((self.connection / "Sessions").iterdir()))

    def test_invalid_token_rejected_without_side_effect(self):
        self.assert_code("invalid-session", lambda: bootstrap.activate(self.connection, "../bad", "key", 1))
        self.assertFalse((self.connection / "activation.json").exists())

    def test_failed_reactivation_preserves_previous_activation(self):
        self.activate()
        path = self.connection / "activation.json"
        previous = path.read_bytes()
        self.receipt(project_key="wrong")
        self.assert_code("launch-receipt-mismatch", self.activate)
        self.assertEqual(previous, path.read_bytes())

    def test_publish_failure_preserves_activation_and_does_not_commit(self):
        previous = b'{"previous":true}'
        path = self.connection / "activation.json"
        path.write_bytes(previous)
        with patch.object(bootstrap, "publish_new", side_effect=OSError("synthetic disk error")):
            with self.assertRaises(OSError):
                self.activate()
        self.assertEqual(previous, path.read_bytes())
        self.assertFalse((self.connection / "Sessions" / self.fixture.config.session / "READY.json").exists())

    def _make_new_session(self, token: str, pid: int | None = None):
        old = self.fixture.config
        new_dir = self.fixture.bridge / token
        new_dir.mkdir(exist_ok=True)
        m = ET.fromstring(ET.tostring(self.fixture.manifest, encoding="utf-8"))
        m.set("state", "open")
        m.set("session", token)
        m.set("directory", str(new_dir))
        if pid is not None:
            m.set("processId", str(pid))
        (new_dir / "manifest.xml").write_bytes(ET.tostring(m, encoding="utf-8"))
        new_cfg = replace(old, session=token, process_id=pid if pid is not None else old.process_id)
        (self.connection / "Launches" / (token + ".xml")).write_bytes(
            ET.tostring(ET.Element("launch", session=token, project_key=new_cfg.project_key,
                                   process_id=str(new_cfg.process_id)), encoding="utf-8"))
        return activate_fixture(bootstrap, self.connection, token, new_cfg.project_key, new_cfg.process_id)

    def test_ap16_no_switch_while_open_or_unknown_and_switch_after_closed(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 22222: ("alive", alive_before)}
        audit_events = []
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            audit_fn=lambda ev, **kw: audit_events.append({"event": ev, **kw}),
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        # 1. Initial bind on S1
        s1_cfg = self.activate()
        t1, c1 = mgr.acquire()
        self.assertEqual(c1, {"session": s1_cfg.session})
        self.assertEqual(t1.config.output_root, self.connection / "Sessions" / s1_cfg.session / "Outputs")

        # 2. Newer activation S2 while S1 is still OPEN -> MUST NOT switch (other-session-active)
        s2_token = "b" * 32
        s2_cfg = self._make_new_session(s2_token, pid=22222)
        self.assert_code("other-session-active", mgr.acquire)
        self.assertEqual(mgr.bound_config.session, s1_cfg.session)

        # 3. Unknown OS probe on S1 -> treated fail-closed like open (still other-session-active!)
        states[12345] = ("unknown", None)
        self.assert_code("other-session-active", mgr.acquire)
        self.assertEqual(mgr.bound_config.session, s1_cfg.session)

        # 4. S1 closes -> next acquire atomically switches to S2 with one-shot session_changed=True
        states[12345] = ("alive", alive_before)
        old_path = self.fixture.session / "manifest.xml"
        old_manifest = ET.fromstring(old_path.read_bytes())
        old_manifest.set("state", "closed")
        old_path.write_bytes(ET.tostring(old_manifest, encoding="utf-8"))
        t2, c2 = mgr.acquire()
        self.assertEqual(c2, {"session": s2_token, "session_changed": True, "previous_session": s1_cfg.session})
        self.assertEqual(t2.config.output_root, self.connection / "Sessions" / s2_token / "Outputs")

        # 5. Subsequent call on S2 omits session_changed (one-shot!)
        _, c3 = mgr.acquire()
        self.assertEqual(c3, {"session": s2_token})
        self.assertNotIn("session_changed", c3)
        switched = [e for e in audit_events if e["event"] == "session-switched"]
        self.assertEqual(len(switched), 1)
        self.assertEqual(switched[0]["previous_session"], s1_cfg.session)
        self.assertEqual(switched[0]["session"], s2_token)
        self.assertEqual(switched[0]["reason"], "previous-session-closed")

    def test_ap16_dead_session_without_new_activation_and_crash_takeover(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 33333: ("alive", alive_before)}
        audit_events = []
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            audit_fn=lambda ev, **kw: audit_events.append({"event": ev, **kw}),
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        s1_cfg = self.activate()
        _, c1 = mgr.acquire()
        self.assertEqual(c1["session"], s1_cfg.session)

        # Citavi crashes (manifest stays state="open", but PID 12345 is dead), no new session yet:
        states[12345] = ("dead", None)
        self.assert_code("no-active-bridge-session", mgr.acquire)

        # User restarts Citavi & macro (S3 with live PID 33333):
        s3_token = "c" * 32
        self._make_new_session(s3_token, pid=33333)
        t3, c3 = mgr.acquire()
        self.assertEqual(c3, {"session": s3_token, "session_changed": True, "previous_session": s1_cfg.session})
        self.assertEqual(t3.config.session, s3_token)

    def test_ap16_foreign_project_and_tampered_binding_rejected_on_switch(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 44444: ("alive", alive_before)}
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        self.activate()
        mgr.acquire()
        # Close S1 and activate S2, then tamper S2's binding.json:
        self.fixture.manifest.set("state", "closed")
        self.fixture.write_manifest()
        s2_token = "d" * 32
        s2_cfg = self._make_new_session(s2_token, pid=44444)
        bpath = s2_cfg.output_root.parent / "binding.json"
        bpath.write_bytes(bpath.read_bytes() + b" ")
        self.assert_code("binding-hash-mismatch", mgr.acquire)

        # Tamper machine.json cloud_id so S3 belongs to a foreign project -> rejected:
        s3_token = "e" * 32
        self._make_new_session(s3_token, pid=44444)
        foreign_machine = {**self.machine, "cloud_id": "h" + "9" * 30}
        self.write_json(self.connection / "machine.json", foreign_machine)
        mgr_foreign = host.SessionManager(
            self.connection, KIT_ID, foreign_machine,
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        self.assert_code("binding-not-authorized-by-machine", mgr_foreign.acquire)

    def test_ap16_parallel_calls_during_switch_bind_once_never_hit_old_session(self):
        import concurrent.futures
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 55555: ("alive", alive_before)}
        audit_events = []
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            audit_fn=lambda ev, **kw: audit_events.append({"event": ev, **kw}),
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        s1_cfg = self.activate()
        mgr.acquire()
        # S1 dies, S2 activates:
        states[12345] = ("dead", None)
        s2_token = "f" * 32
        self._make_new_session(s2_token, pid=55555)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: mgr.acquire(), range(8)))
        self.assertTrue(all(t.config.session == s2_token for t, _ in results))
        changed_count = sum(1 for _, ctrl in results if ctrl.get("session_changed"))
        self.assertEqual(changed_count, 1)
        self.assertEqual(len([e for e in audit_events if e["event"] == "session-switched"]), 1)

    def test_ap16_rule6_mid_call_close_no_retry_next_call_switches(self):
        from datetime import datetime, timedelta, timezone
        from citavi_bridge_mcp.tools import invoke
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 66666: ("alive", alive_before)}
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        s1_cfg = self.activate()

        def close_during_reply(c):
            # Macro closes session right as it replies -> client check_manifest fails post-reply
            self.fixture.manifest.set("state", "closed")
            self.fixture.write_manifest()
            self.fixture.normal(c)

        self.fixture.start(callback=close_during_reply)
        t1, _ = mgr.acquire()
        res1 = invoke(t1, "bridge_status")
        # Rule 6: outcome stays failed-or-unknown, NO automatic retry!
        self.assertEqual(res1["control"]["outcome"], "failed-or-unknown")
        self.assertEqual(res1["control"]["code"], "manifest-binding-mismatch")
        self.assertEqual(len(self.fixture.requests), 1)
        self.fixture.close()

        # Activate S2 and start responder on S2 -> NEXT call switches and succeeds:
        s2_token = "a" * 31 + "9"
        self._make_new_session(s2_token, pid=66666)
        self.fixture.session = self.fixture.bridge / s2_token
        self.fixture.config = replace(s1_cfg, session=s2_token, process_id=66666)
        self.fixture.stop.clear()
        self.fixture.start()
        t2, ctrl2 = mgr.acquire()
        self.assertTrue(ctrl2["session_changed"])
        self.assertEqual(ctrl2["previous_session"], s1_cfg.session)
        res2 = invoke(t2, "bridge_status")
        self.assertEqual(res2["control"]["outcome"], "success")

    def test_machine_ansi_and_duplicate_members_rejected(self):
        path = self.connection / "machine.json"
        for content, code in [(b'{"name":"\xe4"}', "invalid-utf8-json"),
                              (b'{"schema":1,"Schema":1}', "duplicate-json-member")]:
            with self.subTest(content=content):
                path.write_bytes(content)
                self.assert_code(code, self.activate)
                self.assertFalse((self.connection / "activation.json").exists())

    def test_machine_boolean_schema_and_write_flag_rejected(self):
        for key, value in [("schema", True), ("read_only", False), ("project_type", "DesktopSQLite")]:
            with self.subTest(key=key):
                row = {**self.machine, key: value}
                self.write_json(self.connection / "machine.json", row)
                self.assert_code("machine-settings-mismatch", self.activate)

    def test_binding_duplicate_and_unknown_schema_rejected(self):
        config = self.activate()
        payload = (config.output_root.parent / "binding.json").read_bytes()
        row = json.loads(payload)
        row["unexpected"] = "ignored?"
        self.assert_code("binding-schema-mismatch", lambda: host.config_buffer(json.dumps(row).encode()))
        self.assert_code("duplicate-json-member", lambda: host.config_buffer(b'{"schema":1,"Schema":1}'))

    def test_atomic_replacement_failure_keeps_destination_and_cleans_temp(self):
        path = self.connection / "destination.json"
        path.write_bytes(b"old")
        with patch.object(bootstrap.os, "replace", side_effect=OSError("synthetic replace failure")):
            with self.assertRaises(OSError):
                bootstrap.replace_activation(path, b"new")
        self.assertEqual(b"old", path.read_bytes())
        self.assertEqual([], list(self.connection.glob("*.tmp")))

    def test_desktop_merge_preserves_unrelated_settings_and_input(self):
        existing = {"theme": "dark", "mcpServers": {"other": {"command": "other.exe"}}, "nested": [1, 2]}
        before = json.dumps(existing)
        fragment = {"mcpServers": {"citavi-readonly": {"command": "uv.exe", "args": ["run"]}}}
        merged = setup.merge_desktop(existing, fragment)
        self.assertEqual(before, json.dumps(existing))
        self.assertEqual(existing["mcpServers"]["other"], merged["mcpServers"]["other"])
        self.assertEqual("dark", merged["theme"])
        self.assertEqual([1, 2], merged["nested"])
        self.assertEqual(merged, setup.merge_desktop(merged, fragment))

    def test_desktop_conflict_preserves_file(self):
        path = self.base / "desktop.json"
        old = b'{"mcpServers":{"citavi-readonly":{"command":"old.exe"}},"theme":"dark"}'
        path.write_bytes(old)
        self.write_json(self.connection / "claude-desktop.fragment.json",
                        {"mcpServers": {"citavi-readonly": {"command": "new.exe"}}})
        with self.assertRaises(ValueError):
            setup.install_desktop(self.connection, path)
        self.assertEqual(old, path.read_bytes())
        self.assertEqual([], list((self.connection / "Logs").iterdir()))

    def test_desktop_install_backs_up_exact_bytes(self):
        path = self.base / "desktop.json"
        old = b'{ "theme" : "dark", "mcpServers" : {"other":{"command":"other"}} }'
        path.write_bytes(old)
        self.write_json(self.connection / "claude-desktop.fragment.json",
                        {"mcpServers": {"citavi-readonly": {"command": "uv.exe"}}})
        setup.install_desktop(self.connection, path)
        backups = list((self.connection / "Logs").glob("claude-desktop-before-*.json"))
        self.assertEqual(1, len(backups))
        self.assertEqual(old, backups[0].read_bytes())
        result = json.loads(path.read_bytes())
        self.assertEqual("dark", result["theme"])
        self.assertEqual({"command": "other"}, result["mcpServers"]["other"])

    def test_desktop_invalid_encoding_duplicate_json_preserves_file(self):
        self.write_json(self.connection / "claude-desktop.fragment.json", {"mcpServers": {}})
        path = self.base / "desktop.json"
        for old in [b'{"x":"\xe4"}', b'{"mcpServers":{},"McpServers":{}}']:
            with self.subTest(old=old):
                path.write_bytes(old)
                with self.assertRaises(BridgeError):
                    setup.install_desktop(self.connection, path)
                self.assertEqual(old, path.read_bytes())

    def test_client_entry_uses_arguments_and_private_environment(self):
        entry = setup.client_entry(self.connection, ROOT / "kit", self.base / "uv.exe")
        self.assertEqual("stdio", entry["type"])
        self.assertIn("--locked", entry["args"])
        self.assertIn(str(self.connection), entry["args"])
        self.assertEqual("", entry["env"]["PYTHONPATH"])
        self.assertTrue(Path(entry["env"]["UV_CACHE_DIR"]).is_relative_to(self.connection))

    def test_activation_retry_after_pointer_replace_denied(self):
        with patch.object(bootstrap, "replace_activation", side_effect=PermissionError("pointer busy")):
            with self.assertRaises(PermissionError):
                self.activate()
        self.assertFalse((self.connection / "activation.json").exists())
        folder = self.connection / "Sessions" / self.fixture.config.session
        binding_before = (folder / "binding.json").read_bytes()
        ready_before = (folder / "READY.json").read_bytes()
        self.activate()
        self.assertEqual(binding_before, (folder / "binding.json").read_bytes())
        self.assertEqual(ready_before, (folder / "READY.json").read_bytes())
        self.assertEqual(self.fixture.config.session, self.selected()[0].session)

    def test_busy_activation_lock_creates_no_session_metadata(self):
        with ClientLock(self.connection / "activation.lock"):
            self.assert_code("client-lock-unavailable", self.activate)
        self.assertFalse((self.connection / "activation.json").exists())
        self.assertEqual([], list((self.connection / "Sessions").iterdir()))

    def test_tampered_existing_binding_cannot_be_reused(self):
        self.activate()
        previous = (self.connection / "activation.json").read_bytes()
        binding = self.connection / "Sessions" / self.fixture.config.session / "binding.json"
        tampered = binding.read_bytes() + b" "
        binding.write_bytes(tampered)
        self.assert_code("existing-session-metadata-mismatch", self.activate)
        self.assertEqual(tampered, binding.read_bytes())
        self.assertEqual(previous, (self.connection / "activation.json").read_bytes())

    def test_delayed_old_session_cannot_replace_new_pointer_when_it_closes(self):
        self.activate()
        old = self.fixture.config
        new = replace(old, session="c" * 32)
        new_folder = self.fixture.bridge / new.session
        new_folder.mkdir()
        new_manifest = ET.fromstring(ET.tostring(self.fixture.manifest))
        new_manifest.set("session", new.session)
        new_manifest.set("directory", str(new_folder))
        (new_folder / "manifest.xml").write_bytes(ET.tostring(new_manifest, encoding="utf-8"))
        self.fixture.config = new
        self.receipt()
        self.activate()
        pointer = self.connection / "activation.json"
        newer_pointer = pointer.read_bytes()
        held = []
        calls = []
        real_check = FileClient.check_manifest

        class ObservedLock:
            def __enter__(inner):
                inner.lock = ClientLock(self.connection / "activation.lock")
                inner.lock.__enter__()
                held.append(True)
                return inner

            def __exit__(inner, *args):
                held.pop()
                return inner.lock.__exit__(*args)

        def close_after_first_validation(client):
            self.assertTrue(held, "Manifest validation must remain inside the publication lock")
            result = real_check(client)
            calls.append(client.config.session)
            if len(calls) == 1:
                old_path = self.fixture.session / "manifest.xml"
                manifest = ET.fromstring(old_path.read_bytes())
                manifest.set("state", "closed")
                old_path.write_bytes(ET.tostring(manifest, encoding="utf-8"))
            return result

        with patch.object(bootstrap, "ClientLock", return_value=ObservedLock()), \
                patch.object(FileClient, "check_manifest", close_after_first_validation):
            self.assert_code("manifest-binding-mismatch", lambda: bootstrap.activate(
                self.connection, old.session, old.project_key, old.process_id))
        self.assertEqual([old.session], calls)
        self.assertEqual(newer_pointer, pointer.read_bytes())
        self.assertEqual(new.session, self.selected()[0].session)

    def test_activation_null_array_and_scalar_are_controlled_errors(self):
        self.activate()
        path = self.connection / "activation.json"
        original = path.read_bytes()
        for value in (None, [], [1], 3, "session"):
            with self.subTest(value=value):
                self.write_json(path, value)
                self.assert_code("invalid-activation", self.selected)
        path.write_bytes(original)
        self.assertEqual(self.fixture.config.session, self.selected()[0].session)

    def test_ready_null_array_and_scalar_are_controlled_errors(self):
        config = self.activate()
        path = config.output_root.parent / "READY.json"
        original = path.read_bytes()
        for value in (None, [], [1], 3, "READY"):
            with self.subTest(value=value):
                self.write_json(path, value)
                self.assert_code("activation-not-committed", self.selected)
        path.write_bytes(original)
        self.assertEqual(config, self.selected()[0])

    def test_ap18_crash_manifest_does_not_block_but_live_session_blocks(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        # Initialize a clean connection with an existing crash manifest (state="open", dead PID)
        conn = self.base / "AP18Conn"
        cid = self.fixture.config.project_path[6:]
        pname = self.fixture.config.project_name
        setup.initialize(conn, cid, pname, Path(sys.executable), root=KIT)
        crash_dir = conn / "bridge-data" / ("9" * 32)
        crash_dir.mkdir(parents=True)
        crash_m = ET.Element("bridge", state="open", session="9" * 32, directory=str(crash_dir),
                             projectType="DesktopCloud",
                             projectPath="cloud:" + cid, projectName=pname, projectKey="crash-key",
                             processId="99999",
                             startedUtc=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
        crash_bytes = ET.tostring(crash_m, encoding="utf-8")
        crash_path = crash_dir / "manifest.xml"
        crash_path.write_bytes(crash_bytes)

        # 1. Dead PID crash manifest must NOT block initialize or update, and must NEVER be edited:
        dead_probe = lambda _pid: ("dead", None)
        setup.initialize(conn, cid, pname, Path(sys.executable), root=KIT, probe=dead_probe)
        res = setup.update(conn, root=KIT, probe=dead_probe, sync_envs=False)
        self.assertIn("Citavi-Verbinden.cs", res["instruction"])
        self.assertEqual(crash_path.read_bytes(), crash_bytes)

        # 2. Live PID open manifest MUST block both initialize and update:
        live_probe = lambda _pid: ("alive", alive_before)
        with self.assertRaisesRegex(ValueError, "Close the existing bridge"):
            setup.initialize(conn, cid, pname, Path(sys.executable), root=KIT, probe=live_probe)
        with self.assertRaisesRegex(ValueError, "Close the existing bridge"):
            setup.update(conn, root=KIT, probe=live_probe, sync_envs=False)

    def test_ap18_edit_build_update_start_cycle(self):
        import shutil
        spec_b = importlib.util.spec_from_file_location("ap18_build", ROOT / "tools/build.py")
        build_mod = importlib.util.module_from_spec(spec_b)
        spec_b.loader.exec_module(build_mod)

        kit_copy = self.base / "kit-copy"
        shutil.copytree(KIT, kit_copy, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
        conn = self.base / "AP18Cycle"
        cid = self.fixture.config.project_path[6:]
        pname = self.fixture.config.project_name

        # Use real kit_identity (bypass setUp mock) on the copied kit
        real_kid = host.kit_identity.__wrapped__ if hasattr(host.kit_identity, "__wrapped__") else None
        # Reload a fresh unpatched host_adapter/setup view by stopping patch temporarily:
        with patch.object(host, "kit_identity", side_effect=lambda r=KIT: importlib.reload(host).kit_identity(r)):
            pass
        # Compute real kit_id directly via tools/build.py:
        r1 = build_mod.build_kit(kit_copy)
        with patch.object(setup, "kit_identity", return_value=r1["kit_id"]):
            m1 = setup.initialize(conn, cid, pname, Path(sys.executable), root=kit_copy)
        self.assertEqual(m1["kit_id"], r1["kit_id"])

        # Edit a bundled doc in kit_copy -> rebuild -> kit_id changes!
        readme = kit_copy / "PORTABLE.md"
        readme.write_text(readme.read_text(encoding="utf-8") + "\n<!-- ap18 test bump -->\n", encoding="utf-8")
        r2 = build_mod.build_kit(kit_copy)
        self.assertNotEqual(r1["kit_id"], r2["kit_id"])

        # Stale machine.json triggers machine-settings-mismatch naming machine.json and setup.py update:
        with self.assertRaises(BridgeError) as caught:
            host.machine_settings(conn, r2["kit_id"])
        self.assertEqual(caught.exception.code, "machine-settings-mismatch")
        self.assertEqual(caught.exception.details.get("stale_side"), "machine.json")
        self.assertIn("setup.py update", caught.exception.details.get("hint", ""))

        # Run setup.update -> machine.json updated with new kit_id and unchanged project binding:
        with patch.object(setup, "kit_identity", return_value=r2["kit_id"]):
            upd = setup.update(conn, root=kit_copy, sync_envs=False)
        self.assertEqual(upd["machine"]["kit_id"], r2["kit_id"])
        self.assertEqual(upd["machine"]["cloud_id"], cid)
        self.assertEqual(upd["machine"]["project_name"], pname)

        # Startup check now succeeds against the new kit_id!
        verified = host.machine_settings(conn, r2["kit_id"])
        self.assertEqual(verified["kit_id"], r2["kit_id"])

    def test_rc2_p1_1_missing_manifest_unknown_state_and_identity_mismatch_block_takeover_zero_requests(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 22222: ("alive", alive_before)}
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        s1_cfg = self.activate()
        mgr.acquire()
        s2_token = "b" * 32
        s2_cfg = self._make_new_session(s2_token, pid=22222)
        s1_manifest_path = self.fixture.session / "manifest.xml"
        orig_bytes = s1_manifest_path.read_bytes()

        # Case (a): Missing manifest.xml on S1 -> treated as unknown, MUST block switch to S2 (0 requests!)
        s1_manifest_path.unlink()
        self.assert_code("other-session-active", mgr.acquire)
        self.assertEqual(mgr.bound_config.session, s1_cfg.session)

        # Case (b): Unexpected state="starting" on S1 -> unknown, MUST block switch to S2 (0 requests!)
        m_bad = ET.fromstring(orig_bytes)
        m_bad.set("state", "starting")
        s1_manifest_path.write_bytes(ET.tostring(m_bad, encoding="utf-8"))
        self.assert_code("other-session-active", mgr.acquire)
        self.assertEqual(mgr.bound_config.session, s1_cfg.session)

        # Case (c): Tampered identity (wrong processId, even with state="closed") on S1 -> unknown, MUST block switch!
        m_pid = ET.fromstring(orig_bytes)
        m_pid.set("state", "closed")
        m_pid.set("processId", "99999")
        s1_manifest_path.write_bytes(ET.tostring(m_pid, encoding="utf-8"))
        self.assert_code("other-session-active", mgr.acquire)
        self.assertEqual(mgr.bound_config.session, s1_cfg.session)
        self.assertFalse(list((self.fixture.bridge / s1_cfg.session).glob("*.request.xml")))
        self.assertFalse(list((self.fixture.bridge / s2_cfg.session).glob("*.request.xml")))

    def test_rc2_p1_2_removed_ready_or_tampered_binding_after_bind_rejected_zero_requests(self):
        from datetime import datetime, timedelta, timezone
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            probe=lambda pid: ("alive", alive_before),
        )
        s1_cfg = self.activate()
        mgr.acquire()
        ready_path = s1_cfg.output_root.parent / "READY.json"
        ready_backup = ready_path.read_bytes()

        # Removing READY.json after initial bind MUST reject subsequent call with 0 published requests!
        ready_path.unlink()
        self.assert_code("activation-not-committed", mgr.acquire)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

        # Restore READY.json, then tamper binding.json -> MUST reject with binding-hash-mismatch!
        ready_path.write_bytes(ready_backup)
        binding_path = s1_cfg.output_root.parent / "binding.json"
        binding_path.write_bytes(binding_path.read_bytes() + b" ")
        self.assert_code("binding-hash-mismatch", mgr.acquire)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_rc2_p1_3_activation_switch_during_client_lock_wait_aborts_before_publish_zero_requests(self):
        import threading
        import time
        from datetime import datetime, timedelta, timezone
        from citavi_bridge_mcp.tools import invoke
        alive_before = datetime.now(timezone.utc) - timedelta(seconds=60)
        states = {12345: ("alive", alive_before), 22222: ("alive", alive_before)}
        mgr = host.SessionManager(
            self.connection, KIT_ID, self.machine,
            probe=lambda pid: states.get(pid, ("dead", None)),
        )
        s1_cfg = self.activate()
        t1, _ = mgr.acquire()
        # Hold S1/client.lock while bridge_status waits; during wait, activate S2, then release lock!
        lock_path = self.fixture.session / "client.lock"
        s2_token = "c" * 32
        holder_ready = threading.Event()

        def hold_and_switch():
            with ClientLock(lock_path, wait_seconds=0.0):
                holder_ready.set()
                time.sleep(0.15)
                self._make_new_session(s2_token, pid=22222)
                time.sleep(0.05)

        t = threading.Thread(target=hold_and_switch)
        t.start()
        self.assertTrue(holder_ready.wait(timeout=3.0))
        try:
            res = invoke(t1, "bridge_status")
        finally:
            t.join(timeout=5.0)
        self.assertEqual(res["control"]["outcome"], "rejected-before-publication")
        self.assertEqual(res["control"]["code"], "other-session-active")
        self.assertFalse(list((self.fixture.bridge / s1_cfg.session).glob("*.request.xml")))
        self.assertFalse(list((self.fixture.bridge / s2_token).glob("*.request.xml")))

    def test_rc2_p2_1_missing_ready_on_initial_bind_is_structured_bridge_error(self):
        import asyncio
        from mcp import Client
        s1_cfg = self.activate()
        (s1_cfg.output_root.parent / "READY.json").unlink()
        server = host.build_server(self.connection, KIT_ID, self.machine)

        async def run():
            async with Client(server) as client:
                reply = await client.call_tool("bridge_status", {})
                self.assertTrue(reply.is_error)
                ctrl = reply.structured_content["control"]
                self.assertEqual(ctrl["outcome"], "rejected-before-publication")
                self.assertEqual(ctrl["code"], "activation-not-committed")
                self.assertIsNone(ctrl["session"])
                bad = await client.call_tool("list_references", {"extra": 1})
                self.assertTrue(bad.is_error)
                self.assertIn("session", bad.structured_content["control"])
                self.assertIsNone(bad.structured_content["control"]["session"])

        asyncio.run(run())
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_rc2_p2_2_failed_sync_in_update_leaves_machine_and_macro_unchanged_and_retry_succeeds(self):
        conn = self.base / "AP18Atomic"
        cid = self.fixture.config.project_path[6:]
        pname = self.fixture.config.project_name
        setup.initialize(conn, cid, pname, Path(sys.executable), root=KIT)
        before_machine = (conn / "machine.json").read_bytes()
        before_macro = (conn / "Citavi-Verbinden.cs").read_bytes()

        new_kid = "f" * 64
        with patch.object(setup, "kit_identity", return_value=new_kid), \
             patch.object(setup, "sync_environments", side_effect=ValueError("simulated sync failure")):
            with self.assertRaisesRegex(ValueError, "simulated sync failure"):
                setup.update(conn, root=KIT, sync_envs=True)

        # Files MUST stay byte-identical to pre-update state after failed sync!
        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
        self.assertEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)

        # Clean retry once sync succeeds updates machine.json & macro cleanly:
        with patch.object(setup, "kit_identity", return_value=new_kid), \
             patch.object(setup, "sync_environments", return_value=None):
            res = setup.update(conn, root=KIT, sync_envs=True)
        self.assertEqual(res["machine"]["kit_id"], new_kid)
        self.assertNotEqual((conn / "machine.json").read_bytes(), before_machine)


if __name__ == "__main__":
    unittest.main(verbosity=2)
