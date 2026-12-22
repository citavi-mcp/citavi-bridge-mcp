"""Check a tagged two-repository build and all five release files without loading Citavi."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
from zipfile import ZipFile

from build_packages import BUNDLE, PIN, VERSION

ROOT = Path(__file__).resolve().parents[1]


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()


def digest(data):
    return sha256(data).hexdigest()


def inspect(z):
    names = z.namelist()
    check(len(names) == len(set(map(str.casefold, names))), "duplicate ZIP member")
    for row in z.infolist():
        name = row.filename
        check(not PurePosixPath(name).is_absolute() and not set(name.split("/")) & {".", "..", ""}
              and ":" not in name and "\\" not in name and not stat.S_ISLNK(row.external_attr >> 16), name)
    check(z.testzip() is None, "CRC")
    for filename in ("LICENSE", "NOTICE.md"):
        check(z.read(filename) == (ROOT / filename).read_bytes(), filename)
    return set(names)


def verify(cs: Path, out: Path):
    provenance = json.loads((ROOT / "docs/BRIDGE-HERKUNFT.json").read_bytes())
    check(provenance["tag"] == "bruecke-10.1-v" + VERSION, "bridge tag")
    for repo, tag in ((cs, provenance["tag"]), (ROOT, "v" + VERSION)):
        head = git(repo, "rev-parse", "HEAD")
        check(head == git(repo, "rev-parse", "refs/tags/" + tag + "^{commit}"), tag)
        check(not git(repo, "status", "--porcelain"), f"dirty checkout: {tag}")
        print(tag, head)
    check(git(cs, "rev-parse", "HEAD") == provenance["commit"], "bridge commit")
    check(digest((ROOT / "bridge/CitaviBridge.cs.in").read_bytes()) == provenance["assemblySha256"], "assembly")
    core = json.loads((cs / "src/core-version.json").read_bytes())
    sources = {r["path"]: r["sha256"] for r in provenance["sources"]}
    modules = {
        "core": "CitaviBridge.cs.in", "upload": "CloudAttachmentUpload.cs", "people": "PeopleEdits.cs",
        "relation": "RelationEdits.cs", "readInspect": "ReadAndInspect.cs",
        "knowledgePdf": "KnowledgeAndPdfEdits.cs", "organizeStyle": "OrganizeAndStyleEdits.cs",
        "plans": "WritePlans.cs",
    }
    for key, filename in modules.items():
        path = "src/" + filename
        check(core[key + "Sha256"] == sources[path] == digest((cs / path).read_bytes()), path)
    downloads = {BUNDLE, "KI-EINRICHTUNG.md", *(f"CitaviBridge-{VERSION}-{kind}.zip" for kind in ("AddOn", "Makro"))}
    sums = f"SHA256SUMS-{VERSION}.txt"
    check({p.name for p in out.iterdir()} == downloads | {sums}, "release file set")
    lines = (out / sums).read_text(encoding="utf8").splitlines()
    check(len(lines) == len(downloads), sums)
    for line in lines:
        expected, name = line.split(maxsplit=1)
        check(name in downloads and re.fullmatch("[a-f0-9]{64}", expected), sums)
        downloads.remove(name)
        check(digest((out / name).read_bytes()) == expected, name)
    bundle = (out / BUNDLE).read_bytes()
    check(digest(bundle) == PIN, BUNDLE)
    with ZipFile(out / BUNDLE) as z:
        names = inspect(z)
        kit = json.loads(z.read("kit-files.json"))
        provider = json.loads(z.read("provider-files.json"))
        check(kit["kit_id"] == digest(json.dumps(kit["files"], sort_keys=True, separators=(",", ":")).encode()), "kit_id")
        check(names == {r["path"] for r in kit["files"]} | {"kit-files.json"}, "kit members")
        for n in names:
            check(z.read(n) == (ROOT / n).read_bytes(), n)
        for rows in (kit["files"], provider):
            check(len(rows) == len({r["path"] for r in rows}), "duplicate manifest entry")
            for r in rows:
                check(digest(z.read(r["path"])) == r["sha256"], r["path"])
        check(z.read("docs/KI-EINRICHTUNG.md") == (out / "KI-EINRICHTUNG.md").read_bytes(), "guide")
    for path in out.glob("*.zip"):
        with ZipFile(path) as z:
            inspect(z)
            check(z.read(BUNDLE) == bundle, path.name)
    print(f"PASS: {len(modules)} modules, {len(kit['files'])} kit files, {len(provider)} provider files, licenses, 5 downloads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bridge_repo", type=Path)
    parser.add_argument("release", type=Path)
    args = parser.parse_args()
    verify(args.bridge_repo.resolve(strict=True), args.release.resolve(strict=True))
