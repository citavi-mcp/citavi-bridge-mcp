"""Portable, host-neutral stdio entrypoint. Select ONE explicitly activated session."""
from __future__ import annotations

import argparse
from dataclasses import fields
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import sys
import threading
import uuid

from citavi_bridge_mcp import __version__
from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION, Config, TOKEN
from citavi_bridge_mcp.hints import START_HINT, hint_for_code, launch_steps
from citavi_bridge_mcp.process_check import session_state
from citavi_bridge_mcp.provenance import loaded_code
from citavi_bridge_mcp.safety import (
    BridgeError,
    ClientLock,
    absolute,
    confined,
    exact_canonical_child,
    extract_cloud_id, valid_project_binding, READ_MODES,
    read_bytes,
    strict_json,
    validate_bridge_manifest_element,
    xml,
)
from citavi_bridge_mcp.setup_tx import (
    check_and_read_machine_locked,
    read_machine_readonly_while_setup_lock_held,
)
from citavi_bridge_mcp.tools import Tools
from citavi_bridge_mcp.write_transport import ALLOWED_WRITE_MODES, CLOUD_WRITE_MODES, PlanWriteTransport

ROOT = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def kit_identity(root=ROOT):
    manifest = strict_json(read_bytes(root / "kit-files.json", 512*1024))
    if not isinstance(manifest,dict) or manifest.get("schema") != 1 or not isinstance(manifest.get("files"),list):
        raise BridgeError("invalid-kit-manifest")
    seen = set()
    for row in manifest["files"]:
        if not isinstance(row,dict) or set(row) != {"path","sha256"} or not isinstance(row["path"],str):
            raise BridgeError("invalid-kit-manifest")
        relative = row["path"]
        if relative in seen or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise BridgeError("invalid-kit-manifest")
        seen.add(relative)
        path = confined(root / relative, (root,))
        if digest(path.read_bytes()) != row["sha256"]:
            raise BridgeError("kit-file-changed")
    calculated = digest(json.dumps(manifest["files"],sort_keys=True,separators=(",",":")).encode())
    if calculated != manifest["kit_id"]:
        raise BridgeError("kit-id-mismatch")
    expected = {row["path"][4:]:row["sha256"] for row in manifest["files"]
                if row["path"].startswith("src/citavi_bridge_mcp/")}
    expected = {key[len("citavi_bridge_mcp/"):]:value for key,value in expected.items()}
    actual = loaded_code()
    if actual["version"] != __version__ or actual["modules"] != expected:
        raise BridgeError("imported-provider-mismatch")
    return calculated


def _check_setup_transaction(connection: Path) -> bytes:
    """Acquire setup.lock, validate/finalize setup-transaction.json, and read machine.json under the same lock."""
    return check_and_read_machine_locked(connection)


_CLOUD_ID_STRICT_RE = re.compile(r"^[a-z][a-z0-9]{30,60}\Z")


def _parse_and_validate_machine(connection: Path, kit_id: str, raw_bytes: bytes) -> tuple[dict, str]:
    """Validate full operational machine.json schema and kit binding from ONE exact byte buffer."""
    buf_sha = digest(raw_bytes)
    data = strict_json(raw_bytes)
    if (
        not isinstance(data, dict)
        or type(data.get("schema")) is not int
        or data.get("schema") != 1
        or not isinstance(data.get("project_name"), str)
        or not data["project_name"].strip()
        or not valid_project_binding(data, connection)
    ):
        raise BridgeError("machine-settings-mismatch")
    bridge_root = data.get("bridge_root")
    expected_bridge_root = str(connection / "bridge-data")
    if not isinstance(bridge_root, str) or os.path.normcase(bridge_root) != os.path.normcase(expected_bridge_root):
        raise BridgeError("machine-settings-mismatch")
    input_roots = data.get("input_roots")
    if (
        not isinstance(input_roots, list)
        or len(input_roots) < 1
        or not all(isinstance(p, str) and bool(p.strip()) and Path(p).is_absolute() for p in input_roots)
    ):
        raise BridgeError("machine-settings-mismatch")
    uv_exe = data.get("uv_executable")
    if not isinstance(uv_exe, str) or not uv_exe.strip() or not Path(uv_exe).is_absolute():
        raise BridgeError("machine-settings-mismatch")
    write_mode = data.get("write_mode", "readonly")
    if write_mode in READ_MODES:
        mode_ok = data.get("read_only") is True
    elif write_mode == "CloudTestWrites":
        mode_ok = data.get("read_only") is False and data["project_name"].startswith("CitaviBridgeTest-")
    elif write_mode in ("CloudOriginalWrites", "LocalWrites"):
        mode_ok = data.get("read_only") is False
    else:
        mode_ok = False
    if not mode_ok:
        raise BridgeError("machine-settings-mismatch")
    if data.get("kit_id") != kit_id:
        raise BridgeError(
            "machine-settings-mismatch",
            stale_side="machine.json",
            stale_machine=data,
            hint=(
                "Verbindungsordner (machine.json) ist veraltet gegenueber dem aktuellen MCP-Kit. "
                f"Bitte ausfuehren: python setup.py update --connection-dir \"{connection}\""
            ),
        )
    return data, buf_sha


def machine_settings_with_sha(connection, kit_id) -> tuple[dict, str]:
    """Read, hash, and validate ONE single machine.json buffer atomically under setup.lock."""
    connection = absolute(str(connection))
    raw_bytes = _check_setup_transaction(connection)
    return _parse_and_validate_machine(connection, kit_id, raw_bytes)


def _machine_settings_while_setup_lock_held(connection: Path, kit_id: str) -> tuple[dict, str]:
    """Read, hash, and validate machine.json (read-only, no tx cleanup) when caller ALREADY holds setup.lock."""
    raw_bytes = read_machine_readonly_while_setup_lock_held(connection)
    return _parse_and_validate_machine(connection, kit_id, raw_bytes)


def machine_settings(connection, kit_id):
    return machine_settings_with_sha(connection, kit_id)[0]


def machine_project_matcher(machine: dict):
    """Return a strict snapshot ConnectionIdentifier matcher bound to machine.json."""
    if machine.get("project_type") == "DesktopSQLite":
        path = machine["project_path"]
        return lambda value: isinstance(value, str) and value.casefold() == path.casefold()
    cloud_id = machine["cloud_id"]
    cloud_path = "cloud:" + cloud_id
    return lambda value: isinstance(value, str) and value in (cloud_path, cloud_id)


def config_buffer(data):
    """Hash and parse the same buffer; never reread Config.load(path)."""
    row = strict_json(data)
    allowed = {field.name for field in fields(Config)}
    if (not isinstance(row,dict) or type(row.get("schema")) is not int or row.pop("schema") != 1
            or set(row) != allowed):
        raise BridgeError("binding-schema-mismatch")
    row["bridge_root"] = absolute(row["bridge_root"])
    row["output_root"] = absolute(row["output_root"])
    if not isinstance(row["input_roots"],list):
        raise BridgeError("invalid-input-roots")
    row["input_roots"] = tuple(absolute(p) for p in row["input_roots"])
    return Config(**row)


