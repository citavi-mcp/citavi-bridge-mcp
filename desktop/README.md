# Optional Claude Desktop extension builder

This folder builds a generic `.mcpb` installer. It does not edit a Claude configuration, start Citavi, initialize a connection, or publish anything. The project is available under the [MIT license](../LICENSE).

## Contract

Run with Python 3.11+ and `jsonschema` available:

```powershell
python -B desktop/build_desktop.py --kit-root kit --output Citavi-ReadOnly.mcpb
```

The exact relative paths depend on the working directory. `--kit-root` is the assembled portable kit, containing the unchanged provider `pyproject.toml`, `uv.lock`, `src/`, `host_adapter.py`, and `bootstrap.py`. The builder includes explicitly allowed generic sources and injects `manifest.json` plus `desktop/launch.cjs`. It excludes connection/runtime directories, environments, sessions, binaries, project files and unrecognized root files. It rejects selected symbolic links/reparse points, damaged UTF-8 and generic user-home paths. This targeted privacy check complements the allowlist; it is not a general secret scanner. Review the printed member list before distributing.

Private identifiers are never embedded in the builder. Optionally add `--private-terms-file <external-file.json>` to load a UTF-8 JSON list of nonempty strings, for example `["synthetic-private-marker"]`. Keep this file outside both the source repository and the assembled kit. Matching is literal and case-insensitive; a supplied missing or invalid file aborts the build. Without the option, the generic path and encoding checks still run.

The output must not exist. A successful build prints JSON containing the SHA-256 of the deterministic archive and every member. Inputs are not modified. No `.venv` or dependencies are bundled.

## Desktop setup and lifecycle

Install the generated `.mcpb` through Claude Desktop's local extension installation. Select the private **connection folder** created by the separate machine setup, and the installed **uv executable** when prompted. These two machine-specific choices stay outside the archive. Desktop supplies the Node runtime. This integration is declared for Windows only.

The Node launcher passes argument arrays directly to the selected executable without a shell:

```text
uv run --locked --project <extension root> python -B <extension root>/host_adapter.py --connection-dir <selected connection folder>
```

It sets the environment directory to `<connection folder>/Desktop-Python` and the cache to `<connection folder>/Cache/uv`, keeping the Desktop environment separate from Claude Code. The locked Python dependencies may need downloading on first preparation/start. The frozen provider and its dependency lock remain unchanged.

After the Citavi macro explicitly activates a new session, reconnect the MCP extension or fully quit/reopen Claude Desktop. An already running MCP process remains pinned to its original session and never silently follows another session. The folder chooser is not a Citavi project chooser; the machine setup performs that binding separately.

Actual `.mcpb` installation, Desktop permission prompts, Node provisioning and a Desktop-to-Citavi call have **not** been exercised by these offline packaging tests. Schema-valid packaging is preparation for that client check, not proof of Desktop compatibility with an unverified installed version.

## Why stable manifest 0.3 + Node

The published MCPB 2.1.2 package contains official schemas for 0.3 and 0.4. Version 0.4 adds the `uv` server type but its implementation marks 0.4 experimental. This delivery uses the stable 0.3 Node launcher, not an experimental manifest. A future direct-uv bundle can remove the Node wrapper after the target Desktop's 0.4 support has been verified. Claude Code uses the direct-uv JSON supplied by the portable setup.

Primary references (checked 7 November 2026):

- [Official manifest reference](https://github.com/anthropics/mcpb/blob/main/MANIFEST.md)
- [Published 2.1.2 package metadata](https://registry.npmjs.org/@anthropic-ai%2Fmcpb/2.1.2)
- [Official source schema](https://github.com/anthropics/mcpb/blob/main/schemas/mcpb-manifest-latest.schema.json)
- [Official direct-uv example](https://github.com/anthropics/mcpb/tree/main/examples/hello-world-uv)

The actual validation uses `package/schemas/mcpb-manifest-v0.3.schema.json`, extracted unchanged from the exact official npm tarball, not a moving `latest` URL. Schema SHA-256: `3a0ac9d845711a1b9b17dfa5a52f8b60628239d6a86a9db417206a9efc78592d`. Tarball SHA-256: `81174993380eb930bcacecc890b1acfdb06cf336366e445404aea36467417cc1`.

## Tests

```powershell
python -B -m unittest discover -s desktop -p test_desktop.py -v
node --test desktop/test_launch.cjs
```

Use a writable temporary directory when the host sandbox's default temp location is restricted. Tests cover stable-schema acceptance and invalid manifests, deterministic relocation with Unicode/spaces, preserved source bytes, exclusive output creation, runtime exclusions, private path/encoding rejection, missing sources, and symbolic links where the operating system permits their creation. Launcher tests cover strict arguments, direct execution, environment isolation and distinct Desktop dependency location. They do not send anything to a real bridge.
