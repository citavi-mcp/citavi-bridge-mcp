"""Offline distribution tests. Use synthetic settings and never start a Citavi project."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import build_packages as b


def check_parity(portable, payload, connection, root, setup):
    """Fold runtime settings into literals and compare with the kit's official generator."""
    machine = payload["machine"]
    text = portable.decode("utf-8-sig").split("// Shared UI for the portable macro")[0]
    expected = payload["macro_bytes"].decode("utf-8")
    replacements = {
        'Path.Combine(CitaviMacro.Binding.Connection, "bridge-data")': setup.cs(connection / "bridge-data"),
        'Path.Combine(CitaviMacro.Binding.Connection, "imports")': setup.cs(connection / "imports"),
        '"cloud:" + CitaviMacro.Binding.CloudId': setup.cs("cloud:" + machine.get("cloud_id", "")),
        'CitaviMacro.Binding.CloudId': setup.cs(machine.get("cloud_id", "")),
        'CitaviMacro.Binding.ProjectFile': setup.cs(machine.get("project_path", "")),
        'CitaviMacro.Binding.Name': setup.cs(machine["project_name"]),
        'CitaviMacro.Binding.Connection': setup.cs(connection),
        'CitaviMacro.Binding.Python': setup.cs(connection / "Python-Umgebung/Scripts/python.exe"),
        'CitaviMacro.Binding.Bootstrap': setup.cs(root / "bootstrap.py"),
        'CitaviMacro.VerifyLaunch();if(!child.Start())': 'if(!child.Start())',
        'BridgeSession.ImplementationVersion': setup.cs(setup.BRIDGE_IMPLEMENTATION_VERSION),
        '    static CitaviPortableConnection() {}\n': '',
        'internal static void Run()': 'public static void Main()',
        'BridgeSession': 'CitaviMacro',
    }
    for name in ("Root", "AllowedPath", "AllowedName", "AllowedCloudId", "ImportSourceRoot"):
        replacements[f"public static readonly string {name} ="] = f"public const string {name} ="
    for before, after in replacements.items():
        text = text.replace(before, after)
    if text.strip().splitlines() != expected.strip().splitlines():
        import difflib
        diff = difflib.unified_diff(expected.strip().splitlines(), text.strip().splitlines(), n=0)
        raise AssertionError("Bridge differs from setup: " + "\n".join(list(diff)[:10]))


def fixtures(stage, files, kit_id, portable):
    connection = stage / "connection"
    (connection / "bridge-data").mkdir(parents=True)
    python = connection / "Python-Umgebung/Scripts/python.exe"
    python.parent.mkdir(parents=True)
    # Synthetic PE-shaped bytes only. No executable from a fixture is ever launched.
    image = b"MZ" + bytes(2048)
    python.write_bytes(image)
    home = stage / "base"
    home.mkdir()
    for name in ("python.exe", "python312.dll"):
        (home / name).write_bytes(image)
    (connection / "Python-Umgebung/pyvenv.cfg").write_text(
        f"home = {home}\nimplementation = CPython\nversion_info = 3.12\n"
        "uv = 0.99.1\ninclude-system-site-packages = false\n", encoding="utf-8")
    root = stage / "kit"
    for member, data in files.items():
        path = root / member
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # Only import from the SHA-256-pinned bundle extracted above.
    sys.path[:0] = [str(root), str(root / "src")]
    import setup
    assert Path(setup.__file__) == root / "setup.py"
    project = stage / "local" / "Bücher.ctv6"
    project.parent.mkdir()
    project.write_bytes(b"synthetic file identity")
    for mode in b.MODES:
        payload = setup._build_connection_payloads(
            connection, root, str(project) if mode.startswith("Local") else "a" * 32, "CitaviBridgeTest-Bücher & Bücher",
            stage / "uv.exe", kit_id, [str(connection / "Inputs")], stage / "claude.exe",
            write_mode=mode)
        check_parity(portable[mode], payload, connection, root, setup)
        (stage / f"{mode}.json").write_bytes(payload["machine_bytes"])
    # The version shown in the dialog comes from the real library. It is only read, never loaded.
    library = Path(sys.base_prefix) / "python312.dll"
    (stage / "python-library.txt").write_text(f"{library}\n{'.'.join(map(str, sys.version_info[:3]))}", encoding="utf-8")
    (stage / "runtime-trust.txt").write_text("\n".join(setup.runtime_trust(connection)), encoding="ascii")
    print("Source parity with setup.py and real setup payloads PASS (5/5)", flush=True)
    valid = (stage / "readonly.json").read_text()
    good = json.loads(valid)
    bad = [dict(schema=2), dict(kit_id="b" * 64), dict(project_type="DesktopSQLite"),
           dict(cloud_id="invalid"), dict(read_only=False), dict(read_only="true"),
           dict(write_mode="CloudOriginalWrites"), dict(kit_root="relative"),
           dict(read_only=False, write_mode="CloudTestWrites", project_name="Wrong"),
           dict(read_only=False, write_mode="unknown"), dict(bridge_root=str(root))]
    for i, overrides in enumerate(bad):
        (stage / f"bad{i}.json").write_text(json.dumps(dict(good, **overrides)))
    (stage / "bad-duplicate.json").write_text('{"read_only": true,' + valid[1:])
    (stage / "bad-size.json").write_text(valid + " " * 65537)