def no_session_hint(project_name: str) -> str:
    return hint_for_code("no-active-bridge-session", configured_project_name=project_name) or ""


def other_session_hint() -> str:
    return hint_for_code("other-session-active") or ""


def startup_context_with_sha(connection, root=ROOT):
    """Validated once at MCP server startup; returns atomic (connection, identity, machine, machine_sha)."""
    connection = absolute(str(connection))
    identity = kit_identity(root)
    machine, machine_sha = machine_settings_with_sha(connection, identity)
    return connection, identity, machine, machine_sha


def startup_context(connection, root=ROOT):
    """Validated once at MCP server startup; hard failure if kit or machine.json is invalid."""
    connection, identity, machine, _ = startup_context_with_sha(connection, root=root)
    return connection, identity, machine


def _load_activation_candidate(connection: Path, identity: str, machine: dict):
    """Read and validate activation.json, binding.json, READY.json against machine.json."""
    act_path = exact_canonical_child(connection, "activation.json")
    if not act_path.is_file():
        return None
    activation_bytes = read_bytes(exact_canonical_child(connection, "activation.json", must_exist=True), 64 * 1024)
    activation = strict_json(activation_bytes)
    if not isinstance(activation, dict):
        raise BridgeError("invalid-activation")
    token = activation.get("session", "")
    if (
        type(activation.get("schema")) is not int
        or activation.get("schema") != 1
        or activation.get("kit_id") != identity
        or not isinstance(token, str)
        or not TOKEN.fullmatch(token)
        or activation.get("binding_path") != "Sessions/" + token + "/binding.json"
    ):
        raise BridgeError("invalid-activation")
    try:
        path = exact_canonical_child(connection, "Sessions", token, "binding.json", must_exist=True)
    except FileNotFoundError as exc:
        raise BridgeError("binding-missing") from exc
    except BridgeError as exc:
        if exc.code == "path-outside-allowed-roots":
            raise BridgeError("binding-path-redirected") from exc
        raise
    if path != connection / "Sessions" / token / "binding.json":
        raise BridgeError("binding-path-redirected")
    try:
        data = read_bytes(path, 64 * 1024)
    except FileNotFoundError as exc:
        raise BridgeError("binding-missing") from exc
    if digest(data) != activation.get("binding_sha256"):
        raise BridgeError("binding-hash-mismatch")
    config = config_buffer(data)
    expected = {
        "session": config.session,
        "project_key": config.project_key,
        "process_id": config.process_id,
        "started_utc": config.started_utc,
        "project_name": config.project_name,
        "project_path": config.project_path,
        "implementation_version": config.implementation_version,
    }
    if any(activation.get(k) != v for k, v in expected.items()):
        raise BridgeError("activation-binding-mismatch")
    try:
        ready_path = exact_canonical_child(connection, "Sessions", token, "READY.json", must_exist=True)
        ready_bytes = read_bytes(ready_path, 64 * 1024)
    except FileNotFoundError as exc:
        raise BridgeError("activation-not-committed") from exc
    ready = strict_json(ready_bytes)
    if (
        not isinstance(ready, dict)
        or ready.get("session") != token
        or ready.get("state") != "READY"
        or ready.get("binding_sha256") != activation["binding_sha256"]
    ):
        raise BridgeError("activation-not-committed")
    expected_project_path = (
        "cloud:" + machine["cloud_id"]
        if machine["project_type"] == "DesktopCloud"
        else machine.get("project_path", "")
    )
    if (
        config.session != token
        or config.project_type != machine["project_type"]
        or config.project_name != machine["project_name"]
        or not config.same_project(expected_project_path)
        or config.implementation_version != BRIDGE_IMPLEMENTATION_VERSION
        or str(config.bridge_root) != machine["bridge_root"]
        or config.bridge_root != connection / "bridge-data"
        or config.output_root != connection / "Sessions" / token / "Outputs"
        or config.input_roots != tuple(absolute(p) for p in machine["input_roots"])
    ):
        raise BridgeError("binding-not-authorized-by-machine")
    return config, digest(activation_bytes)


def select_activation(connection, root=ROOT):
    """Validate and return the currently activated open session."""
    connection, identity, machine = startup_context(connection, root=root)
    candidate = _load_activation_candidate(connection, identity, machine)
    if candidate is None:
        raise BridgeError("no-active-bridge-session", hint=no_session_hint(machine["project_name"]))
    config, activation_sha = candidate
    FileClient(config).check_manifest()
    return config, activation_sha


def _read_manifest_state(config: Config, *, probe=None) -> str:
    """Verify full manifest identity against ``config`` before evaluating process state.

    Any missing, unreadable, malformed or identity-mismatched manifest returns ``unknown``
    (fail closed: blocks session takeover).
    """
    try:
        folder = exact_canonical_child(config.bridge_root, config.session, must_exist=True)
        if folder != config.bridge_root / config.session or not folder.is_dir():
            return "unknown"
        m_path = exact_canonical_child(folder, "manifest.xml", must_exist=True)
        m = xml(read_bytes(m_path, 64 * 1024))
    except (FileNotFoundError, BridgeError, OSError):
        return "unknown"
    expected = {
        "version": "6",
        "attemptProtocol": "1",
        "implementationVersion": config.implementation_version,
        "session": config.session,
        "projectKey": config.project_key,
        "projectName": config.project_name,
        "projectType": config.project_type,
        "processId": str(config.process_id),
        "startedUtc": config.started_utc,
    }
    directory_attr = m.get("directory", "")
    dir_ok = (
        bool(directory_attr)
        and Path(directory_attr).is_absolute()
        and os.path.normcase(directory_attr) == os.path.normcase(str(folder))
    )
    if (
        m.tag != "bridge"
        or any(m.get(k) != v for k, v in expected.items())
        or not config.same_project(m.get("projectPath", ""))
        or not dir_ok
    ):
        return "unknown"
    return session_state(m, probe=probe)


def _peek_activation_session(connection: Path) -> str | None:
    try:
        act_path = exact_canonical_child(connection, "activation.json")
        if not act_path.is_file():
            return None
        raw = strict_json(read_bytes(exact_canonical_child(connection, "activation.json", must_exist=True), 64 * 1024))
        if isinstance(raw, dict) and isinstance(raw.get("session"), str):
            return raw["session"]
    except (BridgeError, OSError):
        return None
    return None


