"""Single deterministic build script for citavi-bridge-mcp (AP-11).

Regenerates manifest.json, provider-files.json and kit-files.json, verifies the
bridge macro template against the pinned bruecke-10.1 git tag / provenance file,
runs the privacy scanner and builds a reproducible .mcpb bundle.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from citavi_bridge_mcp.config import (
    BRIDGE_COMMIT,
    BRIDGE_IMPLEMENTATION_VERSION,
    BRIDGE_TAG,
)

BRIDGE_MODULES = (
    "src/CitaviBridge.cs.in",
    "src/CloudAttachmentUpload.cs",
    "src/PeopleEdits.cs",
    "src/RelationEdits.cs",
    "src/ReadAndInspect.cs",
    "src/KnowledgeAndPdfEdits.cs",
    "src/OrganizeAndStyleEdits.cs",
    "src/WritePlans.cs",
)

UPLOAD_TYPE_MAP = {
    "Task": "System.Threading.Tasks.Task",
    "CancellationToken": "System.Threading.CancellationToken",
    "Regex": "System.Text.RegularExpressions.Regex",
    "SHA256": "System.Security.Cryptography.SHA256",
}

PROVIDER_ROOT_NAMES = frozenset({
    ".gitattributes",
    ".gitignore",
    "LICENSE", "NOTICE.md",
    "pyproject.toml",
    "README.md",
    "uv.lock",
})

PORTABLE_ONLY_TESTS = frozenset({
    "tests/test_portable.py",
    "tests/test_portable_stdio.py",
    "tests/test_privacy_scan.py",
    "tests/test_build.py",
})


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module {name} from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git_bytes(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"git {' '.join(args)} failed: {err}")
    return proc.stdout


def assemble_bridge_template(
    bridge_repo: Path,
    tag: str = BRIDGE_TAG,
    expected_commit: str = BRIDGE_COMMIT,
    expected_version: str = BRIDGE_IMPLEMENTATION_VERSION,
) -> tuple[bytes, dict]:
    """Assemble bridge/CitaviBridge.cs.in deterministically from the pinned bridge git tag."""
    bridge_repo = bridge_repo.resolve(strict=True)
    commit = _git_bytes(bridge_repo, "rev-parse", f"{tag}^{{commit}}").decode("ascii").strip()
    if commit != expected_commit:
        raise ValueError(f"Bridge tag {tag} resolves to {commit}, expected {expected_commit}.")

    sources = []
    parts: list[str] = []
    for index, rel in enumerate(BRIDGE_MODULES):
        raw = _git_bytes(bridge_repo, "show", f"{tag}:{rel}")
        sources.append({"path": rel, "sha256": _sha256(raw)})
        text = raw.decode("utf-8-sig", errors="strict")
        if index == 0:
            parts.append(text)
        else:
            stripped = re.sub(r"(?m)^using [^;]+;\r?\n", "", text)
            if rel == "src/CloudAttachmentUpload.cs":
                stripped = re.sub(
                    r"\b(Task|CancellationToken|Regex|SHA256)\b",
                    lambda m: UPLOAD_TYPE_MAP[m.group(1)],
                    stripped,
                )
            parts.append(stripped)

    assembled = "\r\n".join(parts)
    needle = f'public const string ImplementationVersion = "{expected_version}";'
    if needle not in assembled:
        raise ValueError(f"Assembled bridge template missing {needle}")
    if assembled.count("form.Shown+=delegate {timer.Start();};") != 1:
        raise ValueError("Assembled bridge template macro hook is not unique.")
    data = assembled.encode("utf-8")
    provenance = {
        "schema": 1,
        "tag": tag,
        "commit": commit,
        "implementationVersion": expected_version,
        "assemblySha256": _sha256(data),
        "sources": sources,
    }
    return data, provenance


def verify_bridge_binding(repo_root: Path = REPO_ROOT, bridge_repo: Path | None = None) -> dict:
    """Verify bridge/CitaviBridge.cs.in against docs/BRIDGE-HERKUNFT.json and optionally git tag."""
    repo_root = repo_root.resolve(strict=True)
    prov_path = repo_root / "docs/BRIDGE-HERKUNFT.json"
    tpl_path = repo_root / "bridge/CitaviBridge.cs.in"
    if not prov_path.is_file() or not tpl_path.is_file():
        raise ValueError("Bridge template or docs/BRIDGE-HERKUNFT.json missing.")
    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    if (
        not isinstance(prov, dict)
        or prov.get("schema") != 1
        or prov.get("tag") != BRIDGE_TAG
        or prov.get("commit") != BRIDGE_COMMIT
        or prov.get("implementationVersion") != BRIDGE_IMPLEMENTATION_VERSION
    ):
        raise ValueError("docs/BRIDGE-HERKUNFT.json does not match pinned bridge tag/commit/version.")
    tpl_bytes = tpl_path.read_bytes()
    if _sha256(tpl_bytes) != prov.get("assemblySha256"):
        raise ValueError("bridge/CitaviBridge.cs.in SHA-256 differs from docs/BRIDGE-HERKUNFT.json.")
    tpl_text = tpl_bytes.decode("utf-8-sig", errors="strict")
    if f'public const string ImplementationVersion = "{BRIDGE_IMPLEMENTATION_VERSION}";' not in tpl_text:
        raise ValueError("bridge/CitaviBridge.cs.in ImplementationVersion mismatch.")
    if bridge_repo is not None:
        expected_bytes, expected_prov = assemble_bridge_template(bridge_repo)
        if tpl_bytes != expected_bytes or prov != expected_prov:
            raise ValueError("bridge/CitaviBridge.cs.in does not match git tag " + BRIDGE_TAG)
    return prov


def _collect_kit_candidates(repo_root: Path, desktop_builder) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(repo_root.rglob("*")):
        relative = path.relative_to(repo_root)
        if any(part.lower() in desktop_builder.PRIVATE_DIRS for part in relative.parts):
            continue
        selected = (
            (len(relative.parts) == 1 and path.name in desktop_builder.ROOT_NAMES)
            or (
                relative.parts[0] in {"src", "tests", "docs"}
                and path.suffix in {".py", ".md", ".json", ".ps1", ".cs"}
            )
            or relative.as_posix() == "bridge/CitaviBridge.cs.in"
        )
        if not selected or not path.is_file():
            continue
        member = relative.as_posix()
        if member == "kit-files.json":
            continue
        files[member] = path.read_bytes()
    manifest = json.loads((repo_root / "desktop/manifest.template.json").read_text(encoding="utf-8"))
    desktop_builder.validate_manifest(manifest)
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    files["desktop/launch.cjs"] = (repo_root / "desktop/launch.cjs").read_bytes()
    return files


def regenerate_manifests(repo_root: Path = REPO_ROOT) -> dict:
    """Deterministically regenerate manifest.json, provider-files.json, and kit-files.json."""
    repo_root = repo_root.resolve(strict=True)
    desktop_builder = _load_module("desktop_build_for_tools", repo_root / "desktop/build_desktop.py")

    manifest_obj = json.loads((repo_root / "desktop/manifest.template.json").read_text(encoding="utf-8"))
    desktop_builder.validate_manifest(manifest_obj)
    manifest_bytes = (json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (repo_root / "manifest.json").write_bytes(manifest_bytes)

    # 1. Regenerate provider-files.json (deterministic order)
    provider_rows = []
    for path in sorted(repo_root.rglob("*")):
        relative = path.relative_to(repo_root)
        if any(part.lower() in desktop_builder.PRIVATE_DIRS for part in relative.parts):
            continue
        if not path.is_file():
            continue
        member = relative.as_posix()
        include = (
            (len(relative.parts) == 1 and path.name in PROVIDER_ROOT_NAMES)
            or (
                relative.parts[0] in {"docs", "src", "tests"}
                and path.suffix in {".py", ".md", ".json", ".ps1", ".cs"}
                and member not in PORTABLE_ONLY_TESTS
            )
        )
        if include:
            data = path.read_bytes()
            provider_rows.append({"path": member, "sha256": _sha256(data), "bytes": len(data)})
    provider_rows.sort(key=lambda r: (0 if "/" not in r["path"] else 1, r["path"].lower(), r["path"]))
    provider_bytes = (json.dumps(provider_rows, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    (repo_root / "provider-files.json").write_bytes(provider_bytes)

    # 2. Regenerate kit-files.json (covers every bundled member except kit-files.json)
    files = _collect_kit_candidates(repo_root, desktop_builder)
    kit_rows = [{"path": name, "sha256": _sha256(data)} for name, data in sorted(files.items())]
    kit_id = _sha256(json.dumps(kit_rows, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    kit_manifest = {"schema": 1, "kit_id": kit_id, "files": kit_rows}
    (repo_root / "kit-files.json").write_bytes(
        (json.dumps(kit_manifest, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    )
    return {"kit_id": kit_id, "files_count": len(kit_rows), "provider_files_count": len(provider_rows)}


def build_kit(
    repo_root: Path = REPO_ROOT,
    output: Path | None = None,
    *,
    bridge_repo: Path | None = None,
    sync_bridge: bool = False,
    private_terms_file: Path | None = None,
) -> dict:
    """Sync (optional), verify bridge binding, refresh manifests, scan privacy, build .mcpb."""
    repo_root = repo_root.resolve(strict=True)
    if sync_bridge:
        if bridge_repo is None:
            raise ValueError("--sync-bridge requires --bridge-repo.")
        tpl_bytes, prov = assemble_bridge_template(bridge_repo)
        (repo_root / "bridge").mkdir(exist_ok=True)
        (repo_root / "bridge/CitaviBridge.cs.in").write_bytes(tpl_bytes)
        (repo_root / "docs/BRIDGE-HERKUNFT.json").write_bytes(
            (json.dumps(prov, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
        )

    prov = verify_bridge_binding(repo_root, bridge_repo=bridge_repo)
    meta = regenerate_manifests(repo_root)

    privacy = _load_module("privacy_for_tools", repo_root / "tools/pruefe_privatdaten.py")
    terms = privacy.load_terms(private_terms_file, repo_root)
    scan_result = privacy.scan(repo_root, terms)
    if scan_result["findings"]:
        raise ValueError(f"Privacy scan failed with {scan_result['findings']} finding(s): {scan_result['details'][:3]}")

    desktop_builder = _load_module("desktop_build_exec", repo_root / "desktop/build_desktop.py")
    if output is not None:
        bundle = desktop_builder.build(repo_root, output, private_terms_file)
        out_str = str(output.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="mcpb-check-") as tmp:
            temp_out = Path(tmp) / "verify.mcpb"
            bundle = desktop_builder.build(repo_root, temp_out, private_terms_file)
        out_str = None

    return {
        "kit_id": meta["kit_id"],
        "mcpb_sha256": bundle["sha256"],
        "output": out_str,
        "files_count": meta["files_count"],
        "provider_files_count": meta["provider_files_count"],
        "privacy_files_scanned": scan_result["files_scanned"],
        "privacy_findings": scan_result["findings"],
        "bridge_tag": prov["tag"],
        "bridge_commit": prov["commit"],
        "bridge_implementation_version": prov["implementationVersion"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output", type=Path, help="Output .mcpb path (must not already exist)")
    parser.add_argument("--bridge-repo", type=Path, help="Path to citavi-file-bridge repository for tag verification")
    parser.add_argument("--sync-bridge", action="store_true", help="Assemble bridge/CitaviBridge.cs.in from pinned git tag")
    parser.add_argument("--private-terms-file", type=Path, help="Optional external JSON list of private search terms")
    args = parser.parse_args(argv)
    try:
        result = build_kit(
            args.repo_root,
            args.output,
            bridge_repo=args.bridge_repo,
            sync_bridge=args.sync_bridge,
            private_terms_file=args.private_terms_file,
        )
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except Exception as exc:
        print("Build failed: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
