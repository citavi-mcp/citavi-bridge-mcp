"""A backup Citavi may still be writing. The record only says which reply to look for, it never grants anything."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET

from .process_check import session_state
from .safety import BridgeError, exact_canonical_child, read_bytes, strict_json

ARCHIVE_WAIT_SECONDS = 1200.0
_NAME = "archive-pending.json"
_ID = re.compile(r"[a-f0-9]{32}\Z")


def _file(config, name):
    return exact_canonical_child(config.bridge_root, config.session, name)


def process_alive(config) -> bool:
    """False once Citavi ended or the bridge window closed. Unknown counts as alive: it must not end the wait."""
    try:
        manifest = ET.fromstring(read_bytes(_file(config, "manifest.xml"), 64 * 1024))
    except (OSError, BridgeError, ET.ParseError):
        manifest = {"state": "open", "processId": config.process_id, "startedUtc": config.started_utc}
    return session_state(manifest) not in ("dead", "closed")


def remember(config, request_id: str, attempt_id: str) -> None:
    record = {"session": config.session, "request_id": request_id, "attempt_id": attempt_id, "started": time.time()}
    tmp = _file(config, f".archive-{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(json.dumps(record).encode())
    try:
        os.replace(tmp, _file(config, _NAME))
    finally:
        tmp.unlink(missing_ok=True)


def forget(config) -> None:
    try:
        _file(config, _NAME).unlink(missing_ok=True)
    except (OSError, BridgeError):
        pass  # A leftover record is judged again by pending().


def read(config) -> dict | None:
    try:
        record = strict_json(read_bytes(_file(config, _NAME), 4096))
        if (record["session"] == config.session and _ID.fullmatch(record["request_id"])
                and _ID.fullmatch(record["attempt_id"]) and type(record["started"]) in (int, float)):
            return record
    except (OSError, BridgeError, ValueError, KeyError, TypeError):
        pass
    return None


def pending(config) -> dict | None:
    """state is running (Citavi still works), ready (a reply is there) or lost (no reply will be used).

    Time alone never ends "running": whatever is sent behind a backup that is still written only does harm.
    """
    record = read(config)
    if record is None:
        return None
    request = record["request_id"]
    elapsed = max(0.0, time.time() - record["started"])
    if _file(config, request + ".response.xml").is_file():
        state = "ready"
    elif (not any(_file(config, request + suffix).is_file() for suffix in (".claimed.xml", ".request.xml"))
          or not process_alive(config)):
        state = "lost"
    else:
        state = "running"
    return dict(record, state=state, elapsed_seconds=round(elapsed, 2))


def require_idle(config) -> None:
    """A request behind a running backup only times out, and its advice to reconnect would end the backup."""
    record = pending(config)
    if record and record["state"] == "running":
        raise BridgeError("archive-still-running", "rejected-before-publication",
                          elapsed_seconds=record["elapsed_seconds"])