def test(bundle, output, citavi_bin=None, pwsh=None, modes=b.MODES):
    data = bundle.read_bytes()
    files, identity, hashes = b.checked_kit(data)
    try:
        b.checked_kit(data + b"tampered")
    except ValueError:
        pass
    else:
        raise AssertionError("Modified bundle accepted")
    try:
        b.macro(files, identity, hashes, "unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid mode accepted")
    with tempfile.TemporaryDirectory(prefix="citavi-test-") as temp:
        stage = Path(temp)
        portable = {mode: b.macro(files, identity, hashes, mode) for mode in b.MODES}
        fixtures(stage, files, identity, portable)
        variants = {"AddOn": "CitaviBridge.dll", "Makro": "CitaviBridge-Makro.cs"}
        packages = {b.BUNDLE: data, "KI-EINRICHTUNG.md": files["docs/KI-EINRICHTUNG.md"]}
        for name, content in packages.items():
            assert (output / name).read_bytes() == content
        for mode in b.MODES:
            (stage / mode).mkdir()
        for kind, name in variants.items():
            path = output / f"CitaviBridge-{b.VERSION}-{kind}.zip"
            packages[path.name] = path.read_bytes()
            with zipfile.ZipFile(path) as z:
                expected = {f"{mode}/{name}" for mode in b.MODES}
                expected.update({"KI-EINRICHTUNG.md", "Projekt-waehlen.cs", b.BUNDLE, "START.md", "LICENSE", "NOTICE.md", "SHA256SUMS.txt"})
                if kind == "AddOn":
                    expected.add("Installieren.ps1")
                    assert z.read("Installieren.ps1") == b.installer({mode: z.read(f"{mode}/{name}") for mode in b.MODES})
                assert len(z.infolist()) == len(expected) and set(z.namelist()) == expected
                assert z.read("KI-EINRICHTUNG.md") == files["docs/KI-EINRICHTUNG.md"]
                assert z.testzip() is None and z.read(b.BUNDLE) == data
                assert z.read("Projekt-waehlen.cs") == (b.HERE.parent / "tools/Projekt-waehlen.cs").read_bytes()
                (stage / "Projekt-waehlen.cs").write_bytes(z.read("Projekt-waehlen.cs"))
                members = {n: z.read(n) for n in expected if n != "SHA256SUMS.txt"}
                assert z.read("SHA256SUMS.txt") == b.checksums(members)
                assert b"](NOTICE.md)" in members["START.md"]
                assert members["START.md"].replace(b"](NOTICE.md)", b"](../NOTICE.md)") == (b.HERE / f"{kind}.md").read_bytes()
                assert members["LICENSE"] == files["LICENSE"]
                assert members["NOTICE.md"] == files["NOTICE.md"]
                for filename in ("LICENSE", "NOTICE.md"):
                    assert b"Permission is hereby granted" in members[filename]
                assert b"Copyright (c) 2026 Dennis Hertell" in members["NOTICE.md"]
                assert b"Copyright (c) 2026 citavi-file-bridge contributors" in members["NOTICE.md"]
                for mode in b.MODES:
                    (stage / mode / name).write_bytes(members[f"{mode}/{name}"])
        assert (output / f"SHA256SUMS-{b.VERSION}.txt").read_bytes() == b.checksums(packages)
        print("ZIP contents, CRC, bundle pin and all four download hashes PASS", flush=True)
        for mode in modes:
            assert (stage / mode / variants["Makro"]).read_bytes() == portable[mode]
            # Both distributions must show the same version as the pinned bridge.
            assert b'"Citavi Bridge " + BridgeSession.BridgeVersion,' in portable[mode]
            assert b'"Verbindung starten"' in portable[mode]
            assert '"Neue Umgebung bestätigen"'.encode() in portable[mode]
            assert f'const string BridgeVersion = "{b.VERSION}";'.encode() in portable[mode]
            dll = (stage / mode / variants["AddOn"]).read_bytes()
            assert dll == b.compile_dll(portable[mode], citavi_bin, pwsh)
            assert ("Citavi Bridge " + b.VERSION).encode("utf-16-le") in dll, mode
            print(f"Confirmation title PASS {mode} / {b.VERSION}", flush=True)
            cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                   "Bypass", "-File", str(b.HERE / "Test-Packages.ps1"), str(stage), mode]
            if citavi_bin:
                cmd += ["-CitaviBin", str(citavi_bin)]
            subprocess.run(cmd, check=True)


def run_mode(mode):
    """One process and one temporary folder per mode, so the modes can be tested at the same time."""
    done = subprocess.run([sys.executable, "-B", __file__, "--mode", mode, *sys.argv[1:]],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return mode, done.returncode, done.stdout


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not disable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--citavi-bin", type=Path)
    parser.add_argument("--pwsh", type=Path)
    parser.add_argument("--mode", choices=tuple(b.MODES), help="test only this mode")
    args = parser.parse_args()
    if args.mode:
        test(args.bundle, args.output, args.citavi_bin, args.pwsh, (args.mode,))
        sys.exit(0)
    with ThreadPoolExecutor(len(b.MODES)) as pool:
        results = list(pool.map(run_mode, b.MODES))
    for mode, _, text in results:
        print(f"== {mode}", flush=True)
        sys.stdout.buffer.write(text)
        sys.stdout.buffer.flush()
    failed = [mode for mode, code, _ in results if code]
    print("FAILED: " + ", ".join(failed) if failed else f"PASS all {len(results)} modes")
    sys.exit(bool(failed))
