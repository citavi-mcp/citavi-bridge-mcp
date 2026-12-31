"""1.4.1: one tool list in every state, and set-up to operation without a second initialize."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tests")]

import bootstrap
import host_adapter as host
from fixtures import Fixture, activate_fixture
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from mcp import Client
from mcp.client.stdio import StdioServerParameters

ALL_GROUPS = "core,search,knowledge,analysis,pdf,semantic,write"
SETUP_TOOLS = {"setup_status", "setup_initialize", "setup_update", "setup_rebind"}
CLOUD_ID = "c" + "7" * 32

# The real adapter over real stdio. Only the download of the Python environments is replaced: a flag file next to the
# connection folder makes it fail like a missing network.
RUNNER = """
import sys, time
from pathlib import Path
root = Path(sys.argv.pop(1)); flag = Path(sys.argv.pop(1))
sys.path[:0] = [str(root), str(root / "src")]
import setup, host_adapter
def fake_sync(connection, kit, uv, *, offline=False, env_names=setup.ENV_NAMES):
    with open(flag.parent / "syncs", "a") as log:
        log.write("x")
    time.sleep(1)
    if flag.exists():
        raise ValueError("uv sync failed for Python-Umgebung: kein Netz")
    for name in env_names:
        (Path(connection) / name).mkdir(exist_ok=True)
        (Path(connection) / name / "pyvenv.cfg").write_text("version = 3.12.0\\n", encoding="utf-8")
