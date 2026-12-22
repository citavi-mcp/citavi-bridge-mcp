"""Offline schema, portable packaging and launcher regressions."""
import copy
import hashlib
import json
import re
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
import zipfile

import build_desktop as builder


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="Citavi Brücke ")
        self.root = Path(self.temp.name) / "portable kit"
        self.root.mkdir()
        for name in builder.REQUIRED:
            if name == "kit-files.json":
                continue
            (self.root / name).write_text("# generic UTF-8 fixture\n", encoding="utf-8")
        source = self.root / "src/citavi_bridge_mcp"
        source.mkdir(parents=True)
        (source / "__init__.py").write_text("# frozen fixture\n", encoding="utf-8")
        self.write_manifest()

    def write_manifest(self):
        files = {path.relative_to(self.root).as_posix(): path.read_bytes() for path in self.root.rglob("*") if path.is_file() and path.name != "kit-files.json"}
        manifest = json.loads((builder.HERE / "manifest.template.json").read_text(encoding="utf-8"))
        files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
        files["desktop/launch.cjs"] = (builder.HERE / "launch.cjs").read_bytes()
        rows = [{"path": name, "sha256": hashlib.sha256(data).hexdigest()} for name, data in sorted(files.items())]
        identity = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        (self.root / "kit-files.json").write_text(json.dumps({"schema": 1, "kit_id": identity, "files": rows}), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_official_schema_accepts_manifest(self):
        builder.validate_manifest(json.loads((builder.HERE / "manifest.template.json").read_text(encoding="utf-8")))

    def test_rejects_experimental_and_extra_properties(self):
        original = json.loads((builder.HERE / "manifest.template.json").read_text(encoding="utf-8"))
        for field, value in [("manifest_version", "0.4"), ("unexpected", True)]:
            candidate = copy.deepcopy(original)
            candidate[field] = value
            with self.assertRaises(Exception):
                builder.validate_manifest(candidate)
        candidate = copy.deepcopy(original)
        candidate["server"]["type"] = "uv"
        with self.assertRaises(Exception):
            builder.validate_manifest(candidate)

    def test_deterministic_unicode_path_bundle(self):
        first = Path(self.temp.name) / "one.mcpb"
        second = Path(self.temp.name) / "two.mcpb"
        a = builder.build(self.root, first)
        b = builder.build(self.root, second)
        self.assertEqual(a, b)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("uv.lock"), (self.root / "uv.lock").read_bytes())
            self.assertEqual(archive.read("host_adapter.py"), (self.root / "host_adapter.py").read_bytes())
            self.assertIn("desktop/launch.cjs", archive.namelist())
            self.assertEqual(len(archive.namelist()), len(set(archive.namelist())))
            self.assertTrue(all(not name.startswith("/") and ".." not in Path(name).parts for name in archive.namelist()))
            self.assertNotIn(str(self.root).encode(), b"".join(archive.read(n) for n in archive.namelist()))

    def test_no_overwrite(self):
        output = Path(self.temp.name) / "existing.mcpb"
        output.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            builder.build(self.root, output)
        self.assertEqual(output.read_bytes(), b"preserve")

    def test_private_runtime_excluded(self):
        for directory in ("runtime", "sessions", ".venv", "profiles", "connections"):
            folder = self.root / directory
            folder.mkdir()
            (folder / "credentials.json").write_text("private", encoding="utf-8")
        (self.root / "activation.json").write_text("private", encoding="utf-8")
        (self.root / "secrets.env").write_text("private", encoding="utf-8")
        files = builder.collect(self.root)
        self.assertFalse(any("credentials" in key or "activation" in key or "secrets" in key for key in files))

    def test_private_data_and_bad_utf8_rejected(self):
        for data in (("C:" + "\\Users\\" + "synthetic-user\\Desktop").encode(),
                     ("C:" + "/Users/" + "synthetic-user/Desktop").encode(), b"invalid\xff"):
            (self.root / "host_adapter.py").write_bytes(data)
            with self.assertRaises((ValueError, UnicodeError)):
                builder.collect(self.root)

    def test_default_privacy_guard_has_no_embedded_identifier(self):
        # The default guard must cover arbitrary account names, without any
        # opaque machine/project identifier baked into its expression.
        self.assertIsNone(re.search(r"[a-zA-Z0-9]{24,}", builder.PRIVATE_TEXT.pattern))
        for account in ("synthetic-alpha", "synthetic-beta"):
            for prefix, separator in (("C:" + "\\Users\\", "\\"),
                                      ("D:" + "/Users/", "/"),
                                      ("/home/", "/")):
                with self.assertRaises(ValueError):
                    builder.checked_text((prefix + account + separator + "fixture").encode(), "fixture.py")
        builder.checked_text(b"synthetic-cloud-marker-123", "fixture.py")

    def test_private_terms_optional_and_external(self):
        terms = Path(self.temp.name) / "private-terms.json"
        terms.write_text(json.dumps(["SYNTHETIC-CLOUD-ID-123"]), encoding="utf-8")
        (self.root / "host_adapter.py").write_text("# synthetic-cloud-id-123", encoding="utf-8")
        self.write_manifest()
        self.assertIn("host_adapter.py", builder.collect(self.root))
        output = Path(self.temp.name) / "guarded.mcpb"
        with self.assertRaisesRegex(ValueError, "Private machine data"):
            builder.build(self.root, output, terms)
        self.assertFalse(output.exists())
        terms.write_text(json.dumps(["different synthetic identifier"]), encoding="utf-8")
        self.assertTrue(builder.build(self.root, output, terms)["sha256"])

    def test_private_terms_file_validation(self):
        terms = Path(self.temp.name) / "terms.json"
        for content in ('{}', '[123]', '[""]', '["  "]', 'invalid json'):
            terms.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                builder.load_private_terms(terms, self.root)
        terms.write_text('[]', encoding="utf-8")
        self.assertEqual(builder.load_private_terms(terms, self.root), ())
        self.assertEqual(builder.load_private_terms(None, self.root), ())
        with self.assertRaises(FileNotFoundError):
            builder.load_private_terms(terms.with_name("absent.json"), self.root)
        internal = self.root / "terms.json"
        internal.write_text('["synthetic"]', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside"):
            builder.load_private_terms(internal, self.root)

    def test_private_terms_are_literal_not_patterns(self):
        builder.checked_text(b"synthetic identifier", "fixture.py", (".*",))
        with self.assertRaises(ValueError):
            builder.checked_text(b"literal .* marker", "fixture.py", (".*",))

    def test_cli_external_private_terms(self):
        terms = Path(self.temp.name) / "terms.json"
        terms.write_text('["synthetic-secret-marker"]', encoding="utf-8")
        output = Path(self.temp.name) / "cli.mcpb"
        result = subprocess.run([sys.executable, "-B", str(builder.HERE / "build_desktop.py"),
                                 "--kit-root", str(self.root), "--output", str(output),
                                 "--private-terms-file", str(terms)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())

    def test_reviewed_literal_replacement_character_in_source_allowed(self):
        (self.root / "bootstrap.py").write_text("# regression guard for literal \ufffd\n", encoding="utf-8")
        self.write_manifest()
        self.assertIn("\ufffd".encode(), builder.collect(self.root)["bootstrap.py"])

    def test_missing_provider_or_adapter_rejected(self):
        (self.root / "host_adapter.py").unlink()
        with self.assertRaises(ValueError):
            builder.collect(self.root)

    def test_production_manifest_required(self):
        (self.root / "kit-files.json").unlink()
        with self.assertRaisesRegex(ValueError, "Missing portable kit file"):
            builder.collect(self.root)

    def test_stale_kit_source_rejected(self):
        (self.root / "bootstrap.py").write_text("# changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing or changed"):
            builder.collect(self.root)

    def test_injected_launcher_and_manifest_checked(self):
        manifest_path = self.root / "kit-files.json"
        original = json.loads(manifest_path.read_text(encoding="utf-8"))
        for member in ("manifest.json", "desktop/launch.cjs", "missing.py"):
            manifest = copy.deepcopy(original)
            if member == "missing.py":
                manifest["files"].append({"path": member, "sha256": "0" * 64})
            else:
                next(row for row in manifest["files"] if row["path"] == member)["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                builder.collect(self.root)

    def test_wrong_canonical_id_rejected(self):
        manifest_path = self.root / "kit-files.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["kit_id"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Canonical kit_id"):
            builder.collect(self.root)

    def test_duplicate_member_and_uncovered_source_rejected(self):
        manifest_path = self.root / "kit-files.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"].append(manifest["files"][0])
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            builder.collect(self.root)
        self.write_manifest()
        (self.root / "setup.py").write_text("# unlisted addition", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cover every"):
            builder.collect(self.root)

    def test_source_symlink_rejected(self):
        source = self.root / "host_adapter.py"
        source.unlink()
        target = Path(self.temp.name) / "outside.py"
        target.write_text("private", encoding="utf-8")
        try:
            source.symlink_to(target)
        except OSError:
            self.skipTest("Windows symbolic link creation unavailable")
        with self.assertRaises(ValueError):
            builder.collect(self.root)


if __name__ == "__main__":
    unittest.main()
