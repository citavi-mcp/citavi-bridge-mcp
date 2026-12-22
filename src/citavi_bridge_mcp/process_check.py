"""OS-level bridge process liveness and PID-reuse verification (AP-13).

Returns one of four explicit states for a bridge manifest:
- ``closed``: manifest state is not ``open``.
- ``open``: manifest is ``open`` and the exact process (same PID, started at or
  before ``startedUtc``) is still running.
- ``dead``: process no longer exists, has already exited, or the PID was reused
  by a newer process whose OS creation time is strictly after ``startedUtc``.
- ``unknown``: OS check failed (e.g. access denied) or metadata could not be
  evaluated; callers MUST treat ``unknown`` fail-closed like ``open``.
"""
from __future__ import annotations

import ctypes
from datetime import datetime, timedelta, timezone
import os
from typing import Callable
import xml.etree.ElementTree as ET

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
_FILETIME_EPOCH_DELTA_100NS = 116444736000000000


def _parse_utc(value: str) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            return None
        return stamp.astimezone(timezone.utc)
    except ValueError:
        return None


def _filetime_to_utc(low: int, high: int) -> datetime:
    ticks = (int(high) << 32) | int(low)
    microseconds = (ticks - _FILETIME_EPOCH_DELTA_100NS) // 10
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=microseconds)


def probe_windows_process(pid: int) -> tuple[str, datetime | None]:
    """Query Windows process existence, exit code and creation time via ctypes."""
    if type(pid) is not int or pid <= 0:
        return ("dead", None)
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return ("dead", None)
        except PermissionError:
            return ("unknown", None)
        except OSError:
            return ("unknown", None)
        return ("unknown", None)

    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE

    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    get_exit_code = kernel32.GetExitCodeProcess
    get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_exit_code.restype = wintypes.BOOL

    get_times = kernel32.GetProcessTimes
    get_times.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    get_times.restype = wintypes.BOOL

    handle = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return ("dead", None)
        if err == ERROR_ACCESS_DENIED:
            return ("unknown", None)
        return ("unknown", None)
    try:
        exit_code = wintypes.DWORD(0)
        if not get_exit_code(handle, ctypes.byref(exit_code)):
            return ("unknown", None)
        if exit_code.value != STILL_ACTIVE:
            return ("dead", None)
        creation, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not get_times(handle, ctypes.byref(creation), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)):
            return ("unknown", None)
        return ("alive", _filetime_to_utc(creation.dwLowDateTime, creation.dwHighDateTime))
    finally:
        close_handle(handle)


def _extract_manifest_fields(manifest: ET.Element | dict) -> tuple[str | None, int | None, datetime | None]:
    if isinstance(manifest, ET.Element):
        state = manifest.get("state")
        raw_pid = manifest.get("processId")
        raw_started = manifest.get("startedUtc")
    elif isinstance(manifest, dict):
        state = manifest.get("state")
        raw_pid = manifest.get("processId", manifest.get("process_id"))
        raw_started = manifest.get("startedUtc", manifest.get("started_utc"))
    else:
        return (None, None, None)

    pid: int | None
    if type(raw_pid) is int:
        pid = raw_pid
    elif isinstance(raw_pid, str) and raw_pid.isdigit():
        pid = int(raw_pid)
    else:
        pid = None
    return (state, pid, _parse_utc(raw_started) if isinstance(raw_started, str) else None)


def session_state(
    manifest: ET.Element | dict,
    *,
    probe: Callable[[int], tuple[str, datetime | None]] | None = None,
) -> str:
    """Return ``open``, ``closed``, ``dead`` or ``unknown`` for a bridge manifest."""
    state, pid, started_utc = _extract_manifest_fields(manifest)
    if state is None:
        return "unknown"
    if state == "closed":
        return "closed"
    if state != "open":
        return "unknown"
    if pid is None or pid <= 0 or started_utc is None:
        return "unknown"
    checker = probe if probe is not None else probe_windows_process
    try:
        status, creation_utc = checker(pid)
    except Exception:
        return "unknown"
    if status == "dead":
        return "dead"
    if status == "alive":
        if creation_utc is None:
            return "unknown"
        if creation_utc.tzinfo is None:
            return "unknown"
        if creation_utc.astimezone(timezone.utc) > started_utc:
            return "dead"
        return "open"
    return "unknown"