class SessionManager:
    """Atomic per-call session binding and takeover manager (AP-16).

    Rules:
    1. Binding is evaluated on every tool call under a thread lock before client.lock,
       and re-verified under client.lock right before request publication.
    2. Switches ONLY when unbound or the bound session is provably ``closed`` or ``dead``
       (after full manifest identity verification). Never switches while ``open`` or
       ``unknown`` (raises ``other-session-active`` if a newer activation exists).
    3. Never switches projects; activation.json, binding.json (hash+parse same buffer)
       and READY.json are freshly read and checked against machine.json on every call.
    4. Emits ``session`` on every response and one-shot ``session_changed`` +
       ``previous_session`` on the first call after a switch; records every bind/switch
       in the audit stream.
    """

    def __init__(self, connection: Path, identity: str, machine: dict, *, audit_fn=None, probe=None, machine_sha: str | None = None):
        self.connection = absolute(str(connection))
        self.identity = identity
        self._machine = dict(machine)
        self._audit = audit_fn or (lambda event, **kw: None)
        self._probe = probe
        self._lock = threading.Lock()
        self._bound: Config | None = None
        self._bound_sha: str | None = None
        self._last_session: str | None = None
        self._machine_sync_gen: int = 0
        self._machine_file_sha256: str | None = machine_sha
        if self._machine_file_sha256 is None:
            # Bind constructor digest ONLY when the locked disk buffer matches the supplied machine dict,
            # so we never pair stale machine A with the digest of newer disk machine B.
            try:
                disk_m, disk_sha = machine_settings_with_sha(self.connection, self.identity)
                if disk_m == self._machine:
                    self._machine_file_sha256 = disk_sha
            except (BridgeError, FileNotFoundError, OSError):
                self._machine_file_sha256 = None

    def _invalidate_authorization_locked(self) -> None:
        self._machine_sync_gen += 1
        self._bound = None
        self._bound_sha = None
        self._machine_file_sha256 = None
        self._machine = {**self._machine, "read_only": True, "write_mode": "readonly"}

    @property
    def machine(self) -> dict:
        with self._lock:
            return dict(self._machine)

    def _apply_fresh_machine_locked(self, fresh: dict, cur_sha: str, *, audit_event: str = "binding-synced-from-disk", force_unbind: bool = False) -> dict:
        """Install already-validated (fresh, cur_sha) under self._lock (NEVER acquires setup.lock!)."""
        if not force_unbind and self._machine_file_sha256 is not None and cur_sha == self._machine_file_sha256:
            return self._machine

        changed = force_unbind or (
            fresh.get("project_path") != self._machine.get("project_path")
            or fresh.get("project_type") != self._machine.get("project_type")
            or fresh.get("cloud_id") != self._machine.get("cloud_id")
            or fresh.get("project_name") != self._machine.get("project_name")
            or fresh.get("write_mode", "readonly") != self._machine.get("write_mode", "readonly")
            or fresh.get("read_only") != self._machine.get("read_only")
        )
        prev_cloud = self._machine.get("cloud_id")
        prev_session = self._bound.session if self._bound is not None else None
        self._machine_sync_gen += 1
        self._machine = dict(fresh)
        self._machine_file_sha256 = cur_sha
        if changed:
            self._bound = None
            self._bound_sha = None
            self._audit(
                audit_event,
                session=None,
                previous_session=prev_session,
                previous_cloud_id=prev_cloud,
                cloud_id=self._machine.get("cloud_id"),
                write_mode=self._machine.get("write_mode", "readonly"),
            )
        return self._machine

    def sync_machine_from_disk(self) -> dict:
        """Read machine.json under setup.lock OUTSIDE self._lock, then install under self._lock if no newer reload won.

        Preserves strict global lock order: setup.lock -> SessionManager._lock (zero lock inversion)
        and monotonic generation ordering so a delayed older read never overwrites a newer reload_machine.
        """
        with self._lock:
            start_gen = self._machine_sync_gen
        try:
            fresh, cur_sha = machine_settings_with_sha(self.connection, self.identity)
        except FileNotFoundError as exc:
            with self._lock:
                if self._machine_sync_gen == start_gen:
                    self._invalidate_authorization_locked()
            raise BridgeError("machine-settings-missing") from exc
        except BridgeError:
            with self._lock:
                if self._machine_sync_gen == start_gen:
                    self._invalidate_authorization_locked()
            raise
        except OSError as exc:
            with self._lock:
                if self._machine_sync_gen == start_gen:
                    self._invalidate_authorization_locked()
            raise BridgeError("machine-settings-mismatch") from exc
        with self._lock:
            if self._machine_sync_gen != start_gen:
                return dict(self._machine)
            return dict(self._apply_fresh_machine_locked(fresh, cur_sha))

    def reload_machine(self, new_machine: dict | None = None) -> None:
        """Atomically install the committed machine.json binding & digest from one single locked buffer."""
        try:
            fresh, fresh_sha = machine_settings_with_sha(self.connection, self.identity)
        except FileNotFoundError as exc:
            with self._lock:
                self._invalidate_authorization_locked()
            raise BridgeError("machine-settings-missing") from exc
        except BridgeError:
            with self._lock:
                self._invalidate_authorization_locked()
            raise
        with self._lock:
            self._apply_fresh_machine_locked(fresh, fresh_sha, audit_event="binding-rebound", force_unbind=True)

    def match_snapshot_project(self, value: str) -> bool:
        """Dynamic snapshot ConnectionIdentifier matcher bound to the latest committed machine.json."""
        cur = self.sync_machine_from_disk()
        return machine_project_matcher(cur)(value)

    def match_snapshot_project_under_setup_lock(self, value: str) -> bool:
        """Recheck snapshot ConnectionIdentifier against machine.json while caller ALREADY holds setup.lock."""
        try:
            fresh, fresh_sha = _machine_settings_while_setup_lock_held(self.connection, self.identity)
        except FileNotFoundError as exc:
            with self._lock:
                self._invalidate_authorization_locked()
            raise BridgeError("machine-settings-missing") from exc
        except BridgeError:
            with self._lock:
                self._invalidate_authorization_locked()
            raise
        except OSError as exc:
            with self._lock:
                self._invalidate_authorization_locked()
            raise BridgeError("machine-settings-mismatch") from exc
        with self._lock:
            self._machine = dict(fresh)
            self._machine_file_sha256 = fresh_sha
        return machine_project_matcher(fresh)(value)

    @property
    def bound_config(self) -> Config | None:
        with self._lock:
            return self._bound

    def current_session_id(self) -> str | None:
        with self._lock:
            return self._bound.session if self._bound is not None else None

    def _no_session(self) -> BridgeError:
        return BridgeError(
            "no-active-bridge-session",
            session=None,
            hint=no_session_hint(self._machine["project_name"]),
        )

    def _diagnose_no_session_mismatch(self) -> BridgeError | None:
        """Detect a project/Cloud-ID mismatch reported by Citavi-Verbinden.cs when no matching session is active.

        Prefers live verified session evidence (testproject-session.xml) over startup rejection markers
        (last-startup-rejection.xml), enforces exact canonical child paths, and validates marker binding
        and freshness.
        """
        cur_machine = self._machine
        if cur_machine.get("project_type") != "DesktopCloud":
            return None
        conf_id = cur_machine.get("cloud_id", "")
        conf_name = cur_machine.get("project_name", "")

        latest_session_started: datetime | None = None
        try:
            sess_path = exact_canonical_child(self.connection, "bridge-data", "testproject-session.xml")
        except BridgeError:
            sess_path = None
        if sess_path is not None and sess_path.is_file():
            try:
                m = xml(read_bytes(sess_path, 64 * 1024))
            except (BridgeError, OSError):
                m = None
            if m is not None and m.tag == "bridge":
                # Start with NO verified live record; accept ONLY when the pointer has a valid 32-hex session
                # token AND bridge-data/<token>/manifest.xml passes full structural validation and matches
                # non-empty session + process identity.
                live_m = None
                m_token = m.get("session", "")
                m_pid = m.get("processId", "")
                m_started = m.get("startedUtc", "")
                if TOKEN.fullmatch(m_token) and m_pid and m_started:
                    try:
                        bridge_root = exact_canonical_child(self.connection, "bridge-data", must_exist=True)
                        sm_path = exact_canonical_child(self.connection, "bridge-data", m_token, "manifest.xml", must_exist=True)
                        sm = xml(read_bytes(sm_path, 64 * 1024))
                        validate_bridge_manifest_element(sm, rel_parts=(m_token, "manifest.xml"), bridge_root=bridge_root)
                        if (
                            sm.get("session") == m_token
                            and sm.get("projectPath") == m.get("projectPath")
                            and sm.get("projectName") == m.get("projectName")
                            and sm.get("projectType") == m.get("projectType")
                            and sm.get("processId") == m_pid
                            and sm.get("startedUtc") == m_started
                        ):
                            live_m = sm
                    except (BridgeError, FileNotFoundError, OSError):
                        live_m = None
                if live_m is not None:
                    live_state = session_state(live_m, probe=self._probe)
                    if live_state in ("open", "closed"):
                        raw_started = live_m.get("startedUtc", "")
                        if raw_started:
                            try:
                                st_dt = datetime.fromisoformat(raw_started.replace("Z", "+00:00"))
                                if st_dt.utcoffset() is not None:
                                    latest_session_started = st_dt.astimezone(timezone.utc)
                            except ValueError:
                                pass
                    if live_state == "open":
                        # Verified live session evidence is decisive — never fall through to stale rejection markers!
                        obs_type = live_m.get("projectType", "")
                        if obs_type != "DesktopCloud":
                            return BridgeError(
                                "project-type-mismatch",
                                session=None,
                                configured_project_type="DesktopCloud",
                                **({"observed_project_type": obs_type} if obs_type in ("DesktopCloud", "DesktopSQLite") else {}),
                                hint=(
                                    "Die aktive Brueckensitzung gehoert nicht zu einem Cloud-Projekt. "
                                    "Bitte das Brueckenfenster schliessen und das richtige Projekt oeffnen."
                                ),
                            )
                        obs_id = ""
                        raw_obs_path = live_m.get("projectPath", "")
                        if raw_obs_path.startswith("cloud:"):
                            try:
                                obs_id = extract_cloud_id(raw_obs_path)
                            except BridgeError:
                                obs_id = ""
                        obs_name = live_m.get("projectName", "")
                        if obs_id and obs_id != conf_id:
                            return BridgeError(
                                "project-cloud-id-mismatch",
                                session=None,
                                configured_cloud_id=conf_id,
                                observed_cloud_id=obs_id,
                                configured_project_name=conf_name,
                                **({"observed_project_name": obs_name} if obs_name else {}),
                                hint=(
                                    f"Cloud-ID-Abweichung erkannt: machine.json erwartet '{conf_id}', "
                                    f"die aktive Brueckensitzung meldet aber '{obs_id}'. "
                                    "Bitte das Brueckenfenster schliessen, die Bindung mit 'setup_rebind' korrigieren und 'Citavi-Verbinden.cs' neu starten."
                                ),
                            )
                        if obs_name and obs_name != conf_name:
                            return BridgeError(
                                "project-name-mismatch",
                                session=None,
                                configured_cloud_id=conf_id,
                                **({"observed_cloud_id": obs_id} if obs_id else {}),
                                configured_project_name=conf_name,
                                observed_project_name=obs_name,
                                hint=(
                                    "Der Projektname der aktiven Brueckensitzung weicht von machine.json ab. "
                                    "Bitte das Brueckenfenster schliessen, die Bindung mit 'setup_rebind' korrigieren und 'Citavi-Verbinden.cs' neu starten."
                                ),
                            )
                        return None

        try:
            rej_path = exact_canonical_child(self.connection, "bridge-data", "last-startup-rejection.xml")
        except BridgeError:
            rej_path = None
        if rej_path is not None and rej_path.is_file():
            try:
                rej = xml(read_bytes(rej_path, 64 * 1024))
            except (BridgeError, OSError):
                rej = None
            if (
                rej is not None
                and rej.tag == "startupRejection"
                and rej.get("schema") == "1"
                and rej.get("implementationVersion") == BRIDGE_IMPLEMENTATION_VERSION
                and rej.get("configuredProjectType") == "DesktopCloud"
                and rej.get("configuredCloudId") == conf_id
                and rej.get("configuredProjectName") == conf_name
            ):
                raw_rec = rej.get("recordedUtc", "")
                rec_dt: datetime | None = None
                try:
                    parsed_dt = datetime.fromisoformat(raw_rec.replace("Z", "+00:00"))
                    if parsed_dt.utcoffset() is not None:
                        rec_dt = parsed_dt.astimezone(timezone.utc)
                except ValueError:
                    rec_dt = None
                now_utc = datetime.now(timezone.utc)
                if rec_dt is None or rec_dt > now_utc + timedelta(minutes=5) or (now_utc - rec_dt) > timedelta(hours=24):
                    return None
                if latest_session_started is not None and rec_dt < latest_session_started:
                    return None
                is_historical = (now_utc - rec_dt) > timedelta(minutes=5)
                reason = rej.get("reason", "")
                obs_type = rej.get("observedProjectType", "")
                if reason == "project-type-mismatch" and obs_type == "DesktopSQLite":
                    return BridgeError(
                        "project-type-mismatch",
                        session=None,
                        configured_project_type="DesktopCloud",
                        observed_project_type="DesktopSQLite",
                        **({"historical": True} if is_historical else {}),
                        hint=(
                            "Das in Citavi 7 geoeffnete Projekt ist ein lokales Projekt (DesktopSQLite), "
                            "machine.json erwartet aber ein Cloud-Projekt (DesktopCloud). "
                            "Bitte das konfigurierte Cloud-Projekt oeffnen und 'Citavi-Verbinden.cs' neu starten."
                        ),
                    )
                if obs_type != "DesktopCloud":
                    return None
                raw_obs_id = rej.get("observedCloudId", "")
                obs_id = ""
                if raw_obs_id:
                    try:
                        obs_id = extract_cloud_id(raw_obs_id)
                    except BridgeError:
                        obs_id = ""
                obs_name = rej.get("observedProjectName", "")
                if reason == "cloud-id-mismatch" and obs_id and obs_id != conf_id:
                    return BridgeError(
                        "project-cloud-id-mismatch",
                        session=None,
                        configured_cloud_id=conf_id,
                        observed_cloud_id=obs_id,
                        configured_project_name=conf_name,
                        **({"historical": True} if is_historical else {}),
                        **({"observed_project_name": obs_name} if obs_name else {}),
                        hint=(
                            f"Cloud-ID-Abweichung erkannt: machine.json erwartet '{conf_id}', "
                            f"das geoeffnete Citavi-Projekt meldet aber '{obs_id}'. "
                            "Bitte die Bindung mit 'setup_rebind' korrigieren und danach 'Citavi-Verbinden.cs' in Citavi 7 neu starten."
                        ),
                    )
                if reason == "project-name-mismatch" and obs_name and obs_name != conf_name:
                    return BridgeError(
                        "project-name-mismatch",
                        session=None,
                        configured_cloud_id=conf_id,
                        **({"observed_cloud_id": obs_id} if obs_id else {}),
                        configured_project_name=conf_name,
                        **({"historical": True} if is_historical else {}),
                        observed_project_name=obs_name,
                        hint=(
                            "Der Projektname des geoeffneten Citavi-Projekts weicht von machine.json ab. "
                            "Bitte das richtige Projekt in Citavi 7 oeffnen oder die Bindung mit 'setup_rebind' korrigieren."
                        ),
                    )
        return None

    def _verify_bound_activation(self, expected_config: Config, expected_sha: str, *, machine_override: dict | None = None) -> None:
        """Re-read and validate activation.json, binding.json and READY.json for the bound session."""
        cur_session = expected_config.session
        activated_token = _peek_activation_session(self.connection)
        if activated_token is not None and activated_token != cur_session:
            raise BridgeError("other-session-active", session=cur_session, hint=other_session_hint())
        machine = machine_override if machine_override is not None else self._machine
        try:
            candidate = _load_activation_candidate(self.connection, self.identity, machine)
        except BridgeError as exc:
            exc.details.setdefault("session", cur_session)
            raise
        if candidate is None:
            raise BridgeError("invalid-activation", session=cur_session)
        cand_config, cand_sha = candidate
        if cand_config.session != cur_session:
            raise BridgeError("other-session-active", session=cur_session, hint=other_session_hint())
        if cand_config != expected_config or cand_sha != expected_sha:
            raise BridgeError("activation-binding-mismatch", session=cur_session)

    def _make_pre_publish_check(self, expected_config: Config, expected_sha: str, *, required_write_mode: str | None = None):
        def _check():
            fresh_machine = None
            if required_write_mode is not None:
                # Runs inside PlanWriteTransport._publish_guard while setup.lock AND activation.lock are held!
                try:
                    fresh_machine, fresh_sha = _machine_settings_while_setup_lock_held(self.connection, self.identity)
                except FileNotFoundError as exc:
                    with self._lock:
                        self._invalidate_authorization_locked()
                    raise BridgeError("machine-settings-missing", session=expected_config.session) from exc
                except BridgeError as exc:
                    with self._lock:
                        self._invalidate_authorization_locked()
                    exc.details.setdefault("session", expected_config.session)
                    raise
                except OSError as exc:
                    with self._lock:
                        self._invalidate_authorization_locked()
                    raise BridgeError("machine-settings-mismatch", session=expected_config.session) from exc
                with self._lock:
                    self._machine = dict(fresh_machine)
                    self._machine_file_sha256 = fresh_sha
                if (
                    fresh_machine.get("write_mode") != required_write_mode
                    or fresh_machine.get("read_only") is not False
                    or expected_config.project_type != fresh_machine["project_type"]
                    or not machine_project_matcher(fresh_machine)(expected_config.project_path)
                    or expected_config.project_name != fresh_machine["project_name"]
                ):
                    with self._lock:
                        self._invalidate_authorization_locked()
                    raise BridgeError("write-mode-not-authorized", session=expected_config.session)
            self._verify_bound_activation(expected_config, expected_sha, machine_override=fresh_machine)
            st = _read_manifest_state(expected_config, probe=self._probe)
            if st in ("closed", "dead"):
                raise BridgeError("manifest-binding-mismatch", session=expected_config.session)
        return _check

    def acquire(self) -> tuple[Tools, dict]:
        # Sync machine.json under setup.lock BEFORE acquiring self._lock (strict lock order: setup.lock -> _lock).
        self.sync_machine_from_disk()
        with self._lock:
            switch_reason: str | None = None
            previous_session: str | None = None

            if self._bound is not None:
                cur_session = self._bound.session
                state = _read_manifest_state(self._bound, probe=self._probe)
                if state in ("open", "unknown"):
                    # Rules 2 & 3 (P1-1, P1-2): Never switch while open or unknown;
                    # ALWAYS freshly re-verify activation.json, binding.json and READY.json!
                    self._verify_bound_activation(self._bound, self._bound_sha or "")
                    client = FileClient(
                        self._bound,
                        pre_publish_check=self._make_pre_publish_check(self._bound, self._bound_sha or ""),
                        activation_lock_path=self.connection / "activation.lock",
                    )
                    try:
                        client.check_manifest()
                    except BridgeError as exc:
                        exc.details.setdefault("session", cur_session)
                        raise
                    return Tools(client), {"session": cur_session}
                # Bound session is provably closed or dead (identity verified) -> clear binding before rebinding.
                previous_session = cur_session
                switch_reason = f"previous-session-{state}"
                self._bound = None
                self._bound_sha = None
                self._audit("session-unbound", session=None, previous_session=previous_session, reason=switch_reason)

            # Unbound (initial or previous session closed/dead): freshly read & validate activation.
            candidate = _load_activation_candidate(self.connection, self.identity, self._machine)
            if candidate is None:
                mismatch = self._diagnose_no_session_mismatch()
                if mismatch is not None:
                    raise mismatch
                raise self._no_session()
            cand_config, cand_sha = candidate
            if previous_session is not None and cand_config.session == previous_session:
                mismatch = self._diagnose_no_session_mismatch()
                if mismatch is not None:
                    raise mismatch
                raise self._no_session()
            cand_state = _read_manifest_state(cand_config, probe=self._probe)
            if cand_state in ("closed", "dead"):
                mismatch = self._diagnose_no_session_mismatch()
                if mismatch is not None:
                    raise mismatch
                raise self._no_session()
            client = FileClient(
                cand_config,
                pre_publish_check=self._make_pre_publish_check(cand_config, cand_sha),
                activation_lock_path=self.connection / "activation.lock",
            )
            client.check_manifest()

            self._bound = cand_config
            self._bound_sha = cand_sha
            if self._last_session is not None and self._last_session != cand_config.session:
                prev = previous_session or self._last_session
                reason = switch_reason or "new-session-after-unbound"
                self._last_session = cand_config.session
                self._audit(
                    "session-switched",
                    session=cand_config.session,
                    previous_session=prev,
                    reason=reason,
                    activation_sha256=cand_sha,
                )
                return Tools(client), {
                    "session": cand_config.session,
                    "session_changed": True,
                    "previous_session": prev,
                }
            self._last_session = cand_config.session
            self._audit(
                "session-bound",
                session=cand_config.session,
                previous_session=None,
                reason="initial-bind",
                activation_sha256=cand_sha,
            )
            return Tools(client), {"session": cand_config.session}

    def acquire_write(self, write_mode: str) -> tuple[PlanWriteTransport, dict]:
        cur_machine = self.sync_machine_from_disk()
        if write_mode not in ALLOWED_WRITE_MODES or cur_machine.get("write_mode") != write_mode or cur_machine.get("read_only") is not False:
            raise BridgeError("write-mode-not-authorized", session=self.current_session_id())
        tools, extra = self.acquire()
        client = tools.client
        with self._lock:
            bound_sha = self._bound_sha or ""
        transport = PlanWriteTransport(
            client.config,
            write_mode=write_mode,
            lock_wait_seconds=client.lock_wait_seconds,
            pre_publish_check=self._make_pre_publish_check(client.config, bound_sha, required_write_mode=write_mode),
            activation_lock_path=exact_canonical_child(self.connection, "activation.lock"),
            setup_lock_path=exact_canonical_child(self.connection, "setup.lock"),
        )
        try:
            transport.check_manifest()
        except BridgeError as exc:
            exc.details.setdefault("session", client.config.session)
            raise
        return transport, extra


