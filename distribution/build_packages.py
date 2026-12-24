"""Build two Citavi 7 distribution variants from a pinned, unmodified desktop kit."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
VERSION = "1.2.0"
KIT_VERSION = "1.2.0"
MODES = ("readonly", "CloudTestWrites", "CloudOriginalWrites", "LocalReadOnly", "LocalWrites")
BUNDLE = f"citavi-bridge-mcp-{KIT_VERSION}.mcpb"
PIN = "945090983031cd7217e39ecaf2002eb358ae75ac1f8bcf03e02216b1a0db1638"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_kit(data):
    if sha(data) != PIN:
        raise ValueError("Unexpected MCPB SHA-256")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = {name: z.read(name) for name in z.namelist()}
        if len(files) != len(z.namelist()):
            raise ValueError("Duplicate kit entry")
    meta = json.loads(files["kit-files.json"])
    hashes = {f["path"]: f["sha256"] for f in meta["files"]}
    hashes["kit-files.json"] = sha(files["kit-files.json"])
    if hashes != {n: sha(b) for n, b in files.items()}:
        raise ValueError("Kit manifest mismatch")
    return files, meta["kit_id"], hashes


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Expected exactly one {before}")
    return source.replace(before, after)


def macro(files, kit_id, hashes, mode):
    if mode not in MODES:
        raise ValueError("Unknown build mode")
    # Bind paths to the user's chosen setup instead of embedding private values.
    b = "CitaviMacro.Binding."
    local = mode in ("LocalReadOnly", "LocalWrites")
    values = {
        "BRIDGE_ROOT_LITERAL": 'Path.Combine(CitaviMacro.Binding.Connection, "bridge-data")',
        "PROJECT_PATH_LITERAL": b + "ProjectFile" if local else '"cloud:" + ' + b + "CloudId",
        "PROJECT_NAME_LITERAL": b + "Name",
        "IMPORT_SOURCE_LITERAL": 'Path.Combine(CitaviMacro.Binding.Connection, "imports")',
        "CATEGORY_ROOT_LITERAL": '@"Kapitel nach Zitierstellen"',
        "PROJECT_TYPE_LITERAL": '@"DesktopSQLite"' if local else '@"DesktopCloud"',
        "LOCAL_MODE_LITERAL": '@"' + (mode if local else "") + '"',
        "CLOUD_ID_LITERAL": b + "CloudId",
        "CLOUD_WRITES_LITERAL": str(mode == "CloudTestWrites").lower(),
        "CLOUD_ORIGINAL_WRITES_LITERAL": str(mode == "CloudOriginalWrites").lower(),
        "PLAN_MAX_FIELD_CHANGES": "50",
        "PLAN_MAX_CATEGORY_ACTIONS": "25",
        "PLAN_MAX_AFFECTED_REFERENCES": "100",
        "CONNECTION": b + "Connection",
        "PYTHON": b + "Python",
        "BOOTSTRAP": b + "Bootstrap",
        "BRIDGE_IMPL_VERSION": "BridgeSession.ImplementationVersion",
    }
    core = files["bridge/CitaviBridge.cs.in"].decode("utf-8-sig")
    core = re.sub(r"\bCitaviMacro\b", "BridgeSession", core)
    core = once(core, "public static void Main()", "internal static void Run()")
    for name in ("Root", "AllowedPath", "AllowedName", "AllowedCloudId", "ImportSourceRoot"):
        core = once(core, "public const string " + name + " =",
                    "public static readonly string " + name + " =")
    core = once(core, "form.Shown+=delegate {timer.Start();};",
                "form.Shown+=delegate {timer.Start();CitaviPortableConnection.Start(form,token,key,session);};")
    boot = files["macro_addon.cs.in"].decode("utf-8-sig")
    boot = once(boot, "public static class CitaviPortableConnection {",
                "public static class CitaviPortableConnection {\n    static CitaviPortableConnection() {}")
    boot = once(boot, "if(!child.Start())", "CitaviMacro.VerifyLaunch();if(!child.Start())")
    source = core + "\n" + boot
    pattern = r"\{\{([A-Z_]+)\}\}"
    if set(re.findall(pattern, source)) != set(values):
        raise ValueError("Unexpected bridge parameters")
    source = re.sub(pattern, lambda m: values[m[1]], source)
    entry = (HERE / "Entry.cs.in").read_text(encoding="utf-8")
    entry = once(entry, "@MODE@", mode)
    rows = "\n".join('        {"%s", "%s"},' % pair for pair in sorted(hashes.items()))
    entry = once(once(entry, "@KIT_ID@", kit_id), "@PINNED_FILES@", rows)
    choice = (HERE.parent / "tools/Projekt-waehlen.cs").read_text(encoding="utf-8-sig")
    choice = once(once(choice, "class CitaviMacro", "class ProjectChoice"), "void Main()", "void Choose()")
    return (source + entry + "\nnamespace CitaviBridgeSetup {\n" + choice + "\n}\n").encode("utf-8-sig")


def checksums(files):
    return "".join(f"{sha(data)}  {name}\n" for name, data in sorted(files.items())).encode()


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name, data in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return stream.getvalue()


def powershell(explicit=None):
    if explicit is not None:
        exe = Path(explicit)
    else:
        default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PowerShell/7/pwsh.exe"
        exe = Path(shutil.which("pwsh.exe") or default)
        if exe.parent.name == "WindowsApps":
            # The Store version is only an alias here. Windows starts it, but it cannot be opened as a file.
            exe = Path(subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", "(Get-Process -Id $PID).Path"],
                                      capture_output=True, text=True, check=True).stdout.strip())
    if not exe.is_file():
        raise FileNotFoundError("PowerShell 7.2+ with Roslyn required. Supply --pwsh <path to pwsh.exe>.")
    return str(exe.resolve(strict=True))


def compile_dll(source, citavi_bin=None, pwsh=None):
    with tempfile.TemporaryDirectory(prefix="citavi-build-") as folder:
        stage = Path(folder)
        (stage / "CitaviBridge-Makro.cs").write_bytes(source)
        args = [powershell(pwsh), "-NoProfile", "-NonInteractive", "-File", str(HERE / "Compile.ps1"), str(stage)]
        if citavi_bin:
            args += ["-CitaviBin", str(citavi_bin)]
        subprocess.run(args, check=True)
        return (stage / "CitaviBridge.dll").read_bytes()


def installer(dlls):
    template = (HERE / "Installieren.ps1.in").read_text(encoding="utf-8-sig")
    pins = "\n".join(f"    '{mode}' = '{sha(dlls[mode])}'" for mode in MODES)
    return once(template, "@PINS@", pins).replace("@VERSION@", VERSION).encode("utf-8-sig")


def build(bundle, out, citavi_bin=None, pwsh=None):
    data = bundle.read_bytes()
    files, identity, hashes = checked_kit(data)
    exe = powershell(pwsh)
    macros = {mode: macro(files, identity, hashes, mode) for mode in MODES}
    dlls = {mode: compile_dll(source, citavi_bin, exe) for mode, source in macros.items()}
    packages = {BUNDLE: data, "KI-EINRICHTUNG.md": files["docs/KI-EINRICHTUNG.md"]}
    for kind, name, variants in [("Makro", "CitaviBridge-Makro.cs", macros),
                                 ("AddOn", "CitaviBridge.dll", dlls)]:
        contents = {f"{mode}/{name}": variants[mode] for mode in MODES}
        contents["Projekt-waehlen.cs"] = (HERE.parent / "tools/Projekt-waehlen.cs").read_bytes()
        contents.update({BUNDLE: data, "KI-EINRICHTUNG.md": files["docs/KI-EINRICHTUNG.md"], "LICENSE": files["LICENSE"], "NOTICE.md": files["NOTICE.md"],
                         "START.md": (HERE / f"{kind}.md").read_bytes().replace(b"](../NOTICE.md)", b"](NOTICE.md)")})
        if kind == "AddOn":
            contents["Installieren.ps1"] = installer(variants)
        contents["SHA256SUMS.txt"] = checksums(contents)
        packages[f"CitaviBridge-{VERSION}-{kind}.zip"] = archive(contents)
    packages[f"SHA256SUMS-{VERSION}.txt"] = checksums(packages)
    out.mkdir(parents=True, exist_ok=True)
    if any((out / name).exists() for name in packages):
        raise FileExistsError("Use a new output directory")
    for name, content in packages.items():
        with (out / name).open("xb") as stream:
            stream.write(content)
        print(name, len(content), sha(content))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--citavi-bin", type=Path)
    parser.add_argument("--pwsh", type=Path)
    args = parser.parse_args()
    build(args.bundle, args.out, args.citavi_bin, args.pwsh)
