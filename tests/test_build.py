"""Tests for tools/build.py reproducibility and bruecke-10.1 tag binding (AP-11)."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from citavi_bridge_mcp.config import (
    BRIDGE_COMMIT,
    BRIDGE_IMPLEMENTATION_VERSION,
    BRIDGE_TAG,
)
import setup as portable_setup


def _load_build():
    spec = importlib.util.spec_from_file_location("mcp_tools_build", REPO / "tools/build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build_mod = _load_build()


class BuildScriptTests(unittest.TestCase):
    def test_bridge_provenance_and_optional_git_tag_binding(self):
        sibling_bridge = REPO.parent / "citavi-file-bridge"
        bridge_repo = sibling_bridge if (sibling_bridge / ".git").exists() else None
        prov = build_mod.verify_bridge_binding(REPO, bridge_repo=bridge_repo)
        self.assertEqual(prov["tag"], BRIDGE_TAG)
        self.assertEqual(prov["commit"], BRIDGE_COMMIT)
        self.assertEqual(prov["implementationVersion"], BRIDGE_IMPLEMENTATION_VERSION)
        self.assertEqual(len(prov["sources"]), 8)

    def test_two_builds_are_bit_identical(self):
        with tempfile.TemporaryDirectory(prefix="ap11-build-") as tmp:
            base = Path(tmp).resolve()
            out1 = base / "first.mcpb"
            out2 = base / "second.mcpb"
            r1 = build_mod.build_kit(REPO, out1)
            r2 = build_mod.build_kit(REPO, out2)
            self.assertEqual(r1["kit_id"], r2["kit_id"])
            self.assertEqual(r1["mcpb_sha256"], r2["mcpb_sha256"])
            self.assertEqual(out1.read_bytes(), out2.read_bytes())
            self.assertEqual(r1["privacy_findings"], 0)
            self.assertEqual(r1["bridge_tag"], BRIDGE_TAG)
            self.assertEqual(r1["bridge_implementation_version"], BRIDGE_IMPLEMENTATION_VERSION)

    def test_tampered_bridge_template_rejected(self):
        with tempfile.TemporaryDirectory(prefix="ap11-tamper-") as tmp:
            copy_root = Path(tmp).resolve() / "repo"
            shutil.copytree(
                REPO,
                copy_root,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"),
            )
            tpl = copy_root / "bridge/CitaviBridge.cs.in"
            tpl.write_bytes(tpl.read_bytes() + b"\n// tampered\n")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build_mod.verify_bridge_binding(copy_root)

    def test_generated_macro_is_cloud_readonly_and_bound_to_101(self):
        with tempfile.TemporaryDirectory(prefix="ap11-macro-") as tmp:
            conn = Path(tmp).resolve() / "conn"
            conn.mkdir()
            macro = portable_setup.macro_source(conn, REPO, "h" + "2" * 30, "Synthetic Cloud")
            self.assertIsNone(re.search(r"\{\{[A-Z_]+\}\}", macro))
            self.assertIn(f'ImplementationVersion = "{BRIDGE_IMPLEMENTATION_VERSION}"', macro)
            self.assertIn("CloudWritesEnabled = false;", macro)
            self.assertIn("CloudOriginalWritesEnabled = false;", macro)
            self.assertIn(f'"{BRIDGE_IMPLEMENTATION_VERSION}"', macro)
            self.assertIn("CitaviPortableConnection.Start(form,token,key,session);", macro)

    def test_ap12_version_040_and_python_312_pin(self):
        from citavi_bridge_mcp import __version__
        self.assertRegex(__version__, r"^[0-9]+\.[0-9]+\.[0-9]+(?:-rc[1-9][0-9]*)?$")
        self.assertEqual(BRIDGE_TAG, f"bruecke-10.1-v{__version__}")
        pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{__version__.replace("-rc", "rc")}"', pyproject)
        self.assertIn('requires-python = "==3.12.*"', pyproject)
        self.assertNotIn("v9.2", pyproject)
        manifest = json.loads((REPO / "desktop/manifest.template.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], __version__)

    def test_ap12_check_pyvenv_cfg_rejects_codex_runtimes_and_non_312(self):
        with tempfile.TemporaryDirectory(prefix="ap12-cfg-") as tmp:
            d = Path(tmp)
            (d / "pyvenv.cfg").write_text("home = C:\\Users\\example\\codex-runtimes\\py312\nversion_info = 3.12.10\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "codex-runtimes"):
                portable_setup.check_pyvenv_cfg(d)
            (d / "pyvenv.cfg").write_text("home = C:\\Python315\nversion_info = 3.15.0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "3.12"):
                portable_setup.check_pyvenv_cfg(d)
            (d / "pyvenv.cfg").write_text("home = C:\\Python312\nversion_info = 3.12.10\n", encoding="utf-8")
            portable_setup.check_pyvenv_cfg(d)

    @unittest.skipUnless(os.environ.get("CITAVI_TEST_UV"), "Set CITAVI_TEST_UV for uv 3.12 launcher check")
    def test_ap12_uv_launcher_picks_python_312_and_avoids_codex_runtimes(self):
        uv = os.environ["CITAVI_TEST_UV"]
        with tempfile.TemporaryDirectory(prefix="ap12-uv-") as tmp:
            venv = Path(tmp).resolve() / "venv312"
            env = {k: v for k, v in os.environ.items() if k.startswith("UV_") or k in ("TEMP", "TMP", "SYSTEMROOT", "PATH", "Path", "LOCALAPPDATA", "APPDATA", "USERPROFILE")}
            env["UV_PROJECT_ENVIRONMENT"] = str(venv)
            env.pop("UV_PYTHON", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONPATH"] = ""
            # Matches desktop/launch.cjs invocation: uv-managed Python 3.12 strictly enforced
            proc = subprocess.run(
                [uv, "run", "--offline", "--locked", "--python", "3.12", "--python-preference", "only-managed",
                 "--project", str(REPO), "python", "-B", "-c",
                 "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "3.12")
            cfg = portable_setup.check_pyvenv_cfg(venv)
            self.assertNotIn("codex-runtimes", cfg.casefold())
            self.assertIn("cpython-3.12", cfg.casefold())
            entry = portable_setup.client_entry(Path(tmp).resolve(), REPO, Path(uv))
            self.assertIn("--python-preference", entry["args"])
            self.assertIn("only-managed", entry["args"])


if __name__ == "__main__":
    unittest.main()
