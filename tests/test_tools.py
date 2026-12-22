import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from citavi_bridge_mcp.cli import main
from citavi_bridge_mcp.config import Config
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.tools import invoke
from test_client import Base
from unittest.mock import patch


class ArtifactTests(Base):
    def test_snapshot_exports_new_private_file(self):
        self.fixture.start()
        a = self.tools.export_snapshot("references")
        b = self.tools.export_snapshot("references")
        self.assertNotEqual(a["data"]["path"], b["data"]["path"])
        for item in (a, b):
            path = Path(item["data"]["path"])
            self.assertEqual(path.parent, self.fixture.output)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), item["data"]["sha256"])

    def test_export_filename_cannot_escape_root(self):
        for name in ("../escape", "C:\\escape", "/escape", "a.xml", "a/b", "a"*49):
            with self.subTest(name=name):
                self.assert_code("invalid-artifact-name", self.tools.export_snapshot, name)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_supplied_snapshot_plan_is_historical_and_inputs_unchanged(self):
        word, profile = self.fixture.word()
        snapshot = self.fixture.inputs / "snapshot.xml"
        snapshot.write_bytes(self.fixture.snapshot())
        before = {p:Path(p).read_bytes() for p in (word, profile, str(snapshot))}
        result = self.tools.plan_word_chapters(word, profile, str(snapshot))
        self.assertEqual(result["control"]["comparison_basis"], "provided-snapshot-not-current-database")
        self.assertTrue(result["data"]["ready_for_review"])
        self.assertEqual(result["data"]["matched_sources"], 1)
        plan = json.loads(Path(result["data"]["path"]).read_text(encoding="utf-8"))
        self.assertEqual(plan["assignments"][0]["paths"], [["§ 1 Synthetic chapter"]])
        self.assertEqual(plan["word_sha256"], hashlib.sha256(before[word]).hexdigest())
        self.assertEqual(before, {p:Path(p).read_bytes() for p in before})
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_default_plan_requests_fresh_snapshot(self):
        word, profile = self.fixture.word()
        self.fixture.start()
        result = self.tools.plan_word_chapters(word, profile)
        self.assertEqual(result["control"]["comparison_basis"], "fresh-bridge-snapshot")
        self.assertTrue(result["data"]["ready_for_review"])
        self.assertEqual([c.get("operation") for c in self.fixture.requests], ["snapshot"])

    def test_wrong_word_project_blocked_before_snapshot_request(self):
        word, profile = self.fixture.word("C:\\Wrong.ctv6")
        self.assert_code("word-project-binding-mismatch", self.tools.plan_word_chapters, word, profile)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))

    def test_wrong_snapshot_project_blocked(self):
        word, profile = self.fixture.word()
        snapshot = self.fixture.inputs / "wrong.xml"
        snapshot.write_bytes(self.fixture.snapshot("C:\\Wrong.ctv6"))
        self.assert_code("planner-snapshot-project-mismatch", self.tools.plan_word_chapters, word, profile, str(snapshot))

    def test_input_outside_roots_not_read(self):
        word, _ = self.fixture.word()
        secret = self.fixture.root / "secret.json"
        secret.write_text("not JSON")
        self.assert_code("path-outside-configured-roots", self.tools.plan_word_chapters, word, str(secret))

    def test_duplicate_profile_members_blocked(self):
        word, profile = self.fixture.word()
        Path(profile).write_text('{"heading_styles":["H1"],"heading_styles":["H2"]}')
        self.assert_code("duplicate-json-member", self.tools.plan_word_chapters, word, profile)

    def test_duplicate_zip_part_blocked(self):
        word, profile = self.fixture.word()
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(word, "a") as archive:
                archive.writestr("word/document.xml", "<bad/>")
        self.assert_code("word-archive-limits", self.tools.plan_word_chapters, word, profile)

    def test_cli_bind_requires_explicit_session_and_pins_identity(self):
        f = self.fixture
        settings = f.root / "settings.json"
        settings.write_text(json.dumps({"protocolVersion":6,"bridgeRoot":str(f.bridge),
                           "projectName":f.config.project_name,"projectType":f.config.project_type,
                           "projectPath":f.config.project_path}), encoding="utf-8")
        target = f.root / "new-binding.json"
        args = ["citavi-bridge-mcp", "bind", "--settings", str(settings), "--session", f.config.session,
                "--project-key", f.config.project_key, "--output-root", str(f.output),
                "--input-root", str(f.inputs), "--config", str(target), "--timeout", "1"]
        with patch.object(sys, "argv", args):
            self.assertEqual(main(), 0)
        self.assertEqual(Config.load(target), f.config)
        self.assertFalse(list(f.session.glob("*.request.xml")))
        original = target.read_bytes()
        with patch.object(sys, "argv", args):
            self.assertEqual(main(), 2)
        self.assertEqual(target.read_bytes(), original)

    def test_cli_wrong_binding_fails_without_request(self):
        path = self.fixture.save_config()
        self.fixture.manifest.set("state", "closed")
        self.fixture.write_manifest()
        command = [sys.executable, "-B", "-m", "citavi_bridge_mcp.cli", "serve", "--config", str(path)]
        result = subprocess.run(command, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"manifest-binding-mismatch", result.stderr)
        self.assertFalse(list(self.fixture.session.glob("*.request.xml")))
