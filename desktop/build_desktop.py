"""Build the optional, generic Claude Desktop extension (no machine configuration)."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "package/schemas/mcpb-manifest-v0.3.schema.json"
ROOT_NAMES = {"pyproject.toml", "uv.lock", "host_adapter.py", "bootstrap.py", "setup.py", "macro_addon.cs.in", "kit-files.json", "provider-files.json", "README.md", "LICENSE", "NOTICE.md", "PORTABLE.md", ".gitattributes", ".gitignore"}
REQUIRED = {"pyproject.toml", "uv.lock", "host_adapter.py", "bootstrap.py", "kit-files.json"}
PRIVATE_DIRS = {"runtime", "connection", "connections", "sessions", "profiles", ".venv", "__pycache__", ".git", "node_modules", "private", "dist", "build"}
PRIVATE_TEXT = re.compile(r"(?i)(?:[a-z]:[\\/]users[\\/][^\\/\s\"'<>]+(?:[\\/]|$)|/(?:home|users)/[^/\s\"'<>]+(?:/|$))")


def validate_manifest(manifest: dict) -> None:
    # jsonschema is a build-time dependency only, already present with the MCP SDK.
    import jsonschema
    jsonschema.Draft7Validator(json.loads(SCHEMA.read_text(encoding="utf-8"))).validate(manifest)
    if manifest["manifest_version"] != "0.3" or manifest["server"]["type"] != "node":
        raise ValueError("Only the stable 0.3 Node launcher is supported.")


def load_private_terms(path: Path | None, kit_root: Path) -> tuple[str, ...]:
    if path is None:
        return ()
    resolved = path.resolve(strict=True)
    if any(resolved.is_relative_to(root.resolve()) for root in (kit_root, HERE.parent)):
        raise ValueError("Private terms file must be outside the source repositories.")
    terms = json.loads(resolved.read_text(encoding="utf-8-sig"))
    if not isinstance(terms, list) or any(not isinstance(term, str) or not term.strip() for term in terms):
        raise ValueError("Private terms file must contain a JSON list of nonempty strings.")
    return tuple(term.casefold() for term in terms)


def checked_text(data: bytes, member: str, private_terms: tuple[str, ...] = ()) -> None:
    text = data.decode("utf-8-sig", errors="strict")
    # Source may deliberately contain U+FFFD in a regression guard. Strict UTF-8
    # and the reviewed kit hashes distinguish source literals from decoding loss.
    if PRIVATE_TEXT.search(text) or any(term in text.casefold() for term in private_terms):
        raise ValueError(f"Private machine data or damaged encoding in {member}.")


def verify_kit(files: dict[str, bytes]) -> None:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate key in kit manifest.")
            result[key] = value
        return result
    manifest = json.loads(files["kit-files.json"].decode("utf-8"), object_pairs_hook=unique_pairs)
    if (not isinstance(manifest, dict) or set(manifest) != {"schema", "kit_id", "files"}
            or type(manifest["schema"]) is not int or manifest["schema"] != 1
            or not isinstance(manifest["files"], list) or not manifest["files"]):
        raise ValueError("Invalid kit manifest.")
    seen = set()
    for row in manifest["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "sha256"}:
            raise ValueError("Invalid kit manifest member.")
        member, expected = row["path"], row["sha256"]
        if (not isinstance(member, str) or not member or member.startswith("/") or "\\" in member
                or ":" in member or any(part in {"", ".", ".."} for part in member.split("/"))
                or member in seen or member == "kit-files.json"
                or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise ValueError("Invalid or duplicate kit manifest path/hash.")
        seen.add(member)
        if member not in files or hashlib.sha256(files[member]).hexdigest() != expected:
            raise ValueError(f"Kit member missing or changed after bundle injection: {member}")
    if seen != set(files) - {"kit-files.json"}:
        raise ValueError("Kit manifest must cover every bundled source.")
    calculated = hashlib.sha256(json.dumps(manifest["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if calculated != manifest["kit_id"]:
        raise ValueError("Canonical kit_id does not match the kit manifest.")


def collect(kit_root: Path, private_terms: tuple[str, ...] = ()) -> dict[str, bytes]:
    root = kit_root.resolve(strict=True)
    if not root.is_dir() or kit_root.is_symlink():
        raise ValueError("Kit root must be a real directory.")
    files: dict[str, bytes] = {}
    for required in REQUIRED:
        if not (root / required).is_file():
            raise ValueError(f"Missing portable kit file: {required}")
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        # Runtime artifacts are deliberately not inspected or included.
        if any(part.lower() in PRIVATE_DIRS for part in relative.parts):
            continue
        selected = (len(relative.parts) == 1 and path.name in ROOT_NAMES) or (
            relative.parts[0] in {"src", "tests", "docs"} and path.suffix in {".py", ".md", ".json", ".ps1", ".cs"}
        ) or relative.as_posix() == "bridge/CitaviBridge.cs.in"
        if not selected:
            continue
        for part in (path, *path.parents):
            if part == root:
                break
            attributes = getattr(part.lstat(), "st_file_attributes", 0)
            if part.is_symlink() or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise ValueError("Symbolic links and reparse points are not package sources.")
        if not path.is_file():
            continue
        if not path.resolve(strict=True).is_relative_to(root):
            raise ValueError("Source escapes kit root.")
        member = relative.as_posix()
        data = path.read_bytes()
        checked_text(data, member, private_terms)
        files[member] = data
    if not any(name.startswith("src/citavi_bridge_mcp/") for name in files):
        raise ValueError("Frozen MCP provider source is missing.")
    manifest = json.loads((HERE / "manifest.template.json").read_text(encoding="utf-8"))
    validate_manifest(manifest)
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    files["desktop/launch.cjs"] = (HERE / "launch.cjs").read_bytes()
    for member, data in files.items():
        checked_text(data, member, private_terms)
    verify_kit(files)
    return files


def build(kit_root: Path, output: Path, private_terms_file: Path | None = None) -> dict:
    files = collect(kit_root, load_private_terms(private_terms_file, kit_root))
    if output.suffix.lower() != ".mcpb":
        raise ValueError("Output must have the .mcpb suffix.")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output exists; refusing to overwrite.")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents races from overwriting another build.
    with output.open("xb") as target:
        try:
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for member, data in sorted(files.items()):
                    info = zipfile.ZipInfo(member, (2026, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    archive.writestr(info, data)
        except BaseException:
            target.close()
            output.unlink()  # This invocation exclusively created this exact file.
            raise
    return {"sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private-terms-file", type=Path, help="Optional external JSON list of private search terms")
    args = parser.parse_args()
    result = build(args.kit_root, args.output, args.private_terms_file)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
