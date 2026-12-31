"""Texts and start behaviour for people without a technical background. All data is synthetic."""
from __future__ import annotations

from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "distribution"))
import bootstrap
import build_packages
import host_adapter
import setup
from citavi_bridge_mcp.guided_setup import build_setup_server
from citavi_bridge_mcp.hints import ACTIVATION_HINTS, CONTROL_HINTS, EXTENDED_CONTROL_HINTS, PLAIN_LANGUAGE, SETUP_ERROR_HINTS, hint_for_code, launch_steps, setup_error_hint
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.toolsets import ENV_VAR_NAME, UNKNOWN_TOOLSET_WARNING, resolve_toolsets
from test_v100_review import CLOUD_ID, ROOT, TempDirCase

CORE = {"bridge_status", "list_references", "get_field", "export_snapshot", "plan_word_chapters", "setup_status",
        "setup_initialize", "setup_update", "setup_rebind"}


class ConnectionCase(TempDirCase):
    def connection(self, write_mode="readonly", **kwargs):
        folder = self.base / write_mode
        name = "CitaviBridgeTest-Beispiel" if write_mode == "CloudTestWrites" else "Beispiel"
        setup.initialize(folder, CLOUD_ID, name, Path(sys.executable).resolve(), root=ROOT, write_mode=write_mode, **kwargs)
        return folder

    def guided(self, folder, **kwargs):
        folder.mkdir(exist_ok=True)
        return build_setup_server(folder, host_adapter.kit_identity(ROOT), root=ROOT, **{
            "initial_state": "needs_initialization", "sync_envs": False, **kwargs})


class SettingsAreNamedAsShown(unittest.TestCase):
    def test_every_text_uses_the_titles_of_the_settings(self):
        fields = json.loads((ROOT / "desktop" / "manifest.template.json").read_text(encoding="utf-8"))["user_config"]
        self.assertEqual({key: field["title"] for key, field in fields.items()}, {
            "connection_folder": "Verbindungsordner", "toolsets": "Werkzeuggruppen (optional)", "uv_path": "Pfad zu uv.exe (optional)"})
        self.assertIn(f"«{fields['toolsets']['title']}»", UNKNOWN_TOOLSET_WARNING)
        self.assertIn(f"«{fields['uv_path']['title']}»", (ROOT / "desktop" / "launch.cjs").read_text(encoding="utf-8"))
        for text in (fields["toolsets"]["description"], setup.QUICK_GUIDE, UNKNOWN_TOOLSET_WARNING, *(
                (ROOT / name).read_text(encoding="utf-8") for name in ("README.md", ".github/README.md", "docs/KI-EINRICHTUNG.md",
                                                                       "distribution/AddOn.md", "distribution/Makro.md"))):
            self.assertIn("search,analysis", text)


class UnknownToolset(ConnectionCase):
    def test_an_invalid_setting_never_grants_more_than_core(self):
        for value in ("write,foo", "all-readonly,write,serach", "search,", "alles", ("write", "foo")):
            with self.subTest(value=value):
                self.assertEqual(resolve_toolsets(value), (("core",), UNKNOWN_TOOLSET_WARNING))
        self.assertEqual(resolve_toolsets("search,analysis"), (("core", "search", "analysis"), None))

    async def test_server_starts_with_core_and_says_so(self):
        folder, log = self.connection("CloudTestWrites"), io.StringIO()
        for value, tools, warned in (("write", None, False), ("all-readonly,write,serach", CORE, True)):
            with mock.patch.dict("os.environ", {ENV_VAR_NAME: value}), redirect_stderr(log):
                async with Client(host_adapter.build_server(folder, root=ROOT)) as client:
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    self.assertEqual("apply_write_plan" in names, not warned)
                    if tools:
                        self.assertEqual(names, tools)
                    for name in ("setup_status", "bridge_status"):
                        control = (await client.call_tool(name, {})).structured_content["control"]
                        self.assertEqual(control.get("toolsets_warning"), UNKNOWN_TOOLSET_WARNING if warned else None)
                        self.assertEqual(control.get("adapter_read_only", False), warned)
            self.assertEqual(UNKNOWN_TOOLSET_WARNING in log.getvalue(), warned)

    async def test_guided_setup_says_so_too(self):
        with mock.patch.dict("os.environ", {ENV_VAR_NAME: "serach"}), redirect_stderr(io.StringIO()) as log:
            async with Client(self.guided(self.base / "neu")) as client:
                for name in ("setup_status", "bridge_status"):
                    control = (await client.call_tool(name, {})).structured_content["control"]
                    self.assertEqual(control["toolsets_warning"], UNKNOWN_TOOLSET_WARNING)
        self.assertIn(UNKNOWN_TOOLSET_WARNING, log.getvalue())


