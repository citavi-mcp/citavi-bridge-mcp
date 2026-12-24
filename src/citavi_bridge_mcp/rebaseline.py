"""Per-session auto-rebaseline jobs. Disk records report progress, never confer permission."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid

from .safety import BridgeError, ClientLock, exact_canonical_child, read_bytes, strict_json
from .write_transport import invoke_write

_NAME = "rebaseline-job.json"


def _file(config, name):
    return exact_canonical_child(config.bridge_root, config.session, name)


def session_lease(config):
    return ClientLock(_file(config, "rebaseline-job.lock"), wait_seconds=0)


def _read(config):
    # Windows can briefly deny a concurrent open during os.replace. Resolve
    # the path afresh each time. Never substitute a cached status on failure.
    for attempt in range(5):
        try:
            raw = read_bytes(_file(config, _NAME), 1024 * 1024)
            break
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.02)
    record = strict_json(raw)
    if (not isinstance(record, dict) or record.get("session") != config.session
            or not isinstance(record.get("job_id"), str)
            or not re.fullmatch("[a-f0-9]{32}", record["job_id"])
            or record.get("state") not in ("running", "completed", "failed", "interrupted")
            or not isinstance(record.get("phase_seconds", {}), dict)
            or type(record.get("started")) not in (float, int)
            or not 0 < record["started"] < 1e11):
        raise BridgeError("invalid-rebaseline-job")
    return record


def _write(config, record):
    tmp = _file(config, f".rebaseline-{uuid.uuid4().hex}.tmp")
    with tmp.open("xb") as stream:
        stream.write(json.dumps(record, ensure_ascii=True, allow_nan=False).encode())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        for attempt in range(5):
            try:
                os.replace(tmp, _file(config, _NAME))
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.02)
    finally:
        tmp.unlink(missing_ok=True)


def _public(record):
    data = {k: record[k] for k in (
        "job_id", "state", "phase", "result", "elapsed_seconds", "phase_seconds",
        "keep_previous_archives", "archives_to_prune_on_success",
    ) if k in record}
    if record["state"] == "running":
        data["elapsed_seconds"] = round(max(0, time.time() - record["started"]), 2)
    return dict(data, phase_seconds=dict(data.get("phase_seconds", {})))


def _interrupt(config, record, audit):
    record.update(state="interrupted", phase="interrupted", elapsed_seconds=round(max(0, time.time() - record["started"]), 2))
    if audit is not None:
        audit("rebaseline-interrupted", tool="rebaseline_write_state", session=config.session,
              job_id=record["job_id"], outcome="failed-or-unknown")
    _write(config, record)


def status(config, audit=None):
    record = _read(config)
    if record is None:
        return None
    if record["state"] == "running":
        try:
            with session_lease(config):
                record = _read(config)
                if record["state"] == "running":
                    _interrupt(config, record, audit)
        except BridgeError as exc:
            if exc.code != "client-lock-unavailable":
                raise
    return _public(record)


def _response(transport, record):
    return {"control": transport._control(session=transport.config.session, write_ready=False,
                                          next_step="Mit bridge_status den Neuabgleich prüfen. Fragt das Brückenfenster nach, antwortet die Person dort."),
            "data": _public(record)}


def start(transport, clear_block, audit=None, keep_previous_archives=1):
    """Hand the OS lease to the worker before replying. A second process joins it."""
    transport._require_write_authorized()
    transport.check_manifest()
    if type(keep_previous_archives) is not int or not (0 <= keep_previous_archives <= 10):
        raise BridgeError("invalid-keep-previous-archives")
    config = transport.config
    lease = session_lease(config)
    try:
        lease.__enter__()
    except BridgeError as exc:
        if exc.code != "client-lock-unavailable":
            raise
        # A peer may still be publishing its initial record. Never start a second job.
        for _ in range(10):
            existing = _read(config)
            if existing and existing["state"] == "running":
                if (existing.get("clear_block") != clear_block
                        or existing.get("keep_previous_archives", 1) != keep_previous_archives):
                    raise BridgeError("rebaseline-options-conflict")
                return _response(transport, existing)
            time.sleep(.025)
        raise BridgeError("rebaseline-busy")
    try:
        last = _read(config)
        to_prune = transport.preview_archives_to_prune(keep_previous=keep_previous_archives)
        record = dict(
            job_id=uuid.uuid4().hex,
            state="running",
            phase="starting",
            started=time.time(),
            session=config.session,
            clear_block=clear_block,
            keep_previous_archives=keep_previous_archives,
            archives_to_prune_on_success=to_prune,
            phase_seconds={},
        )
        # Only an interrupted verification is eligible. The transport rechecks
        # authorization, file hashes, time, project and a *fresh* live snapshot.
        if last and last["state"] == "running":
            _interrupt(config, last, audit)
        if last and last["state"] == "interrupted" and last.get("clear_block") == clear_block:
            record["candidate"] = last.get("candidate")
        _write(config, record)
        response = _response(transport, record)
        threading.Thread(target=_run, name="citavi-rebaseline", daemon=True,
                         args=(transport, record, lease, audit)).start()
        return response
    except BaseException:
        lease.__exit__(None, None, None)
        raise


def _run(transport, record, lease, audit):
    config = transport.config
    start = tick = time.monotonic()

    def progress(phase, candidate=None):
        nonlocal tick
        now = time.monotonic()
        record["phase_seconds"][record["phase"]] = round(now - tick, 3)
        tick = now
        record["phase"] = phase
        if candidate is not None:
            record["candidate"] = candidate
        _write(config, record)

    try:
        try:
            reply = invoke_write(
                transport,
                "rebaseline_write_state",
                clear_permanent_save_block=record["clear_block"],
                keep_previous_archives=record.get("keep_previous_archives", 1),
                _progress=progress,
                _candidate=record.get("candidate"),
            )
        except Exception:
            reply = {"control": {"outcome": "failed-or-unknown", "code": "rebaseline-worker-error"}, "data": {}}
        ctrl = reply["control"]
        data = reply.get("data") or {}
        state = "completed" if ctrl["outcome"] == "success" and ctrl.get("rebaselined") is True else "failed"
        record["phase_seconds"][record["phase"]] = round(time.monotonic() - tick, 3)
        record.update(result=reply, state=state, phase=state, elapsed_seconds=round(time.monotonic() - start, 3))
        record.pop("candidate", None)
        try:
            if audit is not None:
                audit(
                    "rebaseline-result",
                    tool="rebaseline_write_state",
                    session=config.session,
                    job_id=record["job_id"],
                    outcome=ctrl["outcome"],
                    code=ctrl.get("code"),
                    request_id=ctrl.get("request_id"),
                    elapsed_seconds=record["elapsed_seconds"],
                    pruned_old_archives=list(data.get("pruned_old_archives", [])),
                    pruned_old_archives_count=int(data.get("pruned_old_archives_count", 0)),
                )
        except Exception:
            record["result"]["control"]["audit_warning"] = "audit-log-unavailable"
        _write(config, record)
    finally:
        lease.__exit__(None, None, None)
