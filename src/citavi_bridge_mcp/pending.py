"""What must be finished before setup_update may run. Reads only: no bridge request, no change to any file."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from . import archive_wait
from .config import TOKEN
from .safety import BridgeError, ClientLock, exact_canonical_child, read_bytes, xml

RUNNING_REBASELINE = "ein Neuabgleich läuft noch"
RUNNING_BACKUP = "Citavi schreibt noch an einer Sicherung"
UNREADABLE = "sich der Ordner bridge-data nicht prüfen lässt"
UNCLEAR_ORDER = "ein Schreib- oder Speicherauftrag ist offen oder sein Ausgang ungeklärt"


def running(connection: Path) -> str | None:
    """Work that is under way right now, in this process or in another one. Unreadable counts as under way."""
    try:
        return _running(connection)
    except (OSError, BridgeError):
        return UNREADABLE


def _running(connection: Path) -> str | None:
    try:
        root = exact_canonical_child(connection, "bridge-data")
        sessions = [entry.name for entry in root.iterdir() if entry.is_dir() and TOKEN.fullmatch(entry.name)]
    except FileNotFoundError:
        return None
    for name in sessions:
        lease = exact_canonical_child(connection, "bridge-data", name, "rebaseline-job.lock")
        if lease.is_file():
            try:
                with ClientLock(lease, wait_seconds=0):
                    pass
            except BridgeError as exc:
                if exc.code != "client-lock-unavailable":
                    raise
                return RUNNING_REBASELINE
        config = SimpleNamespace(bridge_root=root, session=name, process_id=None, started_utc=None)
        record = archive_wait.pending(config)
        if record and record["state"] == "running":
            return RUNNING_BACKUP
    return None


def unclear(safety_id: str | None) -> str | None:
    """The bridge inside Citavi records every write. It keeps an unsaved or unclear one until it is settled."""
    local = os.environ.get("LOCALAPPDATA")
    if not local or not safety_id or not safety_id.removeprefix("local-").isalnum():
        return None
    path = Path(local) / "CitaviFileBridge" / "safety" / safety_id / "cloud-write-safety.xml"
    try:
        state = xml(read_bytes(path, 1024 * 1024))
    except FileNotFoundError:
        return None
    except (OSError, BridgeError):
        return UNCLEAR_ORDER
    if state.get("activeOutcome") in ("attempted", "completed-sdk", "failed-or-unknown") or state.get("permanentSaveBlocked") == "true":
        return UNCLEAR_ORDER
    return None
