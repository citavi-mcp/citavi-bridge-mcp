"""Update one Git installation from the original stable release, preserving its binding.

Started explicitly or by the opt-in start command. Never run by an MCP tool.
"""
import argparse
import hashlib
import shutil
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import uuid

REPO = "citavi-mcp/citavi-bridge-mcp"
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))
from citavi_bridge_mcp.safety import (ClientLock, exact_canonical_child, publish_new,
                                     read_bytes, strict_json, valid_project_binding)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args):
    return subprocess.run(list(map(str, args)), capture_output=True, check=True,
                          encoding="utf-8", errors="strict", timeout=240).stdout.strip()


def latest():
    # gh supplies credentials for private repositories. Never pass secrets on argv.
    def api(path):
        return json.loads(run("gh.exe", "api", "--hostname", "github.com", f"repos/{REPO}/{path}"))
    release = api("releases/latest")
    tag = release["tag_name"]
    require(release.get("draft") is False and release.get("prerelease") is False and
            re.fullmatch(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", tag), "No stable release")
    sha = api("commits/" + tag)["sha"]
    require(re.fullmatch("[a-f0-9]{40}", sha), "Invalid release commit")
    return tag, sha


def version(text):
    require(re.fullmatch(r"\d+\.\d+\.\d+", text), "Not a stable version")
    return tuple(map(int, text.split(".")))


def stage(root, tag, sha):
    target = exact_canonical_child(root, tag[1:] + "-" + uuid.uuid4().hex[:10])
    if not target.exists():
        run("git.exe", "clone", "--depth", "1", "--no-checkout", "--branch", tag,
            "https://github.com/" + REPO + ".git", target)
        require(run("git.exe", "-C", target, "rev-parse", "HEAD") == sha, "Release moved")
        run("git.exe", "-C", target, "checkout", "--detach", sha)
    require(target.is_dir() and run("git.exe", "-C", target, "rev-parse", "HEAD") == sha and
            run("git.exe", "-C", target, "rev-parse", "refs/tags/" + tag + "^{commit}") == sha and
            not run("git.exe", "-C", target, "status", "--porcelain", "--untracked-files=all"),
            "Unexpected destination or uncommitted files")
    # No ignored launch scripts, prebuilt environments or links in an existing directory.
    require(not run("git.exe", "-C", target, "ls-files", "--others", "--ignored", "--exclude-standard"),
            "Use a fresh version directory")
    require(tomllib.loads((target / "pyproject.toml").read_text("utf-8"))["project"]["version"] == tag[1:],
            "Release version mismatch")
    return target


def desktop_patch(path, connection, old, new):
    content = read_bytes(path, 2 * 1024 * 1024)
    cfg = strict_json(content)
    generated = strict_json(read_bytes(connection / "claude-desktop.fragment.json", 128 * 1024))
    key, = generated["mcpServers"]
    expected = generated["mcpServers"][key]
    current = cfg["mcpServers"][key]
    args = current["args"]
    require(args == expected["args"] and current["command"] == expected["command"] and
            args.count(str(old)) == 1 and args.count(str(old / "host_adapter.py")) == 1 and
            args[-2:] == ["--connection-dir", str(connection)], "Unrelated desktop server preserved")
    current["args"] = [str(new) if x == str(old) else
                       str(new / "host_adapter.py") if x == str(old / "host_adapter.py") else x for x in args]
    return content, json.dumps(cfg, indent=2, ensure_ascii=True).encode()


def start_verified(connection, kit, tag, sha):
    """Never run an executable or a setup script chosen by machine.json."""
    managed = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True) / "CitaviBridge/Kits"
    require(kit == HERE or (kit.parent == managed and
            re.fullmatch(re.escape(tag[1:]) + r"-[a-f0-9]{10}", kit.name)), "Unexpected installation folder")
    require(kit.resolve(strict=True) == kit, "Redirected installation")
    git = ("git.exe", "--no-replace-objects", "-C", kit)
    require(run(*git, "rev-parse", "HEAD") == sha and
            run(*git, "rev-parse", "refs/tags/" + tag + "^{commit}") == sha,
            "Start only from the current stable release")
    raw = read_bytes(exact_canonical_child(kit, "kit-files.json", must_exist=True), 512 * 1024)
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    require(run(*git, "rev-parse", sha + ":kit-files.json") == blob, "Release manifest changed")
    manifest = strict_json(raw)
    for row in manifest["files"]:
        path = exact_canonical_child(kit, *row["path"].split("/"), must_exist=True)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"], "Kit changed")
    machine = strict_json(read_bytes(exact_canonical_child(connection, "machine.json", must_exist=True), 65536))
    require(machine["kit_root"] == str(kit) and machine["kit_id"] == manifest["kit_id"] and
            valid_project_binding(machine, connection), "Connection no longer matches the release")
    native = Path.home() / ".local/bin/claude.exe"
    claude = str(native) if native.is_file() else shutil.which("claude.exe")
    uv = shutil.which("uv.exe")
    require(claude and uv and Path(machine.get("claude_executable") or claude) == Path(claude) and
            Path(machine["uv_executable"]) == Path(uv).resolve(strict=True), "Check installed Claude Code and uv paths")
    name = "citavi-readonly" if machine["read_only"] else "citavi-bridge"
    cfg = exact_canonical_child(connection, "claude-code.mcp.json", must_exist=True)
    entry = strict_json(read_bytes(cfg, 128 * 1024))
    expected = {"type": "stdio", "command": machine["uv_executable"],
                "args": ["run", "--offline", "--locked", "--python", "3.12", "--python-preference",
                         "only-managed", "--project", str(kit), "python", "-B", str(kit / "host_adapter.py"),
                         "--connection-dir", str(connection)],
                "env": {"UV_PROJECT_ENVIRONMENT": str(connection / "Python-Umgebung"),
                        "UV_CACHE_DIR": str(connection / "Cache/uv"), "PYTHONDONTWRITEBYTECODE": "1",
                        "PYTHONPATH": ""}}
    env = entry["mcpServers"][name]["env"]
    if "CITAVI_MCP_TOOLSETS" in env:
        from citavi_bridge_mcp.toolsets import parse_toolsets
        parse_toolsets(env.pop("CITAVI_MCP_TOOLSETS"))
    require(entry == {"mcpServers": {name: expected}}, "Unexpected Claude Code configuration")
    subprocess.run([uv, *expected["args"][:-3], str(kit / "setup.py"), "start-code",
                    "--connection-dir", str(connection)], check=True,
                   env={**os.environ, "PYTHONPATH": "", "UV_PROJECT_ENVIRONMENT": str(kit / ".venv")})


def update(connection, desktop=None, check=False, start=False):
    require(connection.is_absolute() and connection.resolve(strict=True) == connection, "Select a local connection")
    machine = exact_canonical_child(connection, "machine.json", must_exist=True)
    before = read_bytes(machine, 65536)
    data = strict_json(before)
    old = Path(data["kit_root"])
    require(old.is_absolute() and old.resolve(strict=True) == old and valid_project_binding(data, connection),
            "Invalid project binding")
    require((old / "tools/Install-CitaviBridge.ps1").is_file(), "Use Desktop update for extension installations")
    current = tomllib.loads((old / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    tag, sha = latest()
    if version(tag[1:]) <= version(current):
        if start:
            require(tag[1:] == current, "Installed version is newer than the latest stable release")
            start_verified(connection, old, tag, sha)
        return "No newer stable release"
    if check:
        return f"New stable release {tag}"
    # A fixed user-local root avoids installing into an arbitrary machine.json directory.
    local = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
    root = exact_canonical_child(local, "CitaviBridge", "Kits")
    root.mkdir(parents=True, exist_ok=True)
    root = exact_canonical_child(local, "CitaviBridge", "Kits", must_exist=True)
    with ClientLock(root / "update.lock"):
        new = stage(root, tag, sha)
        if desktop:
            require(desktop.is_absolute() and desktop.resolve(strict=True) == desktop, "Invalid desktop path")
            previous, patched = desktop_patch(desktop, connection, old, new)
            logs = exact_canonical_child(connection, "Logs")
            logs.mkdir(exist_ok=True)
            publish_new(logs / ("desktop-before-" + uuid.uuid4().hex + ".json"), previous)
        require(read_bytes(machine, 65536) == before, "Binding changed during check")
        exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-File",
                        str(new / "tools/Install-CitaviBridge.ps1"), "-Action", "Update",
                        "-ConnectionDir", str(connection)], check=True)
        after = strict_json(read_bytes(machine, 65536))
        require(after["kit_root"] == str(new) and all(data.get(k) == after.get(k) for k in
                ("project_type", "project_path", "project_name", "cloud_id", "write_mode",
                 "read_only", "bridge_root", "input_roots")), "Check the saved connection before starting")
        if desktop:
            require(read_bytes(desktop, 2 * 1024 * 1024) == previous,
                    "Desktop changed. Merge the new fragment manually before starting.")
            with tempfile.NamedTemporaryFile(dir=desktop.parent, delete=False) as f:
                f.write(patched)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, desktop)
        if start:
            start_verified(connection, new, tag, sha)
        return f"Installed {tag}. Restart the client and load {connection / 'Citavi-Verbinden.cs'}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--connection-dir", type=Path, required=True)
    parser.add_argument("--desktop-config", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--start", action="store_true")
    opt = parser.parse_args()
    print(update(opt.connection_dir, opt.desktop_config, opt.check, opt.start))