class DownloadsAreAnnounced(ConnectionCase):
    async def test_instructions_and_next_steps_announce_the_wait(self):
        folder = self.connection()
        machine = json.loads((folder / "machine.json").read_text(encoding="utf-8"))
        (folder / "machine.json").write_text(json.dumps({**machine, "kit_id": "0" * 64}), encoding="utf-8")
        for server in (self.guided(self.base / "neu"),
                       self.guided(folder, initial_state="update_required", existing_machine=machine)):
            self.assertIn("einige Minuten", server.instructions)
            async with Client(server) as client:
                steps = (await client.call_tool("setup_status", {})).structured_content["data"]["next_steps"]
            self.assertEqual(len([step for step in steps if "einige Minuten" in step]), 1)


class PlainWordsForPeople(ConnectionCase):
    def test_hints_name_the_tools_that_help(self):
        hints = {**CONTROL_HINTS, **EXTENDED_CONTROL_HINTS}
        for code, text in hints.items():
            with self.subTest(code=code):
                self.assertLessEqual(len(text), 512)
                self.assertNotIn("Rebaseline", text)
        for code in ("archive-evidence-missing", "archive-evidence-stale", "bridge-rejected-before-mutation", "permanent-save-blocked"):
            self.assertLess(hints[code].index("create_archive"), hints[code].index("verify_archive_evidence"))

    def test_every_server_asks_for_plain_language(self):
        with mock.patch.dict("os.environ", {ENV_VAR_NAME: "write"}):
            for server in (self.guided(self.base / "neu"), host_adapter.build_server(self.connection(), root=ROOT),
                           host_adapter.build_server(self.connection("CloudTestWrites"), root=ROOT)):
                self.assertIn(PLAIN_LANGUAGE, server.instructions)
                self.assertNotIn("Rebaseline", server.instructions.replace(PLAIN_LANGUAGE, ""))


class SetupErrorsInPlainGerman(ConnectionCase):
    def test_every_known_error_has_a_text(self):
        source = (ROOT / "setup.py").read_text(encoding="utf-8")
        for start, text in SETUP_ERROR_HINTS:
            with self.subTest(start=start):
                self.assertIn(start, source)
                self.assertTrue(setup_error_hint(ValueError(start + " C:/geheim")).startswith(text))
        for exc in (ValueError("C:/geheim"), PermissionError(13, "Access denied", "C:/geheim"), BridgeError("unknown-code")):
            text = setup_error_hint(exc)
            self.assertIn("nichts geändert", text)
            self.assertNotIn("geheim", text)
        self.assertEqual(setup_error_hint(BridgeError("some-code", hint="Fester Text.")), "Fester Text.")

    async def test_raw_text_moves_to_data(self):
        raw = "uv sync failed for Python-Umgebung: error: C:/geheim"
        stale = self.connection()
        current = (stale / "machine.json").read_text(encoding="utf-8")
        machine = json.loads(current)
        older = json.dumps({**machine, "kit_id": "0" * 64})
        for folder, state, tool, arguments, target in (
            (self.base / "neu", {}, "setup_initialize", {"cloud_id": CLOUD_ID, "project_name": "Beispiel"}, "initialize"),
            (stale, {"initial_state": "update_required", "existing_machine": machine}, "setup_update", {}, "update"),
            (stale, {}, "setup_rebind", {"cloud_id": CLOUD_ID, "project_name": "Beispiel"}, "rebind"),
        ):
            if target == "update":
                (stale / "machine.json").write_text(older, encoding="utf-8")
            elif target == "rebind":
                (stale / "machine.json").write_text(current, encoding="utf-8")
            with self.subTest(tool=tool), mock.patch.object(setup, target, side_effect=ValueError(raw)):
                async with Client(self.guided(folder, **state)) as client:
                    reply = (await client.call_tool(tool, arguments)).structured_content
                self.assertEqual(reply["control"]["code"], tool.replace("_", "-") + "-failed")
                self.assertEqual(reply["control"]["hint"], setup_error_hint(ValueError(raw)))
                self.assertEqual(reply["data"]["error_detail"], raw)

    async def test_missing_project_selection_names_the_next_step(self):
        async with Client(self.guided(self.base / "neu")) as client:
            for arguments, text in (({}, "Neues Projekt einrichten"), ({"project_name": "Beispiel"}, "keine weiteren Angaben")):
                reply = await client.call_tool("setup_initialize", {"use_selection": True, **arguments})
                self.assertEqual(reply.structured_content["control"]["code"], "invalid-project-selection")
                self.assertIn(text, reply.structured_content["control"]["hint"])


class FailedStartIsExplained(ConnectionCase):
    def report(self, error):
        arguments = ["bootstrap.py", "--connection-dir", str(self.base), "--session", "a", "--project-key", "k", "--process-id", "1"]
        with mock.patch.object(sys, "argv", arguments), mock.patch.object(bootstrap, "activate", side_effect=error), \
                redirect_stderr(io.StringIO()) as log:
            self.assertEqual(bootstrap.main(), 2)
        return dict(line.split(": ", 1) for line in log.getvalue().splitlines())

    def test_code_and_text_reach_the_bridge_window(self):
        for code in (*ACTIVATION_HINTS, "unknown-code"):
            with self.subTest(code=code):
                report = self.report(BridgeError(code))
                self.assertEqual(report["Citavi activation failed"], code)
                self.assertLessEqual(len(report["Kurz"]), 52)  # one line of the window, followed by " Öffne Details."
                self.assertIn("nichts geändert", report["Hinweis"])
        self.assertEqual(self.report(OSError("C:/geheim"))["Citavi activation failed"], "activation-failed")
        macro = (ROOT / "macro_addon.cs.in").read_text(encoding="utf-8")
        for prefix in report:
            self.assertIn(f'"{prefix}: "', macro)