def build_server(connection, identity=None, machine=None, *, root=ROOT, probe=None, toolsets=None, machine_sha: str | None = None):
    from citavi_bridge_mcp.server import create_server

    connection = absolute(str(connection))
    if identity is None or machine is None:
        connection, identity, machine, machine_sha = startup_context_with_sha(connection, root=root)
    elif machine_sha is None:
        # Install BOTH validated machine dict and its digest from ONE single locked buffer read
        # before registering tools (never pair a stale in-memory machine with a newer disk digest).
        machine, machine_sha = machine_settings_with_sha(connection, identity)

    # Validate canonical Logs/Clients path BEFORE creating audit directory or exclusively creating audit.ndjson.
    logs_dir = exact_canonical_child(connection, "Logs")
    logs_dir.mkdir(exist_ok=True)
    exact_canonical_child(connection, "Logs", must_exist=True)
    clients_dir = exact_canonical_child(connection, "Logs", "Clients")
    clients_dir.mkdir(exist_ok=True)
    exact_canonical_child(connection, "Logs", "Clients", must_exist=True)
    run_id = uuid.uuid4().hex
    directory = exact_canonical_child(connection, "Logs", "Clients", run_id)
    directory.mkdir(exist_ok=False)
    log = exact_canonical_child(connection, "Logs", "Clients", run_id, "audit.ndjson")
    audit_lock = threading.Lock()
    with log.open("xb") as init_stream:
        st_init = os.fstat(init_stream.fileno())
        audit_file_id = (st_init.st_dev, st_init.st_ino)
        init_stream.flush()

    def record(event, *, session=None, **data):
        line = (json.dumps({"utc": datetime.now(timezone.utc).isoformat(), "event": event,
                "session": session, **data}, ensure_ascii=True) + "\n").encode()
        with audit_lock:
            fd: int | None = None
            try:
                verified = exact_canonical_child(connection, "Logs", "Clients", run_id, "audit.ndjson", must_exist=True)
                fd = os.open(str(verified), os.O_WRONLY | os.O_APPEND)
                st_now = os.fstat(fd)
                if not stat.S_ISREG(st_now.st_mode) or (st_now.st_dev, st_now.st_ino) != audit_file_id:
                    raise BridgeError("audit-log-replaced")
                os.write(fd, line)
            except BridgeError as exc:
                if exc.code == "audit-log-replaced":
                    raise
                raise BridgeError("audit-log-replaced") from exc
            except (FileNotFoundError, OSError) as exc:
                raise BridgeError("audit-log-replaced") from exc
            finally:
                if fd is not None:
                    os.close(fd)

    record("server-start", session=None, kit_id=identity, remoteVerified=False)
    manager = SessionManager(connection, identity, machine, audit_fn=record, probe=probe, machine_sha=machine_sha)
    index_dir = exact_canonical_child(connection, "Index")
    from citavi_bridge_mcp.toolsets import parse_toolsets as _parse_ts
    try:
        if isinstance(toolsets, str):
            _startup_ts = _parse_ts(toolsets)
        elif toolsets is None:
            _startup_ts = _parse_ts(None)
        else:
            _startup_ts = _parse_ts(",".join(toolsets))
    except BridgeError:
        _startup_ts = ("core",)
    effective_write_mode = machine.get("write_mode", "readonly")
    startup_write_registered = (
        ("write" in _startup_ts)
        and effective_write_mode in ALLOWED_WRITE_MODES
        and machine.get("read_only") is False
    )

    def _compute_reload_required(cur_machine: dict) -> bool:
        configured_wants_write = (
            cur_machine.get("write_mode", "readonly") in ALLOWED_WRITE_MODES
            and cur_machine.get("read_only") is False
        )
        return ("write" in _startup_ts) and (startup_write_registered != configured_wants_write)

    def _current_write_state() -> tuple[bool, str]:
        try:
            cur = manager.sync_machine_from_disk()
        except BridgeError:
            # Fail closed: missing or malformed machine.json immediately revokes write authorization.
            return False, "readonly"
        cur_mode = cur.get("write_mode", "readonly")
        cur_ro = cur.get("read_only", True)
        if startup_write_registered and cur_mode in ALLOWED_WRITE_MODES and cur_ro is False:
            return True, cur_mode
        return False, "readonly"

    write_provider = (
        (lambda: manager.acquire_write(manager.sync_machine_from_disk().get("write_mode", "readonly")))
        if effective_write_mode in ALLOWED_WRITE_MODES and machine.get("read_only") is False
        else None
    )

    class _OperationalSetupController:
        def __init__(self) -> None:
            self._lock = threading.Lock()

        def status(self, *, verbose: bool = False) -> dict:
            from citavi_bridge_mcp.provenance import compact_code
            from citavi_bridge_mcp.toolsets import parse_toolsets

            code_full = loaded_code()
            code_out = code_full if verbose else compact_code(code_full)
            try:
                cur = manager.sync_machine_from_disk()
            except BridgeError as exc:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": exc.code,
                        "setup_mode": False,
                        "session": manager.current_session_id(),
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": hint_for_code(exc.code) or "machine.json fehlt oder ist ungueltig.",
                        "adapter_code": code_out,
                    },
                    "data": {},
                }
            try:
                if isinstance(toolsets, str):
                    active_ts = list(parse_toolsets(toolsets))
                elif toolsets is None:
                    active_ts = list(parse_toolsets(None))
                else:
                    active_ts = list(parse_toolsets(",".join(toolsets)))
            except BridgeError:
                active_ts = ["invalid"]
            runtime_write_auth, runtime_write_mode = _current_write_state()
            configured_mode = cur.get("write_mode", "readonly")
            reload_needed = _compute_reload_required(cur)
            macro_path = str(connection / "Citavi-Verbinden.cs") if (connection / "Citavi-Verbinden.cs").is_file() else None
            ctrl = {
                "outcome": "success",
                "setup_mode": False,
                "setup_state": "ready",
                "session": manager.current_session_id(),
                "adapter_read_only": not runtime_write_auth,
                "remoteVerified": False,
                "configured_toolsets": active_ts,
                "reload_required": reload_needed,
                "adapter_code": code_out,
            }
            if runtime_write_auth:
                ctrl["write_mode"] = runtime_write_mode
            if reload_needed:
                ctrl["hint"] = (
                    "Die gespeicherte Konfiguration weicht vom Schreibmodus des laufenden Servers ab. "
                    "Bitte die Erweiterung einmal neu laden, damit die Werkzeugliste aktualisiert wird."
                )
            return {
                "control": ctrl,
                "data": {
                    "connection_dir": str(connection),
                    "kit_id": identity,
                    "macro_path": macro_path,
                    "project_name": cur.get("project_name"),
                    "cloud_id": cur.get("cloud_id"),
                    "project_type": cur["project_type"],
                    "write_mode": configured_mode,
                    "active_server_write_mode": runtime_write_mode if runtime_write_auth else "readonly",
                    "supported_write_modes": ["readonly", "CloudTestWrites", "CloudOriginalWrites", "LocalReadOnly", "LocalWrites"],
                },
            }

        def rebind(
            self,
            *,
            cloud_id: str,
            project_name: str,
            write_mode: str | None = None,
            confirm_original_writes: bool = False,
        ) -> dict:
            import setup as setup_mod
            from citavi_bridge_mcp.provenance import compact_code

            code_compact = compact_code(loaded_code())
            with self._lock:
                try:
                    parsed_cloud_id = extract_cloud_id(cloud_id)
                except BridgeError:
                    runtime_write_auth, runtime_write_mode = _current_write_state()
                    ctrl = {
                        "outcome": "rejected-before-publication",
                        "code": "invalid-cloud-id",
                        "setup_mode": False,
                        "session": manager.current_session_id(),
                        "adapter_read_only": not runtime_write_auth,
                        "remoteVerified": False,
                        "hint": (
                            "Die angegebene Citavi-Cloud-ID ist ungueltig. Bitte die exakte Cloud-ID "
                            "(31 bis 61 Kleinbuchstaben/Ziffern) oder die Citavi-Web-URL angeben."
                        ),
                        "adapter_code": code_compact,
                    }
                    if runtime_write_auth:
                        ctrl["write_mode"] = runtime_write_mode
                    return {"control": ctrl, "data": {}}
                try:
                    res = setup_mod.rebind(
                        connection,
                        parsed_cloud_id,
                        project_name,
                        write_mode=write_mode,
                        confirm_original_writes=confirm_original_writes,
                        root=root,
                        probe=probe,
                        sync_envs=False,
                    )
                except (BridgeError, ValueError, OSError) as exc:
                    err_code = exc.code if isinstance(exc, BridgeError) else "setup-rebind-failed"
                    err_hint = (
                        (exc.details.get("hint") if isinstance(exc, BridgeError) else None)
                        or hint_for_code(err_code)
                        or "Neubindung vor dem Schreiben abgebrochen; bitte Eingaben und offenen Brueckenzustand pruefen."
                    )
                    runtime_write_auth, runtime_write_mode = _current_write_state()
                    ctrl = {
                        "outcome": "rejected-before-publication",
                        "code": err_code,
                        "setup_mode": False,
                        "session": manager.current_session_id(),
                        "adapter_read_only": not runtime_write_auth,
                        "remoteVerified": False,
                        "hint": err_hint,
                        "adapter_code": code_compact,
                    }
                    if runtime_write_auth:
                        ctrl["write_mode"] = runtime_write_mode
                    return {"control": ctrl, "data": {"error_detail": str(exc)}}
                new_machine = res["machine"]
                manager.reload_machine(new_machine)
                runtime_write_auth, runtime_write_mode = _current_write_state()
                configured_mode = new_machine.get("write_mode", "readonly")
                reload_needed = _compute_reload_required(new_machine)
                macro_path = str(connection / "Citavi-Verbinden.cs")
                next_steps = [
                    "1. Oeffne das neu gebundene Projekt in Citavi 7.",
                    *launch_steps(connection, new_machine.get("write_mode", "readonly")),
                    "4. Rufe danach 'bridge_status' auf – ohne neuen Ordner und ohne Neuladen der Erweiterung.",
                ]
                if reload_needed:
                    next_steps.append(
                        "5. Wegen Wechsel zwischen Lesemodus und Schreibmodus die Erweiterung einmal neu laden, "
                        "damit sich die Werkzeugliste aktualisiert."
                    )
                fixed_hint = (
                    "Projektbindung aktualisiert. " + START_HINT
                    + (
                        " Hinweis: Wegen Wechsel zwischen Lesemodus und Schreibmodus die Erweiterung einmal neu laden."
                        if reload_needed
                        else ""
                    )
                )
                ctrl = {
                    "outcome": "success",
                    "setup_mode": False,
                    "setup_state": "ready",
                    "session": None,
                    "adapter_read_only": not runtime_write_auth,
                    "remoteVerified": False,
                    "reload_required": reload_needed,
                    "hint": fixed_hint,
                    "adapter_code": code_compact,
                }
                if runtime_write_auth:
                    ctrl["write_mode"] = runtime_write_mode
                return {
                    "control": ctrl,
                    "data": {
                        "connection_dir": str(connection),
                        "kit_id": identity,
                        "macro_path": macro_path,
                        "project_name": new_machine["project_name"],
                        "cloud_id": new_machine["cloud_id"],
                        "normalized_cloud_id": res["normalized_cloud_id"],
                        "input_was_normalized": cloud_id.strip() != res["normalized_cloud_id"],
                        "write_mode": configured_mode,
                        "active_server_write_mode": runtime_write_mode if runtime_write_auth else "readonly",
                        "previous_binding": res["previous_binding"],
                        "backup_machine_path": res["backup_machine_path"],
                        "next_steps": next_steps,
                    },
                }

    server = create_server(
        manager.acquire,
        session_getter=manager.current_session_id,
        toolsets=toolsets,
        pdf_bridge_root=connection / "bridge-data",
        index_path=index_dir / "citavi-index.sqlite3",
        index_allowed_roots=(connection,),
        index_project_matcher=manager.match_snapshot_project,
        index_publish_lock_path=exact_canonical_child(connection, "setup.lock"),
        index_publish_recheck=manager.match_snapshot_project_under_setup_lock,
        write_mode=effective_write_mode,
        write_provider=write_provider,
        write_state_getter=_current_write_state,
        setup_controller=_OperationalSetupController(),
        job_audit=record,
    )
    client_recorded = False

    async def audit(ctx, call_next):
        nonlocal client_recorded
        cur = manager.bound_config.session if manager.bound_config is not None else None
        if ctx.method == "initialize":
            raw = ctx.params if isinstance(ctx.params, dict) else {}
            client = raw.get("clientInfo", {})
            record("initialize", session=cur, data={"self_reported_client": client if isinstance(client, dict) else {}})
        tool = None
        if ctx.method == "tools/call" and isinstance(ctx.params, dict):
            tool = ctx.params.get("name")
            arguments = ctx.params.get("arguments")
            record("tool-start", session=cur, tool=tool, argument_keys=sorted(arguments) if isinstance(arguments, dict) else [])
        try:
            reply = await call_next(ctx)
        except Exception:
            if tool:
                record("tool-exception", session=cur, tool=tool)
            raise
        # The SDK's default discover/adopt mode need not send initialize.
        # Observe its public connection metadata as well as legacy handshakes.
        params = ctx.session.client_params
        if not client_recorded and params is not None:
            record("client-observed", session=cur, data={"self_reported_client": params.client_info.model_dump(by_alias=True, exclude_none=True)})
            client_recorded = True
        if tool:
            body = reply if isinstance(reply, dict) else reply.model_dump(by_alias=True)
            payload = body.get("structuredContent") or {}
            control = payload.get("control", {}) if isinstance(payload, dict) else {}
            record("tool-result", session=control.get("session"), tool=tool, isError=body.get("isError", False),
                   outcome=control.get("outcome"), code=control.get("code"),
                   session_changed=control.get("session_changed", False),
                   previous_session=control.get("previous_session"),
                   request_id=control.get("request_id"), attempt_id=control.get("attempt_id"))
        return reply

    server.middleware.insert(0, audit)
    return server


