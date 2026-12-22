"""Code identity from imported modules, not from a caller-supplied source path."""
import hashlib
import importlib
from pathlib import Path
import sys
import json

from . import __version__


def loaded_code():
    root = Path(__file__).resolve().parent
    modules = {}
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        suffix = relative[:-3].replace("/", ".")
        if suffix == "__init__":
            suffix = ""
        elif suffix.endswith(".__init__"):
            suffix = suffix[:-9]
        name = "citavi_bridge_mcp" + ("." + suffix if suffix else "")
        module = importlib.import_module(name)
        actual = Path(module.__spec__.origin).resolve()
        if actual != path:
            raise RuntimeError("Package module origin mismatch")
        modules[relative] = hashlib.sha256(actual.read_bytes()).hexdigest()
    fingerprint = hashlib.sha256(json.dumps(modules, sort_keys=True).encode()).hexdigest()
    return {"version": __version__, "modules": modules, "sha256": fingerprint}


def compact_code(code: dict | None = None) -> dict:
    """Return compact provenance (version + aggregate sha256, omitting per-module hashes)."""
    full = loaded_code() if code is None else code
    return {"version": full["version"], "sha256": full["sha256"]}
