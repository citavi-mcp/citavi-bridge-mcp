"""Exercise the documented agent path on Windows with an isolated offline cache and a fake project."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import patch
import tomllib
import sys
import shutil
import subprocess
import tempfile

from mcp import Client
from mcp.client.stdio import StdioServerParameters

ROOT = Path(__file__).resolve().parents[1]


async def check_client(config: Path):
    servers = json.loads(config.read_bytes())["mcpServers"]
    assert len(servers) == 1
    entry = next(iter(servers.values()))
    env = {**entry["env"], "UV_OFFLINE": "1"}
    for key in ("UV_PYTHON_INSTALL_DIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "PATH"):
        if key in os.environ:
            env[key] = os.environ[key]
    params = StdioServerParameters(command=entry["command"], args=entry["args"], env=env)
    async with asyncio.timeout(60), Client(params) as client:
        listing = await client.list_tools()
        assert len(listing.tools) == 7
        setup = await client.call_tool("setup_status", {})
        assert not setup.is_error and setup.structured_content["control"]["adapter_read_only"]
        assert setup.structured_content["data"]["write_mode"] == "readonly"
        probe = await client.call_tool("bridge_status", {})
        assert probe.is_error and probe.structured_content["control"]["code"] == "no-active-bridge-session"


def stable_smoke(base, kit, connection, config, env):
    """Test the installer in a separate Git kit. Mock GitHub and the application launch only."""
    sys.path.insert(0, str(ROOT / "tools"))
    import update_stable as stable
    release = tomllib.loads((kit / "pyproject.toml").read_text("utf8"))["project"]["version"]
    tag = "v" + release
    local = base / "local"
    new = local / "CitaviBridge/Kits" / (release + "-0123456789")
    shutil.copytree(kit, new, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    def git(*args):
        return stable.run("git.exe", "-C", new, *args)
    git("init", "-q")
    git("-c", "core.autocrlf=false", "add", "-f", "kit-files.json")
    git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
        "commit", "-qm", "Synthetic release manifest")
    git("tag", "--no-sign", tag)
    sha = git("rev-parse", "HEAD")
    # Simulate an older source version only in the scratch copy. No code is run from this copy.
    project = kit / "pyproject.toml"
    initial = project.read_bytes()
    project.write_bytes(initial.replace(release.encode(), b"0.0.1", 1))
    original = json.loads((connection / "machine.json").read_bytes())
    backup = config.read_bytes()
    # On Windows reassigning an empty Git config environment variable removes it.
    env = {k: v for k, v in env.items() if k in {"UV_CACHE_DIR", "UV_OFFLINE", "UV_LINK_MODE", "PSModulePath"}}
    env.update(LOCALAPPDATA=str(local), UV_PYTHON_INSTALL_DIR=stable.run("uv.exe", "python", "dir"))
    with patch.dict(os.environ, env), patch.object(stable, "latest", return_value=(tag, sha)), \
            patch.object(stable, "stage", return_value=new) as stage:
        assert stable.update(connection, check=True) == "New stable release " + tag
        assert not stage.called and config.read_bytes() == backup
        assert stable.update(connection, config).startswith("Installed " + tag)
        stage.assert_called_once_with(new.parent, tag, sha)
        project.write_bytes(initial)
        machine_path = connection / "machine.json"
        current = json.loads(machine_path.read_bytes())
        assert current["kit_root"] == str(new)
        assert all(original.get(k) == current.get(k) for k in
                   ("project_name", "project_type", "cloud_id", "read_only", "write_mode", "bridge_root"))
        assert json.loads(config.read_bytes())["mcpServers"]["existing"] == {"command": "keep"}
        assert [p.read_bytes() for p in (connection / "Logs").glob("desktop-before-*.json")] == [backup]
        args = json.loads(config.read_bytes())["mcpServers"]["citavi-readonly"]["args"]
        assert str(new / "host_adapter.py") in args
        launch = []
        real_run = subprocess.run
        def intercept(cmd, **options):
            if Path(cmd[0]).name.lower() == "uv.exe":
                launch.append(cmd)
                return subprocess.CompletedProcess(cmd, 0)
            assert Path(cmd[0]).name.lower() == "git.exe"
            return real_run(cmd, **options)
        claude = base / "home/.local/bin/claude.exe"
        claude.parent.mkdir(parents=True)
        claude.touch()
        before = machine_path.read_bytes()
        with patch.object(Path, "home", return_value=base / "home"), patch.object(subprocess, "run", intercept):
            machine_path.write_bytes(json.dumps(dict(current, claude_executable=str(claude))).encode())
            assert stable.update(connection, start=True) == "No newer stable release"
            assert launch[0][-6:] == ["python", "-B", str(new / "setup.py"), "start-code", "--connection-dir", str(connection)]
            for change in [dict(kit_root=str(kit)), dict(claude_executable=str(base / "untrusted.exe")),
                           dict(uv_executable=str(base / "untrusted.exe"))]:
                machine_path.write_bytes(json.dumps({**current, "claude_executable": str(claude), **change}).encode())
                try:
                    stable.update(connection, start=True)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Untrusted launch accepted")
            assert len(launch) == 1
        machine_path.write_bytes(before)
    print("PASS stable: check, offline upgrade, preserved binding, desktop patch and backup, verified start, redirect rejection")


def smoke(base: Path, seed: Path):
    kit, connection = base / "kit", base / "connection"
    manifest = json.loads((ROOT / "kit-files.json").read_bytes())
    for name in [r["path"] for r in manifest["files"]] + ["kit-files.json", "tools/Install-CitaviBridge.ps1"]:
        if Path(name).drive or Path(name).root or ".." in Path(name).parts:
            raise ValueError("Unsafe kit path")
        source = (ROOT / name).resolve(strict=True)
        if not source.is_relative_to(ROOT):
            raise ValueError("Source outside kit")
        (kit / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, kit / name)
    cache = base / "cache"
    shutil.copytree(seed, cache)
    env = dict(os.environ, UV_CACHE_DIR=str(cache), UV_OFFLINE="1", UV_LINK_MODE="copy",
               PSModulePath=str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/Modules"))

    def run(action: str, *args, expect_error=""):
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
               str(kit / "tools/Install-CitaviBridge.ps1"), "-Offline", "-Action", action,
               "-ConnectionDir", str(connection), *map(str, args)]
        result = subprocess.run(cmd, env=env, cwd=kit, capture_output=True, timeout=240)
        log = (result.stdout + result.stderr).decode(errors="replace")
        if expect_error:
            assert result.returncode and expect_error in log, log[-1500:]
        elif result.returncode:
            raise RuntimeError(log[-1500:])

    run("Check")
    assert not connection.exists()
    shutil.copytree(seed, connection / "Cache/uv")
    identity = ["-ProjectName", "Synthetic Demo", "-CloudId", "c" + "9" * 32]
    run("Initialize", *identity)
    original = json.loads((connection / "machine.json").read_bytes())
    assert original["read_only"] and original.get("write_mode", "readonly") == "readonly"
    assert (connection / "Citavi-Verbinden.cs").is_file()
    run("Initialize", *identity, expect_error="Already configured")
    config = base / "client.json"
    prior = b'{"mcpServers":{"existing":{"command":"keep"}},"preferences":{"theme":"test"}}'
    config.write_bytes(prior)
    run("InstallDesktop", "-DesktopConfig", config)
    data = json.loads(config.read_bytes())
    assert data["mcpServers"]["existing"] == {"command": "keep"} and len(data["mcpServers"]) == 2
    assert data["preferences"] == {"theme": "test"}
    assert [p.read_bytes() for p in (connection / "Logs").glob("claude-desktop-before-*.json")] == [prior]
    run("Update")
    current = json.loads((connection / "machine.json").read_bytes())
    assert all(original.get(k) == current.get(k) for k in ("project_name", "cloud_id", "read_only", "write_mode"))
    asyncio.run(check_client(connection / "claude-code.mcp.json"))
    stable_smoke(base, kit, connection, config, env)
    asyncio.run(check_client(connection / "claude-code.mcp.json"))
    (kit / "NOTICE.md").write_text("tamper", encoding="utf8")
    run("Check", expect_error="Kit mismatch")
    print("PASS agent: offline check, readonly setup, duplicate rejection, desktop merge, backup, update, stdio, tamper")


if __name__ == "__main__":
    if not __debug__ or os.name != "nt" or not os.environ.get("CITAVI_TEST_UV_CACHE"):
        raise SystemExit("Use Python without -O on Windows with CITAVI_TEST_UV_CACHE set to a trusted offline seed.")
    with tempfile.TemporaryDirectory(prefix="agent-") as directory:
        smoke(Path(directory).resolve(), Path(os.environ["CITAVI_TEST_UV_CACHE"]).resolve(strict=True))