def resolve_startup_with_sha(connection_dir, *, root=ROOT, allow_setup: bool = False):
    """Resolve startup mode returning atomic (mode, connection, identity, machine, machine_sha).

    Never enters setup mode on tampered/corrupt machine.json, LocalTest, or interrupted setup transactions.
    """
    connection = absolute(str(connection_dir))
    identity = kit_identity(root)
    try:
        machine, machine_sha = machine_settings_with_sha(connection, identity)
        return "ready", connection, identity, machine, machine_sha
    except FileNotFoundError:
        if allow_setup and not (connection / "machine.json").exists() and not (connection / "setup-transaction.json").exists():
            return "needs_initialization", connection, identity, None, None
        raise
    except BridgeError as exc:
        if (
            allow_setup
            and exc.code == "machine-settings-mismatch"
            and exc.details.get("stale_side") == "machine.json"
            and isinstance(exc.details.get("stale_machine"), dict)
        ):
            return "update_required", connection, identity, exc.details["stale_machine"], None
        raise


def resolve_startup(connection_dir, *, root=ROOT, allow_setup: bool = False):
    """Resolve startup mode: 'ready', or (only when allow_setup=True) 'needs_initialization' / 'update_required'."""
    mode, connection, identity, machine, _sha = resolve_startup_with_sha(
        connection_dir, root=root, allow_setup=allow_setup,
    )
    return mode, connection, identity, machine