setup.sync_environments = fake_sync
setup.citavi_will_ask = lambda connection: False
raise SystemExit(host_adapter.main())
"""


def tree(folder: Path) -> dict:
    """Every file except the protocol and the lock files."""
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*")
            if path.is_file() and path.relative_to(folder).parts[0] != "Logs" and path.suffix != ".lock"}


class Switch(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cb-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.connection = self.base / "v"
        self.connection.mkdir()
        self.flag = self.base / "no-network"
        self.runner = self.base / "runner.py"
        self.runner.write_text(RUNNER, encoding="utf-8")
        self.identity = host.kit_identity(ROOT)

    def folder_from_1_4_0(self, mode="readonly"):
        """A connection folder whose kit_id belongs to the release before this one."""
        fixture = Fixture(self.base / ("fake-" + self.connection.name), cloud=True)
        self.addCleanup(fixture.close)
        for name in ("Sessions", "Launches", "Logs", "Inputs"):
            (self.connection / name).mkdir(exist_ok=True)
        bridge = self.connection / "bridge-data"
        fixture.bridge.rename(bridge)
        fixture.bridge, fixture.session = bridge, bridge / fixture.config.session
        fixture.config = replace(fixture.config, bridge_root=bridge, process_id=os.getpid(),
                                 implementation_version=BRIDGE_IMPLEMENTATION_VERSION)
        fixture.manifest.set("directory", str(fixture.session))
        fixture.manifest.set("processId", str(os.getpid()))
        fixture.manifest.set("implementationVersion", BRIDGE_IMPLEMENTATION_VERSION)
        fixture.manifest.set("state", "closed")
        fixture.write_manifest()
        config = fixture.config
        self.machine = {
            "schema": 1, "kit_id": "0" * 64, "kit_version": "1.4.0", "project_type": "DesktopCloud",
            "read_only": mode == "readonly", "write_mode": mode, "project_name": config.project_name,
            "cloud_id": config.project_path[6:], "bridge_root": str(bridge),
            "input_roots": [str(self.connection / "Inputs")], "uv_executable": sys.executable,
        }
        (self.connection / "machine.json").write_text(json.dumps(self.machine), encoding="utf-8")
        self.fixture = fixture

    def connect_citavi(self):
        """What clicking «Citavi Bridge verbinden…» does."""
        fixture, config = self.fixture, self.fixture.config
        fixture.manifest.set("state", "open")
        fixture.write_manifest()
        (self.connection / "Launches" / (config.session + ".xml")).write_bytes(ET.tostring(ET.Element(
            "launch", session=config.session, project_key=config.project_key, process_id=str(config.process_id))))
        activate_fixture(bootstrap, self.connection, config.session, config.project_key, config.process_id, root=ROOT)
        fixture.start()

    def client(self, toolsets=""):
        env = {"CITAVI_MCP_ALLOW_SETUP": "1", "CITAVI_MCP_TOOLSETS": toolsets, "PYTHONDONTWRITEBYTECODE": "1",
               "CITAVI_UV_EXECUTABLE": sys.executable, "LOCALAPPDATA": str(self.base / "appdata")}
        return Client(StdioServerParameters(command=sys.executable, env=env, args=[
            "-B", str(self.runner), str(ROOT), str(self.flag), "--connection-dir", str(self.connection)]), mode="legacy")

    async def listed(self, client):
        return [tool.model_dump(mode="json") for tool in (await client.list_tools()).tools]

    async def call(self, client, name, **arguments):
        return (await client.call_tool(name, arguments)).structured_content

    async def test_the_list_is_the_same_before_and_after_the_update(self):
        for toolsets in ("", ALL_GROUPS):
            with self.subTest(toolsets=toolsets):
                self.connection = self.base / ("v" + str(len(toolsets)))
                self.connection.mkdir()
                self.machine = None
                self.folder_from_1_4_0() if not toolsets else self.folder_from_1_4_0("CloudOriginalWrites")
                async with asyncio.timeout(60), self.client(toolsets) as client:
                    before = await self.listed(client)
                    self.assertLessEqual(SETUP_TOOLS | {"bridge_status"}, {tool["name"] for tool in before})
                    done = await self.call(client, "setup_update")
                    self.assertEqual(done["control"]["outcome"], "success", done)
                    self.assertEqual(before, await self.listed(client))
                    async with self.client(toolsets) as fresh:
                        self.assertEqual(before, await self.listed(fresh))

    async def test_an_empty_folder_lists_the_same_tools_as_a_ready_one(self):
        async with asyncio.timeout(60), self.client(ALL_GROUPS) as client:
            before = await self.listed(client)
            names = {tool["name"] for tool in before}
            self.assertIn("make_change", names)
            done = await self.call(client, "setup_initialize", project_name="CitaviBridgeTest-X", cloud_id=CLOUD_ID)
            self.assertEqual(done["control"]["outcome"], "success", done)
            self.assertEqual(done["control"]["setup_state"], "ready")
            self.assertIs(done["control"]["reload_required"], False)
            self.assertEqual(before, await self.listed(client))
            self.assertEqual((await self.call(client, "index_status"))["control"]["outcome"], "success")

    async def test_update_then_reading_tools_in_the_same_process(self):
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client("search") as client:
            refused = await self.call(client, "index_status")
            self.assertEqual(refused["control"]["code"], "setup-required", refused)
            done = await self.call(client, "setup_update")
            self.assertEqual(done["control"]["outcome"], "success", done)
            self.assertNotIn("reload_required", done["control"])
            self.assertNotIn("neu laden", json.dumps(done, ensure_ascii=False))
            self.assertEqual((await self.call(client, "index_status"))["control"]["outcome"], "success")
            self.connect_citavi()
            status = await self.call(client, "bridge_status", verbose=True)
            self.assertEqual(status["control"]["outcome"], "success", status)
            self.assertIs(status["control"]["reload_recommended"], False)
            self.assertIs(status["control"]["setup_mode"], False)
            titles = await self.call(client, "list_references", limit=2)
            self.assertEqual(titles["control"]["outcome"], "success", titles)
            after = await self.call(client, "setup_status")
            self.assertEqual(after["control"]["setup_state"], "ready")
            self.assertNotIn("reload_required", after["control"])

    async def test_every_operating_tool_refuses_before_set_up_and_touches_nothing(self):
        for state in ("update_required", "needs_initialization"):
            with self.subTest(state):
                if state == "update_required":
                    self.folder_from_1_4_0("CloudOriginalWrites")
                else:
                    self.connection = self.base / "empty"
                    self.connection.mkdir()
                async with asyncio.timeout(60), self.client(ALL_GROUPS) as client:
                    names = [tool.name for tool in (await client.list_tools()).tools]
                    before = tree(self.connection)
                    operating = [name for name in names if name not in SETUP_TOOLS]
                    self.assertGreater(len(operating), 30)
                    for name in operating + ["prepare_field_edit", "prepare_undo"]:
                        reply = await self.call(client, name)
                        self.assertEqual(reply["control"]["code"], "setup-required", (name, reply))
                        self.assertEqual(reply["control"]["setup_state"], state)
                        self.assertTrue(reply["control"]["next_step"])
                    self.assertEqual(before, tree(self.connection))
                    self.assertEqual(list(self.connection.rglob("*.request.xml")), [])

    async def test_a_broken_update_changes_nothing_and_the_second_try_works(self):
        for cause in ("network", "locked file"):
            with self.subTest(cause):
                self.connection = self.base / cause.split()[0]
                self.connection.mkdir()
                self.folder_from_1_4_0()
                environment = self.connection / "Python-Umgebung"
                environment.mkdir()
                (environment / "pyvenv.cfg").write_text("alt", encoding="utf-8")
                async with asyncio.timeout(60), self.client() as client:
                    before = tree(self.connection)
                    if cause == "network":
                        self.flag.touch()
                        failed = await self.call(client, "setup_update")
                        self.flag.unlink()
                    else:
                        with (environment / "pyvenv.cfg").open("rb"):
                            failed = await self.call(client, "setup_update")
                    self.assertEqual(failed["control"]["outcome"], "rejected-before-publication", failed)
                    self.assertTrue(failed["control"]["hint"])
                    if cause == "locked file":
                        self.assertIn("anderes Programm", failed["control"]["hint"])
                    after = tree(self.connection)
                    self.assertEqual({k: v for k, v in before.items() if not k.startswith("bridge-data/")},
                                     {k: v for k, v in after.items() if not k.startswith("bridge-data/")})
                    self.assertEqual((environment / "pyvenv.cfg").read_text(encoding="utf-8"), "alt")
                    self.assertEqual((await self.call(client, "index_status"))["control"]["code"], "setup-required")
                    again = await self.call(client, "setup_update")
                    self.assertEqual(again["control"]["outcome"], "success", again)

    async def test_the_other_chat_follows_without_a_restart(self):
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client("search") as first, self.client("search") as second:
            self.assertEqual((await self.call(second, "index_status"))["control"]["code"], "setup-required")
            self.assertEqual((await self.call(first, "setup_update"))["control"]["outcome"], "success")
            self.assertEqual((await self.call(second, "index_status"))["control"]["outcome"], "success")
            current = await self.call(second, "setup_update")
            self.assertEqual(current["control"]["outcome"], "success", current)
            self.assertEqual(current["control"]["code"], "setup-update-not-required")

    async def test_both_chats_update_at_once(self):
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client() as first, self.client() as second:
            answers = await asyncio.gather(self.call(first, "setup_update"), self.call(second, "setup_update"))
            outcomes = [answer["control"]["outcome"] for answer in answers]
            self.assertIn("success", outcomes, answers)
            for answer in answers:
                self.assertIn(answer["control"].get("code"), (None, "setup-update-not-required", "setup-busy"), answer)
            for client in (first, second):
                self.assertEqual((await self.call(client, "setup_update"))["control"]["code"], "setup-update-not-required")
        self.assertEqual((self.base / "syncs").read_text(), "x", "the environments were built twice")

    async def test_a_server_that_starts_while_another_updates_waits_instead_of_exiting(self):
        from citavi_bridge_mcp.safety import ClientLock
        self.folder_from_1_4_0()
        lock = ClientLock(self.connection / "setup.lock")
        lock.__enter__()
        try:
            async with asyncio.timeout(60), self.client() as client:
                busy = await self.call(client, "bridge_status")
                self.assertEqual(busy["control"]["code"], "setup-required", busy)
                self.assertIn("anderes Chatfenster", busy["control"]["next_step"])
                lock.__exit__(None, None, None)
                lock = None
                self.assertEqual((await self.call(client, "setup_update"))["control"]["outcome"], "success")
        finally:
            if lock is not None:
                lock.__exit__(None, None, None)

    async def test_writing_right_after_the_switch_is_refused_as_after_a_fresh_start(self):
        calls = (("create_archive", {}), ("make_change", {"operation": "field_edit", "arguments": {}}),
                 ("save_project", {"plan_sha256": "0" * 64}), ("rebaseline_write_state", {}))
        for mode in ("readonly", "CloudOriginalWrites"):
            with self.subTest(mode):
                self.connection = self.base / mode
                self.connection.mkdir()
                self.folder_from_1_4_0(mode)
                async with asyncio.timeout(60), self.client("write") as client:
                    self.assertEqual((await self.call(client, "setup_update"))["control"]["outcome"], "success")
                    switched = [(await self.call(client, name, **arguments))["control"] for name, arguments in calls]
                    async with self.client("write") as fresh:
                        started = [(await self.call(fresh, name, **arguments))["control"] for name, arguments in calls]
                self.assertEqual([(c["outcome"], c.get("code")) for c in switched],
                                 [(c["outcome"], c.get("code")) for c in started])
                for control in switched:
                    self.assertNotEqual(control["outcome"], "success", control)
                self.assertEqual(list(self.connection.rglob("*.request.xml")), [])

    async def test_setup_tools_in_operation_keep_the_binding(self):
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client() as client:
            await self.call(client, "setup_update")
            before = (self.connection / "machine.json").read_bytes()
            again = await self.call(client, "setup_initialize", project_name="Anderes", cloud_id="c" + "9" * 32)
            self.assertEqual(again["control"]["code"], "already-initialized", again)
            self.assertIs(again["control"]["setup_mode"], False)
            current = await self.call(client, "setup_update")
            self.assertEqual(current["control"]["code"], "setup-update-not-required")
            self.assertEqual(before, (self.connection / "machine.json").read_bytes())

    async def test_setup_update_waits_for_a_running_or_unclear_order(self):
        from citavi_bridge_mcp.safety import ClientLock
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client() as client:
            with ClientLock(self.fixture.session / "rebaseline-job.lock"):
                for _state in ("update_required",):
                    refused = await self.call(client, "setup_update")
                    self.assertEqual(refused["control"]["code"], "setup-update-busy", refused)
                    self.assertEqual((self.connection / "machine.json").read_text(encoding="utf-8"),
                                     json.dumps(self.machine))
            self.assertEqual((await self.call(client, "setup_update"))["control"]["outcome"], "success")
            ledger = self.base / "appdata" / "CitaviFileBridge" / "safety" / self.machine["cloud_id"]
            ledger.mkdir(parents=True)
            (ledger / "cloud-write-safety.xml").write_text(
                '<cloudWriteSafety schema="1" activeOutcome="failed-or-unknown" permanentSaveBlocked="false"/>',
                encoding="utf-8")
            unclear = await self.call(client, "setup_update")
            self.assertEqual(unclear["control"]["code"], "setup-update-busy", unclear)

    async def test_an_older_server_never_takes_a_newer_folder_back(self):
        self.folder_from_1_4_0()
        newer = json.dumps({**self.machine, "kit_version": "99.0.0"})
        (self.connection / "machine.json").write_text(newer, encoding="utf-8")
        async with asyncio.timeout(60), self.client() as client:
            for name in ("setup_update", "index_status"):
                refused = (await self.call(client, name))["control"]
                self.assertNotEqual(refused["outcome"], "success", refused)
            self.assertEqual(refused["setup_state"], "extension_outdated", refused)
            await self.call(client, "setup_rebind", cloud_id=CLOUD_ID, project_name="Anderes")
        self.assertEqual((self.connection / "machine.json").read_text(encoding="utf-8"), newer)

    async def test_a_server_already_in_operation_does_not_take_a_newer_folder_back(self):
        """It has passed the check at its start, and the folder moved on to a later release after that."""
        self.folder_from_1_4_0()
        async with asyncio.timeout(60), self.client() as client:
            self.assertEqual((await self.call(client, "setup_update"))["control"]["outcome"], "success")
            machine = json.loads((self.connection / "machine.json").read_text(encoding="utf-8"))
            (self.connection / "machine.json").write_text(
                json.dumps({**machine, "kit_id": "9" * 64, "kit_version": "99.0.0"}), encoding="utf-8")
            before = tree(self.connection)
            refused = await self.call(client, "setup_rebind", cloud_id=CLOUD_ID, project_name="Anderes")
            self.assertEqual(refused["control"]["outcome"], "rejected-before-publication", refused)
            self.assertEqual(refused["control"]["code"], "extension-outdated", refused)
            self.assertEqual(before, tree(self.connection))

    async def test_no_writing_tool_reaches_citavi_without_an_authorized_mode(self):
        from citavi_bridge_mcp.server import OPERATION_TOOLS, _TOOL_ARG_SPECS, folded_tools
        self.folder_from_1_4_0()
        async with asyncio.timeout(120), self.client("write") as client:
            await self.call(client, "setup_update")
            self.connect_citavi()
            names = {tool["name"] for tool in await self.listed(client)}
            async with self.client() as reading:
                names -= {tool["name"] for tool in await self.listed(reading)}
            plan = {"plan_id": "0" * 64}
            calls = [("make_change", {"operation": name, "arguments": plan})
                     for name in ("apply_chapter_plan", "undo_chapter_plan")]
            calls += [(tool, {"operation": name, "arguments": {}}) for tool in OPERATION_TOOLS
                      for name in folded_tools(_TOOL_ARG_SPECS)]
            calls += [(name, {}) for name in sorted(names - set(OPERATION_TOOLS))]
            before = len(self.fixture.requests)
            for name, arguments in calls:
                reply = await client.call_tool(name, arguments)
                control = (reply.structured_content or {}).get("control", {})
                if name != "describe_write_schemas":  # only describes the arguments, asks nobody
                    self.assertNotEqual(control.get("outcome"), "success", (name, arguments, control))
                self.assertEqual(len(self.fixture.requests), before, (name, arguments, control))
        self.assertFalse((self.connection / "Index").exists())


class Pending(unittest.TestCase):
    def test_the_local_record_is_found_and_a_broken_folder_counts_as_busy(self):
        from unittest import mock
        from citavi_bridge_mcp import pending
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict("os.environ", {"LOCALAPPDATA": temp}):
            name = host._safety_id({"project_type": "DesktopSQLite", "project_path": "C:\\a\\Projekt.ctv6"})
            self.assertRegex(name, r"\Alocal-[0-9A-F]{32}\Z")
            record = Path(temp) / "CitaviFileBridge" / "safety" / name
            record.mkdir(parents=True)
            (record / "cloud-write-safety.xml").write_text(
                '<cloudWriteSafety schema="1" activeOutcome="failed-or-unknown"/>', encoding="utf-8")
            self.assertEqual(pending.unclear(name), pending.UNCLEAR_ORDER)
            (Path(temp) / "bridge-data").write_text("x", encoding="utf-8")
            self.assertEqual(pending.running(Path(temp).resolve()), pending.UNREADABLE)

    def test_a_failed_switch_is_not_reported_as_success(self):
        from unittest import mock
        import setup
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            folder = Path(temp).resolve() / "v"
            folder.mkdir()

            async def run():
                server = host.build_server(folder, root=ROOT, initial_state="needs_initialization",
                                           uv_executable=Path(sys.executable).resolve(), sync_envs=False)
                async with Client(server) as client:
                    with mock.patch.object(host.Runtime, "switch", return_value=("blocked", "kit-file-changed")):
                        return await client.call_tool("setup_initialize", {"project_name": "X", "cloud_id": CLOUD_ID})

            reply = asyncio.run(run())
            self.assertTrue(reply.is_error)
            self.assertEqual(reply.structured_content["control"]["outcome"], "rejected-before-publication")
            self.assertEqual(len(reply.structured_content["data"]["next_steps"]), 1)


if __name__ == "__main__":
    unittest.main()
