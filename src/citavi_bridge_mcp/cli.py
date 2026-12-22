"""Only stdio serving and explicit binding; no background service or discovery."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .client import FileClient
from .config import Config
from .safety import BridgeError, absolute, publish_new, read_bytes, strict_json, xml


def bind(args):
    settings = strict_json(read_bytes(args.settings, 64 * 1024))
    if not isinstance(settings, dict) or settings.get("protocolVersion") != 6:
        raise BridgeError("unsupported-settings")
    root = absolute(settings["bridgeRoot"])
    # An explicit session and project key are mandatory, never read the latest-session pointer.
    from .config import TOKEN
    if not TOKEN.fullmatch(args.session):
        raise BridgeError("invalid-session")
    manifest_path = root / args.session / "manifest.xml"
    from .safety import confined
    manifest = xml(read_bytes(confined(manifest_path, (root,)), 64 * 1024))
    config = Config(root, args.session, args.project_key, settings["projectName"], settings["projectType"],
                    settings["projectPath"], int(manifest.get("processId", "0")), manifest.get("startedUtc", ""),
                    absolute(args.output_root), tuple(absolute(p) for p in args.input_root), args.timeout,
                    manifest.get("implementationVersion", ""))
    FileClient(config).check_manifest()  # Read-only local validation; no bridge request is sent.
    payload = {"schema": 1, **asdict(config)}
    data = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    target = args.config
    if not target.is_absolute() or not target.parent.is_dir() or target.resolve().is_relative_to(root):
        raise BridgeError("invalid-config-output")
    publish_new(target, data)
    print("Read-only binding saved. No bridge request sent. Start with: citavi-bridge-mcp serve --config <absolute-config-path>")


def main():
    parser = argparse.ArgumentParser(description="Local Citavi MCP adapter (bruecke-10.1 / 10.1-rc15).")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run only the stdio MCP server")
    serve.add_argument("--config", required=True, type=Path)
    sub.add_parser("code-info", help="Print hashes of the actually imported package modules; no bridge access")
    setup = sub.add_parser("bind", help="Pin one explicitly supplied session; never select the latest session")
    setup.add_argument("--settings", required=True, type=Path)
    setup.add_argument("--session", required=True)
    setup.add_argument("--project-key", required=True)
    setup.add_argument("--output-root", required=True)
    setup.add_argument("--input-root", action="append", default=[])
    setup.add_argument("--timeout", default=20, type=int)
    setup.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "code-info":
            from .provenance import loaded_code
            print(json.dumps(loaded_code(), sort_keys=True))
        elif args.command == "bind":
            bind(args)
        else:
            from .server import create_server, run_stdio_handshake
            config = Config.load(args.config)
            FileClient(config).check_manifest()
            run_stdio_handshake(create_server(config))
    except (BridgeError, OSError, ValueError, KeyError, TypeError) as exc:
        # Stdio stdout must remain exclusively MCP protocol traffic.
        code = exc.code if isinstance(exc, BridgeError) else "configuration-error"
        print("Citavi MCP startup stopped: " + code, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