def _stamp_desktop_python_kit_id(connection: Path, identity: str) -> None:
    """Record verified kit_id in Desktop-Python so desktop/launch.cjs can start Python directly (<0.3s)."""
    try:
        desktop_env = (connection / "Desktop-Python").resolve()
        if desktop_env.is_dir() and Path(sys.executable).resolve().is_relative_to(desktop_env):
            stamp = desktop_env / ".citavi-kit-id"
            if not stamp.is_file() or stamp.read_text(encoding="ascii").strip() != identity:
                stamp.write_text(identity + "\n", encoding="ascii")
    except OSError:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection-dir", required=True, type=Path)
    parser.add_argument("--allow-setup", action="store_true", help="Enter guided setup mode when connection folder is uninitialized or needs a kit update")
    args = parser.parse_args()
    allow_setup = bool(args.allow_setup or os.environ.get("CITAVI_MCP_ALLOW_SETUP") == "1")
    try:
        mode, connection, identity, machine, machine_sha = resolve_startup_with_sha(args.connection_dir, allow_setup=allow_setup)
    except (BridgeError, OSError, ValueError, KeyError, TypeError) as exc:
        code = exc.code if isinstance(exc, BridgeError) else "connection-startup-failed"
        hint = exc.details.get("hint") if isinstance(exc, BridgeError) else None
        detail = hint or (
            "Kit-Integritaet oder machine.json im Verbindungsordner pruefen "
            "(ggf. 'setup.py update --connection-dir <Verbindungsordner>' ausfuehren)."
        )
        print(f"Citavi MCP-Start abgebrochen ({code}): {detail}", file=sys.stderr)
        return 2
    _stamp_desktop_python_kit_id(connection, identity)
    try:
        from citavi_bridge_mcp.server import run_stdio_handshake
        if mode == "ready":
            run_stdio_handshake(build_server(connection, identity, machine, machine_sha=machine_sha))
        else:
            from citavi_bridge_mcp.guided_setup import build_setup_server
            run_stdio_handshake(
                build_setup_server(
                    connection,
                    identity,
                    root=ROOT,
                    initial_state=mode,
                    existing_machine=machine,
                )
            )
        return 0
    except (BridgeError, OSError, ValueError, KeyError, TypeError) as exc:
        code = exc.code if isinstance(exc, BridgeError) else "connection-runtime-failed"
        print(f"Citavi MCP beendet ({code}).", file=sys.stderr)
        return 2


if __name__=="__main__":raise SystemExit(main())
