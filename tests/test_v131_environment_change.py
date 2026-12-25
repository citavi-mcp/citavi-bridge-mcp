"""1.3.1: an update says beforehand that Citavi will ask about the changed Python environment, but only if it will."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import Client

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import host_adapter as host
import setup
from citavi_bridge_mcp.guided_setup import build_setup_server
from citavi_bridge_mcp.hints import ENVIRONMENT_CHANGED_STEP

CLOUD_ID = "c" + "4" * 32
NAME = "CitaviBridgeTest-Umgebung"


def _alive(_pid):
    return "alive", datetime(2000, 1, 1, tzinfo=timezone.utc)


def write_environments(connection, home, uv="0.13.1", launcher=b"MZ launcher", names=setup.ENV_NAMES):
    for name in names:
        scripts = connection / name / "Scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (scripts / "python.exe").write_bytes(launcher)
        (connection / name / "pyvenv.cfg").write_text(f"home = {home}\nuv = {uv}\nversion_info = 3.12.13\n", encoding="utf-8")


class EnvironmentChange(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mcp-umgebung-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.connection = base / "Verbindung"
        self.python = base / "Python 3.12"
        self.python.mkdir()
        for name in ("python.exe", "python312.dll"):
            (self.python / name).write_bytes(b"MZ " + name.encode())
        self.store = base / "Lokal" / "CitaviBridge" / "RuntimeTrust"
        self.store.mkdir(parents=True)
        local = patch.dict("os.environ", LOCALAPPDATA=str(base / "Lokal"))
        local.start()
        self.addCleanup(local.stop)
        setup.initialize(self.connection, CLOUD_ID, NAME, Path(sys.executable), root=ROOT, sync_envs=False)
        write_environments(self.connection, self.python)
        self.confirm()
        self.calls = []

    def confirm(self):
        """What the dialog in Citavi stores after the click."""
        name, value = setup.runtime_trust(self.connection)
        (self.store / name).write_text(value, encoding="ascii")
        return self.store / name

    def sync(self, **new):
        """Stands in for uv. The old environments have already been moved away when it is called."""
        def fake(connection, _kit, _uv, *, offline=False, env_names=setup.ENV_NAMES):
            self.assertFalse((connection / env_names[0]).exists())
            self.calls.append(offline)
            if offline and new.get("offline_fails"):
                raise ValueError("uv sync failed for Python-Umgebung: offline")
            write_environments(connection, self.python, new.get("uv", "0.13.1"), new.get("launcher", b"MZ launcher"), env_names)
        return patch.object(setup, "sync_environments", side_effect=fake)

    def make_stale(self):
        path = self.connection / "machine.json"
        machine = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(dict(machine, kit_id="0" * 64)), encoding="utf-8")
        return json.loads(path.read_text(encoding="utf-8"))

    def update(self, **new):
        """The announcement of one update, checked in both places."""
        with self.sync(**new):
            result = setup.update(self.connection, root=ROOT)
        self.assertEqual(ENVIRONMENT_CHANGED_STEP in result["instruction"], result.get("citavi_will_ask", False))
        return result.get("citavi_will_ask", False)

    def test_an_update_is_announced_until_the_person_has_confirmed_it(self):
        self.assertFalse(self.update())
        self.assertTrue(self.update(uv="0.14.0"))
        self.assertTrue(self.update(uv="0.14.0"), "still not confirmed in Citavi")
        self.assertFalse(self.update(), "back to the confirmed environment")
        self.assertTrue(self.update(uv="0.14.0", launcher=b"MZ other launcher"))
        self.confirm()
        self.assertFalse(self.update(uv="0.14.0", launcher=b"MZ other launcher"))
        for name in ("python.exe", "python312.dll"):  # Python itself was updated, the environment stays the same
            (self.python / name).write_bytes(b"MZ newer " + name.encode())
            self.assertTrue(self.update(uv="0.14.0", launcher=b"MZ other launcher"), name)
            self.confirm()

    def test_nothing_is_announced_if_citavi_will_not_ask(self):
        pin = self.confirm()
        for damaged in (b"", b"0" * 63, b"A" * 64, b"0" * 65):  # refused by Citavi, never offered for confirmation
            pin.write_bytes(damaged)
            self.assertFalse(self.update(uv="0.14.0"), damaged)
        pin.unlink()  # never started: the normal first dialog
        self.assertFalse(self.update(uv="0.14.0"))
        self.assertEqual(list(self.store.iterdir()), [], "the adapter never writes there")

    def test_an_unreadable_environment_never_breaks_the_update(self):
        self.confirm()
        for settings in (b"version_info = 3.12.13\n", b"home = C:\\fehlt\n", b"home = C:\\a\0b\n", b"home = \xff\n"):
            (self.connection / "Python-Umgebung" / "pyvenv.cfg").write_bytes(settings)
            self.assertFalse(setup.citavi_will_ask(self.connection), settings)
        with patch.dict("os.environ", LOCALAPPDATA=""):  # must not fall back to the current folder
            self.assertFalse(self.update(uv="0.14.0"))
            del setup.os.environ["LOCALAPPDATA"]
            self.assertFalse(self.update(uv="0.14.0"))

    def test_folder_names_are_capitalised_like_in_citavi(self):
        # Results of String.ToUpperInvariant in .NET Framework 4.8
        for name, expected in (("Prüfung straße", "PRÜFUNG STRAßE"), ("µ ı ς ა", "µ ı ς ა"), ("é \U0001f4da ж", "É \U0001f4da Ж")):
            self.assertEqual(setup._upper_like_dotnet(name), expected)

    def test_a_failed_update_leaves_the_confirmed_environment_and_says_nothing(self):
        with self.sync(uv="0.14.0"), patch.object(setup, "_write_connection_files", side_effect=OSError("voll")):
            with self.assertRaises(OSError):
                setup.update(self.connection, root=ROOT)
        self.assertFalse(setup.citavi_will_ask(self.connection))

    def test_rebinding_announces_it_too(self):
        with self.sync(uv="0.14.0"):
            result = setup.rebind(self.connection, CLOUD_ID, NAME, root=ROOT, sync_envs=True)
        self.assertTrue(result["citavi_will_ask"])
        self.assertIn(ENVIRONMENT_CHANGED_STEP, result["instruction"])

    async def test_the_assistant_tells_the_person_and_keeps_saying_so(self):
        for tool, new, expected in (("setup_update", {}, False), ("setup_update", {"uv": "0.14.0"}, True),
                                    ("setup_rebind", {"uv": "0.15.0", "offline_fails": True}, True)):
            with self.subTest(tool, new=new), self.sync(**new):
                server = build_setup_server(self.connection, host.kit_identity(ROOT), root=ROOT, initial_state="update_required",
                                            existing_machine=self.make_stale(), probe=_alive)
                self.calls.clear()
                async with Client(server) as client:
                    before = (await client.call_tool("setup_status", {})).structured_content["data"]["next_steps"]
                    self.assertNotIn(ENVIRONMENT_CHANGED_STEP, before)
                    arguments = {"cloud_id": CLOUD_ID, "project_name": NAME} if tool == "setup_rebind" else {}
                    done = await client.call_tool(tool, arguments)
                    self.assertFalse(done.is_error, done.content)
                    self.assertEqual(self.calls, [True, False] if new.get("offline_fails") else [True])
                    later = [done, await client.call_tool("setup_status", {})]
                    if expected:  # a later new binding does not rebuild anything and must not hide the announcement
                        later.append(await client.call_tool("setup_rebind", {"cloud_id": CLOUD_ID, "project_name": NAME}))
                for answer in later:
                    self.assertEqual(answer.structured_content["data"]["next_steps"].count(ENVIRONMENT_CHANGED_STEP), int(expected))

    def test_the_named_button_exists_in_the_dialog(self):
        button = ENVIRONMENT_CHANGED_STEP.split("«")[1].split("»")[0]
        dialog = (ROOT / "distribution" / "Entry.cs.in").read_text(encoding="utf-8")
        self.assertIn(f'oldPin == null ? "Verbindung starten" : "{button}", "Abbrechen"', dialog)
        for name in ("docs/KI-EINRICHTUNG.md", "distribution/AddOn.md", "distribution/Makro.md", "distribution/README.md"):
            self.assertIn(f"**{button}**", (ROOT / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
