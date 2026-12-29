"""Guided interactive setup MCP mode for Claude Desktop (.mcpb) first-run and upgrades.

Activated ONLY when the Desktop launcher sets CITAVI_MCP_ALLOW_SETUP=1 (or --allow-setup)
and the chosen connection directory either has no machine.json yet ('needs_initialization')
or has a valid machine.json from an older kit_id ('update_required').

This module holds the steps only. host_adapter registers the tools, once and for every state, and switches to
operation in the same process (1.4.1).

Preserves every Citavi safety boundary:
- Never reads Citavi profiles, tokens, or auto-discovers projects.
- Never retargets an existing project binding.
- Never enables LocalTest or silent writes.
- Creates Citavi-Verbinden.cs, machine.json, and Python-Umgebung directly in place inside
  the chosen connection folder so the user never has to copy files manually.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import threading


from .hints import ENVIRONMENT_CHANGED_STEP, launch_steps, setup_error_hint
from .process_check import session_state
from .provenance import compact_code, loaded_code
from .safety import (
    BridgeError,
    exact_canonical_child,
    extract_cloud_id,
    read_bytes,
    strip_bidi_controls,
    validate_bridge_manifest_element,
    xml,
)
from .setup_tx import ENV_NAMES, TX_FILE, read_transaction_locked

_DOWNLOAD_NOTICE = (
    "Kündige setup_initialize und setup_update vorher an: Es werden Python und weitere Bausteine aus dem Internet geladen. "
    "Das kann beim ersten Mal einige Minuten dauern, ohne dass ein Fortschritt sichtbar ist. Claude Desktop so lange offen lassen. "
)
SETUP_INSTRUCTIONS = (
    "Die Verbindung ist noch nicht eingerichtet oder nicht auf dem Stand der Erweiterung. Bis dahin antworten die "
    "Betriebswerkzeuge setup-required. Rufe zuerst setup_status auf und führe die Person Schritt für Schritt durch die "
    "Einrichtung (setup_initialize) bzw. Aktualisierung (setup_update). Die Person muss keine Dateien kopieren und keine "
    "Konsole öffnen. Zeige danach nur den passenden Startweg aus next_steps für Add-on, Makro-ZIP oder Agenteninstallation. "
    "Frage bei unklarer Installationsart nach. Alle Werkzeuge sind danach im selben Chat benutzbar. "
    + _DOWNLOAD_NOTICE
)
_TOOLSETS_HINT = (
    "Ein leeres Feld «Werkzeuggruppen (optional)» aktiviert nur die Grundwerkzeuge (core). Für Suche und Prüflisten "
    "(list_references_full und check_project) search,analysis in den Einstellungen der Erweiterung eintragen. Die laufende "
    "Erweiterung liest dieses Feld nicht neu. Nach einer Änderung daran muss sie neu starten."
)


def _check_open_bridge_binding_conflict(
    connection: Path,
    *,
    requested_cloud_id: str,
    requested_project_name: str,
    probe=None,
) -> dict | None:
    """Optional pre-check: if a live bridge session is open or session evidence is unverifiable, fail closed before writing."""
    try:
        bridge_root = exact_canonical_child(connection, "bridge-data")
    except BridgeError:
        return {
            "code": "bridge-session-state-unverifiable",
            "hint": "Der Ordner bridge-data konnte nicht kanonisch geprueft werden; Einrichtung vor dem Schreiben abgebrochen.",
        }
    if not bridge_root.exists():
        return None
    if not bridge_root.is_dir():
        return {
            "code": "bridge-session-state-unverifiable",
            "hint": "Unerwarteter bridge-data-Eintrag im Verbindungsordner; Einrichtung vor dem Schreiben abgebrochen.",
        }

    candidates: list[Path] = []
    session_xml = bridge_root / "testproject-session.xml"
    if session_xml.exists() or session_xml.is_symlink():
        candidates.append(session_xml)
    for manifest in bridge_root.glob("*/manifest.xml"):
        candidates.append(manifest)

    for cand in candidates:
        try:
            rel_parts = cand.relative_to(bridge_root).parts
            verified = exact_canonical_child(connection, "bridge-data", *rel_parts, must_exist=True)
            m = xml(read_bytes(verified, 64 * 1024))
        except (BridgeError, OSError, ValueError):
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": (
                    "Eine vorhandene Bruecken-Sitzungsdatei konnte nicht verifiziert werden. "
                    "Bitte das Brueckenfenster schliessen und den Verbindungsordner pruefen."
                ),
            }
        try:
            validate_bridge_manifest_element(m, rel_parts=rel_parts, bridge_root=bridge_root)
        except BridgeError:
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": (
                    "Eine vorhandene Bruecken-Sitzungsdatei ist unvollstaendig oder beschaedigt. "
                    "Bitte das Brueckenfenster schliessen und den Verbindungsordner pruefen."
                ),
            }
        st = session_state(m, probe=probe)
        if st == "unknown":
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": (
                    "Der Prozesszustand einer offenen Brueckensitzung konnte nicht sicher geprueft werden. "
                    "Bitte das alte Brueckenfenster schliessen und erneut versuchen."
                ),
            }
        if st != "open":
            continue
        if m.get("projectType") != "DesktopCloud":
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": "Eine andere offene Brueckensitzung ist aktiv; bitte zuerst schliessen.",
            }
        raw_path = m.get("projectPath", "")
        if not raw_path.startswith("cloud:"):
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": "Die offene Brueckensitzung meldet keine gueltige Cloud-ID; bitte zuerst schliessen.",
            }
        try:
            obs_cloud_id = extract_cloud_id(raw_path)
        except BridgeError:
            return {
                "code": "bridge-session-state-unverifiable",
                "hint": "Die offene Brueckensitzung meldet eine ungueltige Cloud-ID; bitte zuerst schliessen.",
            }
        obs_name = m.get("projectName", "")
        if obs_cloud_id != requested_cloud_id:
            return {
                "code": "project-cloud-id-mismatch",
                "configured_cloud_id": requested_cloud_id,
                "observed_cloud_id": obs_cloud_id,
                "configured_project_name": requested_project_name,
                "observed_project_name": obs_name,
                "hint": (
                    f"Offene Brueckensitzung meldet Cloud-ID '{obs_cloud_id}', eingegeben wurde aber "
                    f"'{requested_cloud_id}'. Einrichtung vor dem Schreiben abgebrochen; bitte die richtige Cloud-ID verwenden."
                ),
            }
        if obs_name and obs_name != requested_project_name:
            return {
                "code": "project-name-mismatch",
                "configured_cloud_id": requested_cloud_id,
                "observed_cloud_id": obs_cloud_id,
                "configured_project_name": requested_project_name,
                "observed_project_name": obs_name,
                "hint": (
                    "Der eingegebene Projektname stimmt nicht mit der aktuell offenen Brueckensitzung ueberein. "
                    "Einrichtung vor dem Schreiben abgebrochen; bitte den exakten Projektnamen pruefen."
                ),
            }
    return None


def _running_inside_env(connection: Path, env_name: str) -> bool:
    try:
        return Path(sys.executable).resolve().is_relative_to((connection / env_name).resolve())
    except OSError:
        return False


def _target_env_names_for_sync(connection: Path) -> tuple[str, ...]:
    """Never rename/replace the currently executing Python environment on Windows."""
    return tuple(name for name in ENV_NAMES if not _running_inside_env(connection, name))


def _resolve_uv_executable(uv_executable: Path | None) -> Path | None:
    if uv_executable is not None and uv_executable.is_file():
        return uv_executable.resolve()
    env_uv = os.environ.get("CITAVI_UV_EXECUTABLE", "").strip()
    if env_uv:
        p = Path(env_uv)
        if p.is_file():
            return p.resolve()
    return None


def connection_version(connection, machine):
    """Diagnostic only. Older kits recorded their version in the generated macro."""
    old = machine.get("kit_version")
    if isinstance(old, str) and re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", old):
        return old
    try:
        path = exact_canonical_child(connection, "Citavi-Verbinden.cs", must_exist=True)
        with path.open("rb") as stream:
            header = stream.read(16384)
        value = re.search(rb'public const string BridgeVersion = "([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})";', header)
        if value:
            return value[1].decode("ascii")
    except (OSError, BridgeError):
        pass
    return "unbekannt"


def build_setup_server(
    connection: Path,
    identity: str,
    *,
    root: Path,
    initial_state: str,
    existing_machine: dict | None = None,
    uv_executable: Path | None = None,
    sync_envs: bool = True,
    probe=None,
):
    """The server for a folder that still needs set-up or an update. It is the operating server, not yet switched."""
    import host_adapter

    return host_adapter.build_server(
        connection, identity, existing_machine, root=root, probe=probe, initial_state=initial_state,
        uv_executable=uv_executable, sync_envs=sync_envs)


class GuidedSetup:
    """initialize, update and rebind for a folder that is not in operation yet.

    The caller sets state["state"] and state["machine"] from the folder before every step, because another chat window
    can have changed it.
    """

    def __init__(self, connection: Path, identity: str, *, root: Path, existing_machine: dict | None = None,
                 uv_executable: Path | None = None, sync_envs: bool = True, probe=None,
                 configured_toolsets: tuple[str, ...] = ("core",)):
        steps = _guided_steps(connection, identity, root=root, existing_machine=existing_machine,
                              uv_executable=uv_executable, sync_envs=sync_envs, probe=probe,
                              configured_toolsets=configured_toolsets)
        self.state, self.status, self.initialize, self.update, self.rebind, self.checklist = steps


def _guided_steps(connection, identity, *, root, existing_machine, uv_executable, sync_envs, probe, configured_toolsets):
    code = loaded_code()
    code_compact = compact_code(code)
    lock = threading.Lock()
    state_box: dict = {
        "state": "needs_initialization",  # "needs_initialization" | "update_required" | "ready"
        "machine": existing_machine,
        "macro_path": str(connection / "Citavi-Verbinden.cs") if (connection / "Citavi-Verbinden.cs").is_file() else None,
        "read_test": False,
        "citavi_will_ask": False,
        "next_steps": None,
    }

    def checklist(ready: bool) -> list[dict]:
        read_ok = state_box["read_test"] and ready
        return [
            {"step": "Citavi-Projekt gefunden", "done": read_ok,
             "action": "" if read_ok else "Öffne das Projekt und wähle Extras → Citavi Bridge verbinden…."},
            {"step": "Python-Umgebung bereit", "done": ready,
             "action": "" if ready else "Lass die KI die Einrichtung oder das Update abschliessen."},
            {"step": "Claude oder KI-Client verbunden", "done": True, "action": ""},
            {"step": "Erster Lesetest bestanden", "done": read_ok,
             "action": "" if read_ok else "Rufe bridge_status bei geöffnetem Brückenfenster auf."},
        ]

    def _status_payload(*, verbose: bool = False) -> dict:
        cur_state = state_box["state"]
        machine = state_box["machine"]
        uv_path = _resolve_uv_executable(uv_executable)
        bridge_len = len(str(connection / "bridge-data").encode("utf-16-le")) // 2
        path_ok = bridge_len <= 130

        if cur_state == "needs_initialization":
            if not path_ok:
                next_steps = [
                    f"Der gewaehlte Verbindungsordner ist zu lang (bridge-data hat {bridge_len} Zeichen, maximal 130).",
                    "Bitte in den Claude-Desktop-Erweiterungseinstellungen einen kuerzeren Ordner waehlen (z. B. C:\\CitaviPrivat) und die Erweiterung neu starten.",
                ]
            else:
                next_steps = [
                    "1. Bei Citavi-Projekt.xml im Verbindungsordner nur setup_initialize(use_selection=true) aufrufen. Sonst frage den Nutzer nach dem exakten Projektnamen in Citavi 7 (fuer den sicheren Testschreibmodus 'CloudTestWrites' muss der Name mit 'CitaviBridgeTest-' beginnen).",
                    "2. Lokal: project_path der .ctv6 und LocalReadOnly verwenden. Cloud: Frage nach der exakten Citavi-Cloud-ID (oder der Citavi-Web-URL des Projekts; zu finden in Citavi Web in der Adresszeile oder in Citavi 7 unter Datei -> Projekteigenschaften).",
                    "3. Schreiben lokal nur mit LocalWrites (experimentell, nur mit einer Kopie des Projekts) und confirm_local_writes=true. In der Cloud: 'readonly' (Standard, rein lesend - empfohlen fuer den Start), 'CloudTestWrites' (2-Schritt-Schreiben am Testprojekt) oder 'CloudOriginalWrites' (erst nach bestandener Testabnahme und nur mit confirm_original_writes=true).",
                    "4. " + _DOWNLOAD_NOTICE + "Rufe dann 'setup_initialize' auf. Es muessen keine Dateien manuell kopiert werden.",
                ]
        elif cur_state == "update_required":
            from . import __version__
            old = connection_version(connection, machine)
            next_steps = [
                f"Verbindung {old}, Erweiterung {__version__}. Die Citavi-Erweiterung wurde aktualisiert (Projekt '{machine['project_name']}', Modus '{machine.get('write_mode', 'readonly')}').",
                "1. Schliesse Citavi und aktualisiere das Add-on mit Installieren.ps1 aus dem passenden Add-on-ZIP.",
                "2. " + _DOWNLOAD_NOTICE + "Rufe dann 'setup_update' auf. Projektbindung bleibt unveraendert, Makro und Python-Umgebung werden automatisch aktualisiert.",
            ]
        else:
            proj = machine["project_name"] if isinstance(machine, dict) else ""
            mode = machine.get("write_mode", "readonly") if isinstance(machine, dict) else "readonly"
            next_steps = [
                f"1. Öffne in Citavi 7 das Projekt „{proj}“.",
                *launch_steps(connection, mode),
                *([ENVIRONMENT_CHANGED_STEP] if state_box["citavi_will_ask"] else []),
                "4. Rufe danach 'bridge_status' auf. Alle Werkzeuge sind in diesem Chat schon benutzbar.",
                "5. " + _TOOLSETS_HINT,
            ]

        return {
            "control": {
                "outcome": "success",
                "setup_mode": cur_state != "ready",
                "setup_state": cur_state,
                "adapter_read_only": True,
                "remoteVerified": False,
                "path_length_ok": path_ok,
                "uv_detected": uv_path is not None,
                "configured_toolsets": list(configured_toolsets),
                "reload_required": cur_state == "needs_initialization" and not path_ok,  # a new folder setting
                "adapter_code": code if verbose else code_compact,
            },
            "data": {
                "connection_dir": str(connection),
                "kit_id": identity,
                "macro_path": state_box["macro_path"],
                "project_name": machine.get("project_name") if isinstance(machine, dict) else None,
                "cloud_id": machine.get("cloud_id") if isinstance(machine, dict) else None,
                "write_mode": machine.get("write_mode", "readonly") if isinstance(machine, dict) else None,
                "supported_write_modes": ["readonly", "CloudTestWrites", "CloudOriginalWrites", "LocalReadOnly", "LocalWrites"],
                "next_steps": next_steps,
            },
        }

    def _run_initialize(cloud_id: str, project_name: str, write_mode: str, project_path: str = "", confirm_local_writes: bool = False,
                        confirm_original_writes: bool = False) -> dict:
        import setup as setup_mod

        with lock:
            if (connection / "machine.json").exists():
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "already-initialized",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": (
                            "Dieser Verbindungsordner ist bereits an ein Projekt gebunden. "
                            "Fuer eine gezielte Korrektur von project_name, cloud_id oder write_mode bitte 'setup_rebind' nutzen "
                            "(oder bei Kit-Update 'setup_update')."
                        ),
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            local = write_mode in setup_mod.LOCAL_MODES
            if (local and (cloud_id or not project_path)) or (not local and project_path) or (
                    write_mode == "LocalWrites" and confirm_local_writes is not True):
                return {"control": {"outcome": "rejected-before-publication", "code": "invalid-local-project",
                        "hint": "Lokal nur project_path (.ctv6) angeben. Schreiben erfordert confirm_local_writes=true."}, "data": {}}
            try:
                parsed_cloud_id = project_path if local else extract_cloud_id(cloud_id)
            except BridgeError:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "invalid-cloud-id",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": (
                            "Die angegebene Citavi-Cloud-ID ist ungueltig. Bitte die exakte Cloud-ID "
                            "(31 bis 61 Kleinbuchstaben/Ziffern, beginnend mit Buchstabe) oder die Citavi-Web-URL angeben."
                        ),
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            try:
                cleaned_project_name = strip_bidi_controls(project_name)
            except BridgeError:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "setup-initialize-failed",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Projektname enthaelt eingebettete Unicode-Steuerzeichen; bitte bereinigt eingeben.",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            if not cleaned_project_name or len(cleaned_project_name) > 512:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "setup-initialize-failed",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Bitte den exakten Projektnamen aus Citavi 7 angeben (maximal 512 Zeichen).",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            conflict = None if local else _check_open_bridge_binding_conflict(
                connection,
                requested_cloud_id=parsed_cloud_id,
                requested_project_name=cleaned_project_name,
                probe=probe,
            )
            if conflict is not None:
                obs_name = conflict.pop("observed_project_name", "")
                conflict_data: dict = {"normalized_cloud_id": parsed_cloud_id}
                if "configured_cloud_id" in conflict:
                    conflict_data["configured_cloud_id"] = conflict["configured_cloud_id"]
                if "observed_cloud_id" in conflict:
                    conflict_data["observed_cloud_id"] = conflict["observed_cloud_id"]
                if obs_name:
                    conflict_data["observed_project_name"] = obs_name
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        **conflict,
                        "adapter_code": code_compact,
                    },
                    "data": conflict_data,
                }
            if write_mode not in setup_mod.SUPPORTED_SETUP_WRITE_MODES:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "unsupported-write-mode",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Zulaessig sind readonly, CloudTestWrites, CloudOriginalWrites, LocalReadOnly und LocalWrites.",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            if write_mode == "CloudOriginalWrites" and confirm_original_writes is not True:
                from .hints import hint_for_code
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "original-writes-confirmation-required",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": hint_for_code("original-writes-confirmation-required"),
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            uv_path = _resolve_uv_executable(uv_executable)
            if sync_envs and uv_path is None:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "uv-not-found",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Das Hilfsprogramm uv fehlt. Es wurde nichts geändert. Führe in Windows PowerShell "
                                "«winget install --id astral-sh.uv -e» aus und schalte die Erweiterung danach aus und wieder ein.",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }

            effective_uv = uv_path or Path(sys.executable).resolve()
            env_names = _target_env_names_for_sync(connection)
            do_sync = bool(sync_envs and env_names)

            try:
                if do_sync:
                    try:
                        machine = setup_mod.initialize(
                            connection,
                            parsed_cloud_id,
                            cleaned_project_name,
                            effective_uv,
                            root=root,
                            probe=probe,
                            sync_envs=True,
                            offline=True,
                            write_mode=write_mode, confirm_local_writes=confirm_local_writes,
                            confirm_original_writes=confirm_original_writes,
                            env_names=env_names,
                        )
                    except ValueError as exc:
                        # Only fall back to online sync if the local uv cache was missing wheels.
                        if "uv sync failed" not in str(exc):
                            raise
                        machine = setup_mod.initialize(
                            connection,
                            parsed_cloud_id,
                            cleaned_project_name,
                            effective_uv,
                            root=root,
                            probe=probe,
                            sync_envs=True,
                            offline=False,
                            write_mode=write_mode, confirm_local_writes=confirm_local_writes,
                            confirm_original_writes=confirm_original_writes,
                            env_names=env_names,
                        )
                else:
                    machine = setup_mod.initialize(
                        connection,
                        parsed_cloud_id,
                        cleaned_project_name,
                        effective_uv,
                        root=root,
                        probe=probe,
                        sync_envs=False,
                        write_mode=write_mode, confirm_local_writes=confirm_local_writes,
                            confirm_original_writes=confirm_original_writes,
                    )
            except (BridgeError, ValueError, OSError) as exc:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": exc.code if isinstance(exc, BridgeError) else "setup-initialize-failed",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": setup_error_hint(exc),
                        "adapter_code": code_compact,
                    },
                    "data": {"error_detail": str(exc)},
                }

            state_box["read_test"] = False
            state_box["state"] = "ready"
            state_box["machine"] = machine
            state_box["macro_path"] = str(connection / "Citavi-Verbinden.cs")
            payload = _status_payload()
            if local:
                return payload
            payload["data"]["normalized_cloud_id"] = parsed_cloud_id
            payload["data"]["input_was_normalized"] = cloud_id.strip() != parsed_cloud_id
            return payload

    def _run_update() -> dict:
        import setup as setup_mod

        with lock:
            if state_box["state"] != "update_required":  # the caller checked the folder just before
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "setup-update-not-required",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Kein ausstehendes Kit-Update erkannt. Bitte zuerst 'setup_status' pruefen.",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            uv_path = _resolve_uv_executable(uv_executable)
            env_names = _target_env_names_for_sync(connection)
            do_sync = bool(sync_envs and env_names)
            try:
                if do_sync:
                    try:
                        res = setup_mod.update(
                            connection,
                            root=root,
                            uv=uv_path,
                            probe=probe,
                            only_if_stale=True,
                            sync_envs=True,
                            offline=True,
                            env_names=env_names,
                        )
                    except ValueError as exc:
                        if "uv sync failed" not in str(exc):
                            raise
                        res = setup_mod.update(
                            connection,
                            root=root,
                            uv=uv_path,
                            probe=probe,
                            only_if_stale=True,
                            sync_envs=True,
                            offline=False,
                            env_names=env_names,
                        )
                else:
                    res = setup_mod.update(
                        connection,
                        root=root,
                        uv=uv_path,
                        probe=probe,
                        only_if_stale=True,
                        sync_envs=False,
                    )
            except (BridgeError, ValueError, OSError) as exc:
                if isinstance(exc, BridgeError) and exc.code == "client-lock-unavailable":
                    return {"control": {"outcome": "rejected-before-publication", "code": "setup-busy", "setup_mode": True,
                                        "adapter_read_only": True, "remoteVerified": False, "adapter_code": code_compact,
                                        "hint": "Ein anderes Chatfenster aktualisiert die Verbindung gerade. Warte, bis es "
                                                "fertig ist, und rufe dann setup_status auf."}, "data": {}}
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": exc.code if isinstance(exc, BridgeError) else "setup-update-failed",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": setup_error_hint(exc),
                        "adapter_code": code_compact,
                    },
                    "data": {"error_detail": str(exc)},
                }

            state_box["read_test"] = False
            state_box["state"] = "ready"
            state_box["machine"] = res["machine"]
            state_box["citavi_will_ask"] = res.get("citavi_will_ask", False)
            state_box["macro_path"] = str(connection / "Citavi-Verbinden.cs")
            payload = _status_payload()
            if res.get("unchanged"):
                payload["control"].update(
                    code="setup-update-not-required",
                    hint="Die Verbindung ist bereits auf dem Stand der Erweiterung. Es wurde nichts geändert.")
            if res.get("cleanup_pending"):
                payload["control"]["cleanup_pending"] = res["cleanup_pending"]
            return payload

    def _run_rebind(
        cloud_id: str,
        project_name: str,
        write_mode: str | None = None,
        confirm_original_writes: bool = False,
    ) -> dict:
        import setup as setup_mod

        with lock:
            if not (connection / "machine.json").is_file():
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "not-initialized",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": "Noch keine machine.json vorhanden. Fuer die Ersteinrichtung bitte 'setup_initialize' nutzen.",
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            try:
                parsed_cloud_id = extract_cloud_id(cloud_id)
            except BridgeError:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "invalid-cloud-id",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": (
                            "Die angegebene Citavi-Cloud-ID ist ungueltig. Bitte die exakte Cloud-ID "
                            "(31 bis 61 Kleinbuchstaben/Ziffern, beginnend mit Buchstabe) oder die Citavi-Web-URL angeben."
                        ),
                        "adapter_code": code_compact,
                    },
                    "data": {},
                }
            uv_path = _resolve_uv_executable(uv_executable)
            env_names = _target_env_names_for_sync(connection)
            needs_env_sync = state_box["state"] == "update_required"
            do_sync = bool(sync_envs and needs_env_sync and env_names)
            try:
                if do_sync:
                    try:
                        res = setup_mod.rebind(
                            connection,
                            parsed_cloud_id,
                            project_name,
                            write_mode=write_mode,
                            confirm_original_writes=confirm_original_writes,
                            root=root,
                            uv=uv_path,
                            probe=probe,
                            sync_envs=True,
                            offline=True,
                            env_names=env_names,
                        )
                    except ValueError as exc:
                        if "uv sync failed" not in str(exc):
                            raise
                        res = setup_mod.rebind(
                            connection,
                            parsed_cloud_id,
                            project_name,
                            write_mode=write_mode,
                            confirm_original_writes=confirm_original_writes,
                            root=root,
                            uv=uv_path,
                            probe=probe,
                            sync_envs=True,
                            offline=False,
                            env_names=env_names,
                        )
                else:
                    res = setup_mod.rebind(
                        connection,
                        parsed_cloud_id,
                        project_name,
                        write_mode=write_mode,
                        confirm_original_writes=confirm_original_writes,
                        root=root,
                        uv=uv_path,
                        probe=probe,
                        sync_envs=False,
                    )
            except (BridgeError, ValueError, OSError) as exc:
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": exc.code if isinstance(exc, BridgeError) else "setup-rebind-failed",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": setup_error_hint(exc),
                        "adapter_code": code_compact,
                    },
                    "data": {"error_detail": str(exc)},
                }

            state_box["read_test"] = False
            state_box["state"] = "ready"
            state_box["machine"] = res["machine"]
            state_box["citavi_will_ask"] = res.get("citavi_will_ask", False)
            state_box["macro_path"] = str(connection / "Citavi-Verbinden.cs")
            payload = _status_payload()
            payload["data"]["normalized_cloud_id"] = parsed_cloud_id
            payload["data"]["input_was_normalized"] = cloud_id.strip() != parsed_cloud_id
            payload["data"]["previous_binding"] = res["previous_binding"]
            payload["data"]["backup_machine_path"] = res["backup_machine_path"]
            if res.get("cleanup_pending"):
                payload["control"]["cleanup_pending"] = res["cleanup_pending"]
            return payload

    return state_box, _status_payload, _run_initialize, _run_update, _run_rebind, checklist
