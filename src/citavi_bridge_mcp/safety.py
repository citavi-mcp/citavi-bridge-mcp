"""Bounded parsers, path containment and non-overwriting file publication."""
from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid
import xml.etree.ElementTree as ET


class BridgeError(Exception):
    def __init__(self, code: str, outcome: str = "rejected-before-publication", **details):
        super().__init__(code)
        self.code, self.outcome, self.details = code, outcome, details


def read_bytes(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise BridgeError("file-too-large")
    return value


def strict_json(data: bytes):
    def members(pairs):
        result, seen = {}, set()
        for key, value in pairs:
            if key.casefold() in seen:
                raise BridgeError("duplicate-json-member")
            seen.add(key.casefold())
            result[key] = value
        return result

    try:
        return json.loads(data.decode("utf-8-sig", errors="strict"), object_pairs_hook=members,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise BridgeError("invalid-utf8-json") from exc


def xml(data: bytes, limit: int = 8 * 1024 * 1024) -> ET.Element:
    if len(data) > limit:
        raise BridgeError("xml-too-large")
    try:
        text = data.decode("utf-8-sig", errors="strict")
        # The bridge emits UTF-8. Reject UTF-16 and all DTD/entity declarations.
        if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise BridgeError("unsafe-xml")
        declaration = re.match(r"<\?xml\s+[^?]*\?>", text)
        if declaration:
            encoding = re.search(r"\bencoding\s*=\s*(['\"])([^'\"]+)\1", declaration[0])
            if encoding and encoding[2].lower() != "utf-8":
                raise BridgeError("unsupported-xml-encoding")
        # Parse the bytes too: validator and planner obey exactly the same declaration.
        return ET.fromstring(data)
    except (UnicodeError, ET.ParseError, RecursionError) as exc:
        raise BridgeError("invalid-utf8-xml") from exc


def absolute(value: str) -> Path:
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise BridgeError("absolute-path-required")
    return Path(value).resolve(strict=True)


def confined(path: Path, roots: tuple[Path, ...], *, exists: bool = True) -> Path:
    resolved = path.resolve(strict=exists)
    if not any(resolved.is_relative_to(root) for root in roots):
        raise BridgeError("path-outside-configured-roots")
    return resolved


def publish_new(path: Path, data: bytes, *, publish_guard=None) -> None:
    """Flush a new temporary file and publish without replacing a destination.

    When ``publish_guard`` is supplied (a zero-arg callable returning a context
    manager), it is entered after flushing/fsyncing the invisible temp file and
    held exclusively across the atomic rename/link into ``path``.
    """
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    owned_temp = False
    published = False
    try:
        with temp.open("xb") as stream:
            owned_temp = True
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        guard = publish_guard() if publish_guard is not None else contextlib.nullcontext()
        with guard:
            if os.name == "nt":
                os.rename(temp, path)  # Windows rename refuses an existing target.
            else:
                os.link(temp, path)    # POSIX rename would overwrite; link refuses it.
            published = True
    except OSError as exc:
        exc.publication_completed = published
        raise
    finally:
        if owned_temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError as exc:
                exc.publication_completed = published
                raise


class ClientLock:
    """Interoperate with PowerShell FileShare.None, with bounded pre-publication wait."""
    def __init__(self, path: Path, wait_seconds: float = 10.0, poll_interval: float = 0.05):
        self.path = path
        self.wait_seconds = max(0.0, float(wait_seconds))
        self.poll_interval = max(0.005, float(poll_interval))
        self.handle = None

    def __enter__(self):
        deadline = time.monotonic() + self.wait_seconds
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            create = self.kernel.CreateFileW
            create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            create.restype = wintypes.HANDLE
            self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel.CloseHandle.restype = wintypes.BOOL
            while True:
                handle = create(str(self.path), 0xC0000000, 0, None, 4, 0x80, None)
                if handle != wintypes.HANDLE(-1).value:
                    self.handle = handle
                    return self
                err = ctypes.get_last_error()
                if err not in (32, 33) or time.monotonic() >= deadline:
                    self.handle = None
                    raise BridgeError("client-lock-unavailable", winerror=err)
                time.sleep(min(self.poll_interval, max(0.0, deadline - time.monotonic())))
        else:
            import fcntl
            while True:
                handle = self.path.open("a+b")
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.handle = handle
                    return self
                except OSError as exc:
                    handle.close()
                    if time.monotonic() >= deadline:
                        self.handle = None
                        raise BridgeError("client-lock-unavailable") from exc
                    time.sleep(min(self.poll_interval, max(0.0, deadline - time.monotonic())))

    def __exit__(self, *args):
        if self.handle is not None:
            if os.name == "nt":
                self.kernel.CloseHandle(self.handle)
            else:
                self.handle.close()
            self.handle = None


def cancel_before_claim(source: Path, target: Path) -> bool:
    """An atomic no-replace move is essential: link/unlink can race the macro claim."""
    try:
        if os.name == "nt":
            os.rename(source, target)
        else:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            rename = getattr(libc, "renameat2", None)
            if rename is None:
                return False  # Unsupported platform: outcome remains unknown, never claim cancellation.
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
                return False
        return True
    except OSError:
        return False


_BIDI_CHARS = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"
_BIDI_FORMAT_RE = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_CLOUD_ID_RE = re.compile(r"^[a-z][a-z0-9]{30,60}\Z")


def strip_outer_bidi(value: str) -> str:
    """Strip ONLY outer leading/trailing Unicode Bidi paste wrappers (preserving any interior chars for strict checking)."""
    prev = None
    cur = value
    while cur != prev:
        prev = cur
        cur = cur.strip().strip(_BIDI_CHARS)
    return cur


def has_bidi_controls(value: str) -> bool:
    """Return True if value contains any Unicode Bidi isolate/mark/BOM control characters."""
    return bool(_BIDI_FORMAT_RE.search(value))


def strip_bidi_controls(value: str) -> str:
    """Strip outer Unicode Bidi paste wrappers; reject embedded Bidi control chars inside values."""
    cleaned = strip_outer_bidi(value)
    if has_bidi_controls(cleaned):
        raise BridgeError("invalid-bidi-control-character")
    return cleaned


def _is_link_or_junction(path: Path) -> bool:
    """Detect symlinks AND Windows directory junctions (including dangling ones where exists() is False)."""
    if path.is_symlink():
        return True
    if hasattr(os.path, "isjunction"):
        try:
            if os.path.isjunction(path):
                return True
        except OSError:
            pass
    try:
        st = os.lstat(path)
        if getattr(st, "st_reparse_tag", 0):
            return True
    except OSError:
        pass
    return False


LOCAL_MODES = ("LocalReadOnly", "LocalWrites")
READ_MODES = ("readonly", "LocalReadOnly")


def local_project(value: str, connection: Path | None = None) -> str:
    """Check a Windows project identity without opening its database."""
    if (os.name != "nt" or not isinstance(value, str) or not re.match(r"^[A-Za-z]:\\", value)
            or ":" in value[2:] or "/" in value or len(value.encode("utf-16-le")) > 470
            or has_bidi_controls(value) or any(ord(c) < 32 for c in value)
            or any(not part or part.endswith((" ", ".")) for part in value[3:].split("\\"))):
        raise BridgeError("invalid-local-project")
    import ctypes
    path = Path(value)
    try:
        if (path.suffix.lower() != ".ctv6" or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3
                or any(_is_link_or_junction(p) for p in (path, *path.parents))
                or not path.is_file() or path.resolve(strict=True) != path
                or path.stat().st_nlink != 1
                or any(os.getenv(k) and path.is_relative_to(Path(os.environ[k]))
                       for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"))):
            raise BridgeError("invalid-local-project")
        if connection and (path.is_relative_to(connection) or connection.is_relative_to(path.parent)):
            raise BridgeError("local-project-connection-overlap")
    except (OSError, ValueError) as exc:
        raise BridgeError("invalid-local-project") from exc
    return str(path)


def project_target(machine: dict) -> str:
    if machine.get("project_type") == "DesktopSQLite":
        return machine["project_path"]
    return machine["cloud_id"]


def valid_project_binding(machine: dict, connection: Path | None = None) -> bool:
    mode = machine.get("write_mode", "readonly")
    if not isinstance(mode, str):
        return False
    if mode in LOCAL_MODES:
        if machine.get("project_type") != "DesktopSQLite" or "cloud_id" in machine:
            return False
        try:
            return local_project(machine.get("project_path"), connection) == machine["project_path"]
        except (BridgeError, UnicodeError):
            return False
    return (machine.get("project_type") == "DesktopCloud" and "project_path" not in machine
            and isinstance(machine.get("cloud_id"), str) and bool(_CLOUD_ID_RE.fullmatch(machine["cloud_id"])))


def exact_canonical_child(base: Path, *parts: str, must_exist: bool = False) -> Path:
    """Verify every path segment from canonical ``base`` downward has NO symlink/junction redirection."""
    for part in parts:
        if not isinstance(part, str) or not part or part in (".", "..") or "/" in part or "\\" in part or ":" in part or "\x00" in part:
            raise BridgeError("path-outside-allowed-roots")
    canonical_base = base.resolve(strict=True)
    current = canonical_base
    for idx, part in enumerate(parts):
        nxt = current / part
        is_last = idx == len(parts) - 1
        if _is_link_or_junction(nxt):
            raise BridgeError("path-outside-allowed-roots")
        if nxt.exists():
            resolved = nxt.resolve(strict=True)
            if resolved != current / part:
                raise BridgeError("path-outside-allowed-roots")
            current = resolved
        else:
            if must_exist or not is_last:
                if must_exist:
                    raise FileNotFoundError(str(nxt))
                # Every remaining part was validated above; parent is exact canonical.
                return Path(current, *parts[idx:])
            return nxt
    return current


def _canonical_root_for_confinement(root: Path, *, exists: bool) -> tuple[Path | None, bool]:
    """Return ``(canonical_root, root_exists_on_disk)`` or ``(None, False)`` if redirected/invalid."""
    if not isinstance(root, Path) or not root.is_absolute():
        return None, False
    if _is_link_or_junction(root):
        return None, False
    if root.exists():
        try:
            resolved = root.resolve(strict=True)
        except OSError:
            return None, False
        # Detect Windows junctions on root itself: compare against parent.resolve() / root.name
        if root.parent != root:
            try:
                expected_self = root.parent.resolve(strict=True) / root.name
                if resolved != expected_self:
                    return None, False
            except OSError:
                return None, False
        return resolved, True
    # Root directory does not exist yet: walk up to deepest existing ancestor and verify no symlink/junction along the way.
    missing: list[str] = []
    cur = root
    while not cur.exists() and not _is_link_or_junction(cur):
        if cur.parent == cur:
            return None, False
        missing.append(cur.name)
        cur = cur.parent
    if _is_link_or_junction(cur):
        return None, False
    try:
        base = cur.resolve(strict=True)
        if cur.parent != cur and base != cur.parent.resolve(strict=True) / cur.name:
            return None, False
        canonical = exact_canonical_child(base, *reversed(missing), must_exist=False)
    except (OSError, BridgeError):
        return None, False
    return canonical, False


def exact_confined(path: Path, roots: tuple[Path, ...], *, exists: bool = False) -> Path:
    """Verify ``path`` lies under an allowed root with NO symlink/junction redirection on any component below that root."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise BridgeError("path-outside-allowed-roots")
    missing_root_match = False
    for root in roots:
        canonical_root, root_exists = _canonical_root_for_confinement(root, exists=exists)
        if canonical_root is None:
            continue
        rel: tuple[str, ...] | None = None
        for candidate_base in (canonical_root, root):
            try:
                rel = path.relative_to(candidate_base).parts
                break
            except ValueError:
                continue
        if rel is None:
            continue
        if any(not part or part in (".", "..") or "/" in part or "\\" in part for part in rel):
            raise BridgeError("path-outside-allowed-roots")
        if not root_exists:
            if exists:
                missing_root_match = True
                continue
            return Path(canonical_root, *rel) if rel else canonical_root
        if not rel:
            if path.is_symlink():
                raise BridgeError("path-outside-allowed-roots")
            return canonical_root
        return exact_canonical_child(canonical_root, *rel, must_exist=exists)
    if missing_root_match:
        raise FileNotFoundError(str(path))
    raise BridgeError("path-outside-allowed-roots")


def extract_cloud_id(raw: str) -> str:
    """Normalize a raw Citavi Cloud-ID, 'cloud:<id>', or Citavi Web URL (/projects/<id>, stripping #fragment/?query).

    Strict rules:
    - Strips outer Bidi paste wrappers and rejects embedded Bidi controls.
    - For http(s) URLs, requires a non-empty hostname and valid numeric port (if present).
    - If a URL path contains any 'projects' segment, preserves empty segments and requires every
      immediate successor 'projects/<seg>' to resolve to the same single valid Cloud-ID.
    - Otherwise, legacy URL fallback matches ONLY complete path segments with one unambiguous Cloud-ID.
    """
    if type(raw) is not str:
        raise BridgeError("invalid-cloud-id")
    try:
        cleaned = strip_bidi_controls(raw)
    except BridgeError as exc:
        raise BridgeError("invalid-cloud-id") from exc
    if not cleaned:
        raise BridgeError("invalid-cloud-id")
    if cleaned.lower().startswith("cloud:"):
        try:
            cleaned = strip_bidi_controls(cleaned[6:])
        except BridgeError as exc:
            raise BridgeError("invalid-cloud-id") from exc
    if _CLOUD_ID_RE.fullmatch(cleaned):
        return cleaned
    if cleaned.lower().startswith(("http://", "https://")):
        try:
            parsed = urlsplit(cleaned)
            hostname = parsed.hostname
            _ = parsed.port  # Validates numeric range (1..65535); raises ValueError on non-numeric/out-of-range port
        except ValueError as exc:
            raise BridgeError("invalid-cloud-id") from exc
        if not hostname:
            raise BridgeError("invalid-cloud-id")
        raw_segs = (parsed.path or "").split("/")
        project_indices = [i for i, s in enumerate(raw_segs) if s.lower() == "projects"]
        if project_indices:
            candidates: list[str] = []
            for idx in project_indices:
                if idx + 1 >= len(raw_segs):
                    raise BridgeError("invalid-cloud-id")
                cand = raw_segs[idx + 1]
                if not _CLOUD_ID_RE.fullmatch(cand):
                    raise BridgeError("invalid-cloud-id")
                candidates.append(cand)
            unique = list(dict.fromkeys(candidates))
            if len(unique) == 1:
                return unique[0]
            raise BridgeError("invalid-cloud-id")
        segs = [s for s in raw_segs if s]
        matches = list(dict.fromkeys(s for s in segs if _CLOUD_ID_RE.fullmatch(s)))
        if len(matches) == 1:
            return matches[0]
    raise BridgeError("invalid-cloud-id")


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}\Z")
_HEX32_RE = re.compile(r"^[a-f0-9]{32}\Z")
_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})\Z")
_ALLOWED_BRIDGE_STATES = frozenset({
    "plan-completed-sdk-not-saved",
    "plan-target-verified-save-required",
    "plan-completed-sdk-upload-saved-final-save-required",
    "plan-failed-or-unknown",
    "plan-prepared-no-project-mutation",
    "stored-plan-checkpoint-matched",
    "rebaselined-from-verified-archive",
    "rolled-back",
    "rollback-failed",
    "rollback-incomplete",
    "rollback-blocked-by-guard",
    "unknown-after-sdk-attempt",
})
_ALLOWED_UPLOAD_OUTCOMES = frozenset({
    "none",
    "sdk-reported",
    "completed-sdk-observed",
    "unknown-after-plan-attempt",
    "unknown-after-sdk-attempt",
    "failed-no-sdk-mutation",
})
_ALLOWED_POST_DIFF_COMP = frozenset({
    "compensated-verified",
    "compensated-unverified",
    "compensation-rejected-journal-mismatch",
    "compensation-blocked-by-guard",
    "not-reversible",
    "not-available",
    "compensation-failed",
    "none",
})


def validate_bridge_manifest_element(m: ET.Element, *, rel_parts: tuple[str, ...], bridge_root: Path | None = None) -> None:
    """Shared strict structural validator for bridge manifest.xml / testproject-session.xml.

    Rejects truncated, missing-field, or invalid-path records (even when state='closed') with
    BridgeError('bridge-session-state-unverifiable').
    """
    from datetime import datetime

    if m.tag != "bridge":
        raise BridgeError("bridge-session-state-unverifiable")
    m_state = m.get("state")
    m_session = m.get("session", "")
    m_type = m.get("projectType", "")
    m_path = m.get("projectPath", "")
    m_name = m.get("projectName", "")
    m_key = m.get("projectKey", "")
    m_pid = m.get("processId", "")
    m_started = m.get("startedUtc", "")
    pid_ok = m_pid.isascii() and m_pid.isdigit() and len(m_pid) <= 10 and int(m_pid) > 0
    started_ok = False
    if m_started:
        try:
            dt = datetime.fromisoformat(m_started.replace("Z", "+00:00"))
            started_ok = dt.utcoffset() is not None
        except ValueError:
            started_ok = False
    session_dir_ok = len(rel_parts) == 1 or (len(rel_parts) == 2 and rel_parts[0] == m_session)
    if (
        m_state not in ("open", "closed")
        or not _HEX32_RE.fullmatch(m_session)
        or not session_dir_ok
        or m_type not in ("DesktopCloud", "DesktopSQLite")
        or not m_name.strip()
        or not m_key.strip()
        or not pid_ok
        or not started_ok
    ):
        raise BridgeError("bridge-session-state-unverifiable")
    if m_type == "DesktopCloud":
        if not m_path.startswith("cloud:") or not _CLOUD_ID_RE.fullmatch(m_path[6:]):
            raise BridgeError("bridge-session-state-unverifiable")
    else:
        if m_path.lower().startswith("cloud:"):
            raise BridgeError("bridge-session-state-unverifiable")
        p_obj = Path(m_path)
        fq_win = len(m_path) >= 3 and m_path[0].isascii() and m_path[0].isalpha() and m_path[1] == ":" and m_path[2] in ("\\", "/")
        if not (fq_win or (os.name != "nt" and p_obj.is_absolute())):
            raise BridgeError("bridge-session-state-unverifiable")
    if bridge_root is not None:
        m_dir = m.get("directory", "")
        if not m_dir:
            raise BridgeError("bridge-session-state-unverifiable")
        expected_dir = bridge_root / m_session
        if os.path.normcase(os.path.normpath(m_dir)) != os.path.normcase(os.path.normpath(str(expected_dir))):
            raise BridgeError("bridge-session-state-unverifiable")
_ALLOWED_VERIFICATION_SCOPES = frozenset({
    "full",
    "partial-highlight-unexported",
    "unverified",
    "unknown",
})
_ALLOWED_MODES = frozenset({"CloudReadOnly", "CloudTestWrites", "CloudOriginalWrites", "LocalTest", "LocalReadOnly", "LocalWrites", "readonly", ""})


def _validate_control_error_value(key: str, value) -> bool:
    """Strictly validate typed error metadata before allowing it into control."""
    if key in ("request_id", "attempt_id", "native_request_id"):
        return isinstance(value, str) and bool(_HEX32_RE.fullmatch(value))
    if key == "session":
        return value is None or (isinstance(value, str) and (value == "" or bool(_HEX32_RE.fullmatch(value))))
    if key in ("reason", "source_status", "stale_side"):
        return isinstance(value, str) and bool(_SLUG_RE.fullmatch(value))
    if key in ("configured_cloud_id", "observed_cloud_id"):
        return isinstance(value, str) and bool(_CLOUD_ID_RE.fullmatch(value))
    if key == "configured_project_name":
        return isinstance(value, str) and len(value) <= 512 and "\x00" not in value
    if key in ("configured_project_type", "observed_project_type"):
        return value in ("DesktopCloud", "DesktopSQLite")
    if key == "recorded_utc":
        return isinstance(value, str) and bool(_UTC_RE.fullmatch(value))
    if key in ("historical", "rebind_available", "reload_required", "sdk_save_during_apply", "cancelled_before_claim", "safe_to_retry_after_fix", "project_mutated"):
        return isinstance(value, bool)
    if key == "winerror":
        return type(value) is int and value >= 0
    if key in ("requires_final_save", "diff_verified", "highlight_diff_verified"):
        return value is None or isinstance(value, bool)
    if key == "sdk_upload_save_count":
        return type(value) is int and value >= 0
    if key == "bridge_state":
        return isinstance(value, str) and value in _ALLOWED_BRIDGE_STATES
    if key == "upload_outcome":
        return isinstance(value, str) and value in _ALLOWED_UPLOAD_OUTCOMES
    if key == "post_diff_compensation":
        return isinstance(value, str) and value in _ALLOWED_POST_DIFF_COMP
    if key == "verification_scope":
        return isinstance(value, str) and value in _ALLOWED_VERIFICATION_SCOPES
    if key == "verification_warnings":
        return isinstance(value, list) and all(isinstance(x, str) and len(x) <= 512 for x in value)
    if key in ("active_mode", "stale_mode"):
        return isinstance(value, str) and value in _ALLOWED_MODES
    if key == "hint":
        return isinstance(value, str) and len(value) <= 512 and "\x00" not in value
    return False


def format_error_envelope(
    exc: BridgeError,
    *,
    outcome: str | None = None,
    session: str | None = None,
    adapter_read_only: bool = True,
    write_mode: str | None = None,
    extra_context: dict | None = None,
    hint_resolver=None,
) -> dict:
    """Single allowlisted error formatter across provider, live-read, offline/index, and write execution paths.

    Preserves publication outcome and strictly validated typed metadata in ``control``; routes all
    untrusted, free-form, or non-allowlisted details (including bridge_error, plan_journal,
    planner_error, observed_project_name, stale_machine, and arbitrary bridge attributes) to ``data``.
    """
    raw_details: dict = {}
    if extra_context:
        raw_details.update(extra_context)
    raw_details.update(exc.details)
    if session is not None and "session" not in raw_details:
        raw_details["session"] = session
    elif "session" not in raw_details:
        raw_details["session"] = None

    safe_control: dict = {}
    untrusted_data: dict = {}
    for k, v in raw_details.items():
        if _validate_control_error_value(k, v):
            safe_control[k] = v
        else:
            untrusted_data[k] = v

    if "configured_cloud_id" in safe_control:
        untrusted_data["configured_cloud_id"] = safe_control["configured_cloud_id"]
    if "observed_cloud_id" in safe_control:
        untrusted_data["observed_cloud_id"] = safe_control["observed_cloud_id"]

    if "hint" not in safe_control and hint_resolver is not None:
        resolved_hint = hint_resolver(exc.code)
        if resolved_hint is not None:
            safe_control["hint"] = resolved_hint

    ctrl: dict = {
        "outcome": outcome if outcome is not None else exc.outcome,
        "code": exc.code,
        "adapter_read_only": bool(adapter_read_only),
        "remoteVerified": False,
        **safe_control,
    }
    if write_mode is not None and not adapter_read_only:
        ctrl["write_mode"] = write_mode
    return {"control": ctrl, "data": untrusted_data}
