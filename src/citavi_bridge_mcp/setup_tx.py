"""Shared durable WAL transaction & recovery helpers for setup.py and host_adapter.py.

Eliminates TOCTOU races between setup/update and host startup by serializing transaction
inspection and machine.json reads under setup.lock, persists a durable 'rolled_back' state
before deleting any backup during rollback (idempotent crash-safe recovery), and preserves
terminal journal state when a Windows file lock defers backup cleanup.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import uuid

from .hints import hint_for_code
from .safety import BridgeError, ClientLock, exact_canonical_child, read_bytes, strict_json

TX_FILE = "setup-transaction.json"
TX_LOCK = "setup.lock"
ENV_NAMES = ("Python-Umgebung", "Desktop-Python")
TRACKED_REL_PATHS = frozenset({
    "Workspace/CLAUDE.md",
    "KURZANLEITUNG.md",
    "Citavi-Verbinden.cs",
    "claude-code.mcp.json",
    "claude-desktop.fragment.json",
    "Start-Claude-Code.ps1",
    "Start-Claude-Code.py",
    "Start-Claude-Code.cmd",
    "machine.json",
    "activation.json",
    "Index/citavi-index.sqlite3",
})
TERMINAL_STATES = frozenset({"committed", "rolled_back"})
VALID_STATES = frozenset({"in_progress", "committed", "rolled_back"})
_TX_ID_RE = re.compile(r"^[a-f0-9]{32}\Z")
_BAK_NAME_RE = re.compile(r"^[0-9]{2,4}\.bak\Z")


def _validated_tx_id(tx: dict) -> str:
    tx_id = tx.get("tx_id")
    if not isinstance(tx_id, str) or not _TX_ID_RE.fullmatch(tx_id):
        raise ValueError("Invalid tx_id in setup transaction")
    return tx_id


def _validated_backup_dir(connection: Path, tx: dict) -> Path | None:
    backup_dir = tx.get("backup_dir")
    if backup_dir is None:
        return None
    tx_id = _validated_tx_id(tx)
    if backup_dir != f".setup-tx-{tx_id}":
        raise ValueError("Invalid backup_dir in setup transaction")
    return exact_canonical_child(connection, backup_dir)


def _validated_env_paths(connection: Path, tx: dict, env_row: dict) -> tuple[Path, Path | None]:
    tx_id = _validated_tx_id(tx)
    env_name = env_row.get("name")
    if env_name not in ENV_NAMES:
        raise ValueError(f"Invalid environment name in setup transaction: {env_name!r}")
    target = exact_canonical_child(connection, env_name)
    bname = env_row.get("backup")
    if bname is None:
        return target, None
    if bname != f"{env_name}.rollback-{tx_id}":
        raise ValueError(f"Invalid environment backup name in setup transaction: {bname!r}")
    return target, exact_canonical_child(connection, bname)


def atomic_replace(path: Path, data: bytes) -> None:
    """Write + fsync owned temp file and atomically replace target."""
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    owned = False
    try:
        with temp.open("xb") as stream:
            owned = True
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if owned:
            temp.unlink(missing_ok=True)


def _interrupted_error(cause: BaseException | None = None) -> BridgeError:
    err = BridgeError(
        "interrupted-setup-transaction",
        hint=hint_for_code("interrupted-setup-transaction"),
    )
    if cause is not None:
        err.__cause__ = cause
    return err


def read_transaction_locked(connection: Path) -> dict | None:
    """Read and validate setup-transaction.json while holding setup.lock."""
    try:
        tx_path = exact_canonical_child(connection, TX_FILE)
    except BridgeError as exc:
        raise _interrupted_error(exc) from exc
    if not tx_path.exists():
        return None
    try:
        tx = strict_json(read_bytes(exact_canonical_child(connection, TX_FILE, must_exist=True), 256 * 1024))
    except Exception as exc:
        raise _interrupted_error(exc) from exc
    if not isinstance(tx, dict) or tx.get("schema") != 1 or tx.get("state") not in VALID_STATES:
        raise _interrupted_error()
    return tx


def _try_remove_tree(path: Path) -> bool:
    """Best-effort recursive removal; returns True iff path no longer exists."""
    if not path.exists():
        return True
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


def cleanup_tx_artifacts_locked(connection: Path, tx: dict) -> list[str]:
    """Shared cleanup routine for terminal states ('committed' or 'rolled_back') under setup.lock.

    Deletes backup staging and environment rollback directories. Unlinks setup-transaction.json
    ONLY when every backup artifact has actually been removed; if a file lock prevents removal,
    preserves the terminal state in setup-transaction.json with cleanup_pending so a later
    recover/update/startup retries cleanup without ever rolling back a committed kit.
    """
    if tx.get("state") not in TERMINAL_STATES:
        raise ValueError("Refusing to clean up non-terminal setup transaction")

    pending: list[str] = []
    bpath = _validated_backup_dir(connection, tx)
    if bpath is not None and not _try_remove_tree(bpath):
        pending.append(bpath.name)

    for env_row in tx.get("envs") or ():
        if not isinstance(env_row, dict):
            raise ValueError("Invalid env record in setup transaction")
        _target, epath = _validated_env_paths(connection, tx, env_row)
        if epath is not None and not _try_remove_tree(epath):
            pending.append(epath.name)

    tx_path = exact_canonical_child(connection, TX_FILE)
    if not pending:
        tx_path.unlink(missing_ok=True)
        return []

    updated = dict(tx)
    updated["cleanup_pending"] = pending
    atomic_replace(tx_path, json.dumps(updated, ensure_ascii=True, indent=2).encode("utf-8"))
    return pending


def rollback_transaction_locked(connection: Path, tx: dict) -> list[str]:
    """Idempotently restore all tracked files & Python environments, persist 'rolled_back', then clean up.

    No backup file or folder is deleted until ALL files and BOTH environments have been restored
    AND setup-transaction.json has been durably updated to state='rolled_back'. Consequently,
    a hard crash at any point during rollback or cleanup can always be recovered cleanly.
    """
    broot = _validated_backup_dir(connection, tx)
    files_root = (
        exact_canonical_child(connection, broot.name, "files")
        if broot is not None
        else None
    )
    for row in reversed(tx.get("files") or ()):
        if not isinstance(row, dict):
            raise ValueError("Invalid file record in setup transaction")
        rel = row.get("rel")
        if not isinstance(rel, str) or rel not in TRACKED_REL_PATHS:
            raise ValueError(f"Unsupported tracked path in setup transaction: {rel!r}")
        rel_parts = tuple(rel.split("/"))
        target = exact_canonical_child(connection, *rel_parts, must_exist=False)
        if row.get("existed"):
            bak_name = row.get("backup")
            if files_root is None or not isinstance(bak_name, str) or not _BAK_NAME_RE.fullmatch(bak_name):
                raise ValueError(f"Invalid or missing transaction backup for {rel}")
            bak_path = exact_canonical_child(connection, broot.name, "files", bak_name, must_exist=True)
            if not bak_path.is_file():
                raise ValueError(f"Transaction backup file missing for {rel}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target = exact_canonical_child(connection, *rel_parts, must_exist=False)
            atomic_replace(target, bak_path.read_bytes())
        else:
            if target.is_file() or target.is_symlink():
                target.unlink(missing_ok=True)

    for env_row in reversed(tx.get("envs") or ()):
        if not isinstance(env_row, dict):
            raise ValueError("Invalid env record in setup transaction")
        target, backup = _validated_env_paths(connection, tx, env_row)
        if env_row.get("existed"):
            if backup is not None and backup.exists():
                if target.exists():
                    shutil.rmtree(target, ignore_errors=False)
                os.rename(backup, target)
            elif not target.exists():
                raise ValueError(f"Missing environment rollback directory for {env_row['name']}")
        else:
            if target.exists():
                shutil.rmtree(target, ignore_errors=False)

    # Durable commit of rollback BEFORE deleting a single backup artifact!
    tx["state"] = "rolled_back"
    atomic_replace(exact_canonical_child(connection, TX_FILE), json.dumps(tx, ensure_ascii=True, indent=2).encode("utf-8"))
    return cleanup_tx_artifacts_locked(connection, tx)


def recover_transaction_locked(connection: Path) -> dict:
    """Reconcile any interrupted setup/update transaction while holding setup.lock."""
    tx_path = connection / TX_FILE
    if not tx_path.exists():
        return {"recovered": False, "action": "none", "cleanup_pending": []}
    try:
        tx = read_transaction_locked(connection)
    except BridgeError as exc:
        raise ValueError("Invalid or corrupt setup-transaction.json; inspect connection directory before continuing") from exc
    assert tx is not None
    state = tx["state"]
    if state in TERMINAL_STATES:
        pending = cleanup_tx_artifacts_locked(connection, tx)
        return {
            "recovered": not pending,
            "action": "finalized-cleanup" if not pending else "cleanup-pending",
            "state": state,
            "cleanup_pending": pending,
            "tx_id": tx.get("tx_id"),
        }
    pending = rollback_transaction_locked(connection, tx)
    return {
        "recovered": True,
        "action": "rolled-back",
        "state": "rolled_back",
        "cleanup_pending": pending,
        "tx_id": tx.get("tx_id"),
    }


def read_machine_readonly_while_setup_lock_held(connection: Path) -> bytes:
    """Validate setup-transaction.json (read-only, NO cleanup mutations) and read machine.json under held setup.lock."""
    try:
        tx = read_transaction_locked(connection)
        if tx is not None and tx["state"] == "in_progress":
            raise _interrupted_error()
        m_path = exact_canonical_child(connection, "machine.json", must_exist=True)
        return read_bytes(m_path, 64 * 1024)
    except BridgeError:
        raise
    except FileNotFoundError:
        raise
    except OSError as exc:
        if not (connection / "machine.json").exists():
            raise
        raise _interrupted_error(exc) from exc


def read_machine_while_setup_lock_held(connection: Path) -> bytes:
    """Validate/finalize setup-transaction.json and read machine.json while caller ALREADY holds setup.lock."""
    try:
        tx = read_transaction_locked(connection)
        if tx is not None:
            if tx["state"] == "in_progress":
                raise _interrupted_error()
            # Terminal state ('committed' or 'rolled_back'): finalize cleanup via shared routine.
            # Even if a backup file is temporarily locked (pending non-empty), the live installation
            # is already consistent and setup-transaction.json remains on disk for later cleanup.
            cleanup_tx_artifacts_locked(connection, tx)
        m_path = exact_canonical_child(connection, "machine.json", must_exist=True)
        return read_bytes(m_path, 64 * 1024)
    except BridgeError:
        raise
    except FileNotFoundError:
        raise
    except OSError as exc:
        if not (connection / "machine.json").exists():
            raise
        raise _interrupted_error(exc) from exc


def check_and_read_machine_locked(connection: Path, *, lock_wait_seconds: float = 2.0) -> bytes:
    """Acquire setup.lock, check/finalize setup-transaction.json, and read machine.json under the SAME lock.

    Fails closed (interrupted-setup-transaction) if setup.lock cannot be acquired or if an
    in_progress/corrupt transaction exists. Never swallows lock errors and never inspects
    setup-transaction.json outside setup.lock.
    """
    try:
        lock_path = exact_canonical_child(connection, TX_LOCK)
        lock = ClientLock(lock_path, wait_seconds=lock_wait_seconds)
    except Exception as exc:
        raise _interrupted_error(exc) from exc

    try:
        with lock:
            return read_machine_while_setup_lock_held(connection)
    except BridgeError as exc:
        if exc.code == "client-lock-unavailable":
            raise _interrupted_error(exc) from exc
        raise