class WrongModeIsExplained(unittest.TestCase):
    def test_next_steps_and_hint_say_what_to_do(self):
        for mode in ("readonly", "CloudTestWrites"):
            steps = " ".join(launch_steps(Path("C:/Verbindung"), mode))
            for text in (f"hat den Modus {mode}.", "Installieren.ps1", "«Bestehende Verbindung aktualisieren»", f"aus dem Ordner {mode} "):
                self.assertIn(text, steps)
        hint = hint_for_code("write-mode-manifest-mismatch")
        self.assertIn("«Bestehende Verbindung aktualisieren»", hint)
        self.assertLessEqual(len(hint), 512)

    def test_bridge_dialogs_describe_every_mode(self):
        entry = (ROOT / "distribution" / "Entry.cs.in").read_text(encoding="utf-8")
        for mode in build_packages.MODES:
            self.assertEqual(entry.count(f'{{"{mode}", "'), 1, mode)


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
class InstallerChecksFirst(TempDirCase):
    """Runs the real installer against a synthetic Citavi folder. Get-Process is replaced, so a running Citavi does not matter."""
    CLOSED = "function Get-Process {}; "
    OPEN = "function Get-Process { 'Citavi' }; "

    def setUp(self):
        super().setUp()
        self.addons = self.base / "Citavi 7" / "AddOns"
        self.package = self.base / "Paket's"
        for folder in (self.addons, self.addons.parent / "bin", self.package / "readonly"):
            folder.mkdir(parents=True)
        (self.addons.parent / "bin" / "Citavi.exe").write_bytes(b"synthetic")
        (self.package / "readonly" / "CitaviBridge.dll").write_bytes(b"dll")
        self.script = self.package / "Installieren.ps1"
        self.source = build_packages.installer(dict.fromkeys(build_packages.MODES, b"dll"))
        self.script.write_bytes(self.source)

    def run_script(self, prefix, arguments="-Mode readonly"):
        quote = lambda path: "'" + str(path).replace("'", "''") + "'"
        command = (f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {prefix}try {{ & {quote(self.script)} {arguments} "
                   f"-CitaviBin {quote(self.addons.parent / 'bin')} }} catch {{ $_.Exception.Message; exit 1 }}")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass", "-Command", command],
                              capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        return done.returncode, done.stdout

    def test_installs_and_keeps_the_previous_file(self):
        for expected in (["CitaviBridge.dll"], [".bak", "CitaviBridge.dll"]):
            self.assertEqual(self.run_script(self.CLOSED), (0, ""))
            self.assertEqual(sorted(".bak" if p.suffix == ".bak" else p.name for p in self.addons.iterdir()), expected)

    def test_open_citavi_and_missing_rights_stop_before_anything_else(self):
        (self.package / "readonly" / "CitaviBridge.dll").write_bytes(b"other")  # would fail the later hash check
        code, text = self.run_script(self.OPEN)
        self.assertEqual((code, list(self.addons.iterdir())), (1, []))
        self.assertIn("Citavi ist noch geöffnet. Es wurde nichts installiert.", text)
        subprocess.run(["icacls", str(self.addons), "/deny", "*S-1-1-0:(WD)"], check=True, capture_output=True)
        self.addCleanup(subprocess.run, ["icacls", str(self.addons), "/remove:d", "*S-1-1-0"], check=True, capture_output=True)
        code, text = self.run_script(self.OPEN)
        self.assertEqual((code, list(self.addons.iterdir())), (1, []))
        self.assertIn("fehlen dir die Schreibrechte", text)
        self.assertIn("Makro-ZIP", text)

    def test_dialog_offers_to_check_again(self):
        # Answers instead of windows: check again, then cancel at the first question.
        stub = ("\nfunction Show-BridgeChoice($Title, $Body, $Labels) { Write-Host ($Labels -join '|'); "
                "if ($Labels[0] -eq 'Erneut prüfen') { 0 } else { 2 } }\ntry {\n    Assert-BridgeInstallPath $CitaviBin")
        source = self.source.decode("utf-8-sig")
        self.assertEqual(source.count("\ntry {\n    Assert-BridgeInstallPath $CitaviBin"), 1)
        self.script.write_text(source.replace("\ntry {\n    Assert-BridgeInstallPath $CitaviBin", stub), encoding="utf-8-sig")
        code, text = self.run_script("$global:asked = 0; function Get-Process { if (++$global:asked -lt 3) { 'Citavi' } }; ", "")
        self.assertEqual((code, text.split("\n")), (0, ["Erneut prüfen|Abbrechen"] * 2 + [
            "Bestehende Verbindung aktualisieren|Neues Projekt einrichten|Abbrechen", ""]))
        self.assertEqual(list(self.addons.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
