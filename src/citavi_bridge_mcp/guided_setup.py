"""Guided interactive setup MCP mode for Claude Desktop (.mcpb) first-run and upgrades.

Activated ONLY when the Desktop launcher sets CITAVI_MCP_ALLOW_SETUP=1 (or --allow-setup)
and the chosen connection directory either has no machine.json yet ('needs_initialization')
or has a valid machine.json from an older kit_id ('update_required').

Preserves every Citavi safety boundary:
- Never reads Citavi profiles, tokens, or auto-discovers projects.
- Never retargets an existing project binding.
- Never enables LocalTest or silent writes.
- Creates Citavi-Verbinden.cs, machine.json, and Python-Umgebung directly in place inside
  the chosen connection folder so the user never has to copy files manually.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import threading

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import StrictBool, StrictStr

from .hints import ENVIRONMENT_CHANGED_STEP, PLAIN_LANGUAGE, launch_steps, setup_error_hint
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
from .toolsets import ENV_VAR_NAME, resolve_toolsets

_RELOAD_HINT = (
    "Falls im laufenden Chat Werkzeuge fehlen, lade die Werkzeugliste des Servers "
    "(z. B. remote-devices) ausdruecklich neu oder oeffne einen neuen Chat. "
    "setup_status und setup_rebind bleiben auch im Betriebsmodus verfuegbar."
)
_DOWNLOAD_NOTICE = (
    "Kündige setup_initialize und setup_update vorher an: Es werden Python und weitere Bausteine aus dem Internet geladen. "
    "Das kann beim ersten Mal einige Minuten dauern, ohne dass ein Fortschritt sichtbar ist. Claude Desktop so lange offen lassen. "
)
_TOOLSETS_HINT = (
    "Ein leeres Feld «Werkzeuggruppen (optional)» aktiviert nur die Grundwerkzeuge (core). "
    "Für Suche und Prüflisten (list_references_full und check_project) vor dem Neuladen "
    "search,analysis in den Einstellungen der Erweiterung eintragen."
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


def _result(payload: dict) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))],
        structured_content=payload,
        is_error=payload["control"]["outcome"] != "success",
    )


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
) -> MCPServer:
    """Create a guided German MCP setup server for first-time initialization or kit updates."""
    code = loaded_code()
    code_compact = compact_code(code)
    lock = threading.Lock()
    state_box: dict = {
        "state": initial_state,  # "needs_initialization" | "update_required" | "initialized_reload_recommended"
        "machine": existing_machine,
        "macro_path": str(connection / "Citavi-Verbinden.cs") if (connection / "Citavi-Verbinden.cs").is_file() else None,
    }

    state_box["read_test"] = False
    state_box["citavi_will_ask"] = False
    configured_toolsets, toolsets_warning = resolve_toolsets()
    if toolsets_warning:
        print("Citavi Bridge: " + toolsets_warning, file=sys.stderr)

    def show(payload):
        if toolsets_warning:
            payload["control"]["toolsets_warning"] = toolsets_warning
        if payload["control"].get("outcome") != "success":
            payload["control"].setdefault("write_ready", False)
            payload["control"].setdefault("next_step", "Prüfe setup_status und folge dem angezeigten Hinweis.")
        ctrl = payload["control"]
        ok = ctrl.get("outcome") == "success"
        if not ok and not ctrl.get("hint"):
            ctrl["hint"] = "Prüfe den Verbindungsordner mit setup_status und öffne das gewählte Projekt erneut."
        ready = state_box["state"] == "initialized_reload_recommended"
        read_ok = state_box["read_test"] and ready
        payload.setdefault("data", {})["checklist"] = [
            {"step": "Citavi-Projekt gefunden", "done": read_ok,
             "action": "" if read_ok else "Öffne das Projekt und wähle Extras → Citavi Bridge verbinden…."},
            {"step": "Python-Umgebung bereit", "done": ready,
             "action": "" if ready else "Lass die KI die Einrichtung oder das Update abschliessen."},
            {"step": "Claude oder KI-Client verbunden", "done": True, "action": ""},
            {"step": "Erster Lesetest bestanden", "done": read_ok,
             "action": "" if read_ok else "Rufe bridge_status bei geöffnetem Brückenfenster auf."},
        ]
        return _result(payload)

    instructions = (
        "Citavi Bridge befindet sich im gefuehrten Einrichtungsmodus (Setup-Assistent). "
        "Der Nutzer muss keine Dateien manuell kopieren und keine Konsole oeffnen. "
        "Rufe zuerst 'setup_status' auf und fuehre den Nutzer freundlich Schritt fuer Schritt auf Deutsch "
        "durch die Einrichtung ('setup_initialize') bzw. Aktualisierung ('setup_update'). "
        "Zeige nach der Einrichtung nur den passenden Startweg aus next_steps für Add-on, Makro-ZIP "
        "oder Agenteninstallation. Frage bei unklarer Installationsart nach. "
        + _DOWNLOAD_NOTICE + PLAIN_LANGUAGE +
        "Pruefe bei Bedarf mit 'bridge_status' die Verbindung und erinnere ihn an den einmaligen "
        "Neustart bzw. das Aus-/Einschalten der Erweiterung in Claude Desktop, damit alle Citavi-Werkzeuge geladen werden."
    )

    server = MCPServer("citavi-bridge-setup", instructions=instructions)
    ro_ann = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    setup_ann = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)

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
                "4. Optional: Rufe jetzt schon 'bridge_status' auf, um die Verbindung sofort zu pruefen.",
                "5. " + _TOOLSETS_HINT,
                "6. Lade die Erweiterung nach Einrichtung oder Update einmal neu, damit Claude die vollständige Werkzeugliste erhält.",
                "7. " + _RELOAD_HINT,
            ]

        return {
            "control": {
                "outcome": "success",
                "setup_mode": True,
                "setup_state": cur_state,
                "adapter_read_only": True,
                "remoteVerified": False,
                "path_length_ok": path_ok,
                "uv_detected": uv_path is not None,
                "configured_toolsets": list(configured_toolsets),
                "reload_required": cur_state == "initialized_reload_recommended",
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
            state_box["state"] = "initialized_reload_recommended"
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
            if state_box["state"] != "update_required":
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
                        sync_envs=False,
                    )
            except (BridgeError, ValueError, OSError) as exc:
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
            state_box["state"] = "initialized_reload_recommended"
            state_box["machine"] = res["machine"]
            state_box["citavi_will_ask"] = res.get("citavi_will_ask", False)
            state_box["macro_path"] = str(connection / "Citavi-Verbinden.cs")
            payload = _status_payload()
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
            state_box["state"] = "initialized_reload_recommended"
            state_box["machine"] = res["machine"]
            state_box["citavi_will_ask"] = res.get("citavi_will_ask", False)
            state_box["macro_path"] = str(connection / "Citavi-Verbinden.cs")
            payload = _status_payload()
            # Guided setup server registers ONLY setup tools (never operational tools), so reloading
            # into operational mode is ALWAYS required after guided rebind — matching setup_status.
            payload["control"]["reload_required"] = True
            payload["data"]["normalized_cloud_id"] = parsed_cloud_id
            payload["data"]["input_was_normalized"] = cloud_id.strip() != parsed_cloud_id
            payload["data"]["previous_binding"] = res["previous_binding"]
            payload["data"]["backup_machine_path"] = res["backup_machine_path"]
            if res.get("cleanup_pending"):
                payload["control"]["cleanup_pending"] = res["cleanup_pending"]
            return payload

    def _run_bridge_status_probe(*, verbose: bool = False) -> dict:
        state_box["read_test"] = False
        with lock:
            if state_box["state"] != "initialized_reload_recommended" or not isinstance(state_box["machine"], dict):
                return {
                    "control": {
                        "outcome": "rejected-before-publication",
                        "code": "setup-required",
                        "setup_mode": True,
                        "adapter_read_only": True,
                        "remoteVerified": False,
                        "hint": (
                            "Die Citavi-Verbindung ist noch nicht eingerichtet oder benoetigt ein Update. "
                            "Bitte zuerst 'setup_status' aufrufen und danach 'setup_initialize' bzw. 'setup_update' ausfuehren."
                        ),
                        "adapter_code": code if verbose else code_compact,
                    },
                    "data": {},
                }
            machine = state_box["machine"]

        import host_adapter as ha
        from .tools import invoke

        manager = ha.SessionManager(connection, identity, machine, probe=probe)
        try:
            tools, extra = manager.acquire()
        except BridgeError as exc:
            safe_keys = frozenset({
                "session",
                "configured_cloud_id",
                "observed_cloud_id",
                "configured_project_name",
                "hint",
                "historical",
                "request_id",
                "attempt_id",
                "cancelled_before_claim",
                "winerror",
                "stale_side",
                "stale_mode",
                "source_status",
            })
            raw_details = dict(exc.details)
            raw_details.setdefault("session", manager.current_session_id())
            safe_details: dict = {}
            untrusted_data: dict = {}
            for k, v in raw_details.items():
                if k in safe_keys:
                    safe_details[k] = v
                else:
                    untrusted_data[k] = v
            if "configured_cloud_id" in safe_details:
                untrusted_data["configured_cloud_id"] = safe_details["configured_cloud_id"]
            if "observed_cloud_id" in safe_details:
                untrusted_data["observed_cloud_id"] = safe_details["observed_cloud_id"]
            return {
                "control": {
                    "outcome": exc.outcome,
                    "code": exc.code,
                    "setup_mode": True,
                    "adapter_read_only": True,
                    "remoteVerified": False,
                    **safe_details,
                    "adapter_code": code if verbose else code_compact,
                },
                "data": untrusted_data,
            }
        from .index import SnapshotIndex
        if getattr(tools, "index", None) is None:
            tools.index = SnapshotIndex(
                connection / "Index" / "citavi-index.sqlite3",
                allowed_roots=(connection,),
                expected_project_matcher=manager.match_snapshot_project,
            )
        payload = invoke(tools, "bridge_status")
        payload["control"]["setup_mode"] = True
        state_box["read_test"] = payload["control"].get("outcome") == "success"
        if not state_box["read_test"]:
            payload["control"].update(write_ready=False, next_step="Prüfe das offene Projekt und wiederhole den Lesetest.")
            return payload
        payload["control"]["reload_recommended"] = True
        payload["control"]["hint"] = (
            "Verbindung zu Citavi 7 erfolgreich geprueft! Der Einrichtungsprozess bietet nur die Einrichtungswerkzeuge. Für die vollständige Werkzeugliste die Erweiterung nach Einrichtung oder Update "
            "einmal aus- und wieder einschalten (oder Claude Desktop neu starten). " + _RELOAD_HINT
        )
        for k, v in extra.items():
            payload["control"].setdefault(k, v)
        payload["control"]["adapter_code"] = code if verbose else code_compact
        return payload

    @server.tool(name="setup_status", annotations=ro_ann)
    async def setup_status(verbose: StrictBool = False) -> CallToolResult:
        """Prueft den Einrichtungsstatus des Citavi-Verbindungsordners und liefert klare deutsche Schritt-fuer-Schritt-Anweisungen. Mit verbose=true werden zusaetzlich alle Modul-Einzelhashes ausgegeben."""
        return show(await asyncio.to_thread(lambda: _status_payload(verbose=verbose)))

    @server.tool(name="setup_initialize", annotations=setup_ann)
    async def setup_initialize(
        project_name: StrictStr = "",
        use_selection: StrictBool = False,
        cloud_id: StrictStr = "",
        write_mode: StrictStr = "readonly",
        project_path: StrictStr = "",
        confirm_local_writes: StrictBool = False,
        confirm_original_writes: StrictBool = False,
    ) -> CallToolResult:
        """Neue Verbindung. use_selection=true übernimmt die Projektauswahl aus Citavi nur lesend. Alternativ project_name und Cloud mit cloud_id oder URL und readonly, CloudTestWrites oder explizit mit confirm_original_writes=true bestätigtem CloudOriginalWrites. Lokal mit project_path (.ctv6) und LocalReadOnly oder explizit bestätigtem LocalWrites (experimentell, nur mit einer Kopie des Projekts)."""
        if use_selection:
            import setup as setup_mod
            try:
                if cloud_id or project_name or project_path or write_mode != "readonly" or confirm_local_writes or confirm_original_writes:
                    raise ValueError("selection-conflict")
                project_name, target, write_mode = setup_mod.project_selection(connection)
                if write_mode == "LocalReadOnly":
                    project_path = target
                else:
                    cloud_id = target
            except (BridgeError, OSError, ValueError) as exc:
                hint = ("use_selection=true lässt keine weiteren Angaben zu. Rufe setup_initialize nur mit use_selection=true auf."
                        if str(exc) == "selection-conflict" else
                        "Im Verbindungsordner liegt keine gültige Projektauswahl (Citavi-Projekt.xml). Wähle in Citavi «Neues Projekt "
                        "einrichten», speichere die Projektauswahl und kopiere den Ordnerpfad. Trage genau diesen Ordner in den "
                        "Einstellungen der Erweiterung im Feld «Verbindungsordner» ein.")
                return show({"control": {"outcome": "rejected-before-publication", "code": "invalid-project-selection",
                                         "hint": hint}, "data": {}})
        return show(await asyncio.to_thread(_run_initialize, cloud_id, project_name, write_mode,
                                               project_path, confirm_local_writes, confirm_original_writes))

    @server.tool(name="setup_update", annotations=setup_ann)
    async def setup_update() -> CallToolResult:
        """Aktualisiert Makro (Citavi-Verbinden.cs) und Python-Umgebung im bestehenden Verbindungsordner nach einem Erweiterungs-Update, ohne die Projektbindung zu aendern."""
        return show(await asyncio.to_thread(_run_update))

    @server.tool(name="setup_rebind", annotations=setup_ann)
    async def setup_rebind(
        cloud_id: StrictStr,
        project_name: StrictStr,
        write_mode: StrictStr | None = None,
        confirm_original_writes: StrictBool = False,
    ) -> CallToolResult:
        """Korrigiert project_name, cloud_id (auch als Citavi-Web-URL) und optional write_mode eines bestehenden Verbindungsordners. Sichert zuvor die alte machine.json in Logs/. Wechsel zu CloudOriginalWrites erfordert confirm_original_writes=true."""
        return show(
            await asyncio.to_thread(_run_rebind, cloud_id, project_name, write_mode, confirm_original_writes)
        )

    @server.tool(name="bridge_status", annotations=ro_ann)
    async def bridge_status(verbose: StrictBool = False) -> CallToolResult:
        """Prueft nach Abschluss von setup_initialize/setup_update sofort, ob die in Citavi 7 per Add-on oder Makro gestartete Brücke erreichbar ist. Mit verbose=true werden zusaetzlich alle Modul-Einzelhashes ausgegeben."""
        return show(await asyncio.to_thread(lambda: _run_bridge_status_probe(verbose=verbose)))

    return server
