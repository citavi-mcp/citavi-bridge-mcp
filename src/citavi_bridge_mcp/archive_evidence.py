"""Pure-Python fail-closed Citavi .ctv6archive verifier and <archiveEvidence> generator.

Replaces external PowerShell scripts with a built-in, zero-dependency, read-only verifier:
- Parses ZIP / ZIP64 End-of-Central-Directory & Central Directory headers directly.
- Streams every non-directory entry through IEEE 802.3 CRC-32 and SHA-256 verification.
- Verifies ArchiveInfo.json (OriginalProjectName + <24h UTC freshness).
- Opens the archived .ctv6 SQLite database strictly read-only (mode=ro, PRAGMA query_only=ON).
- Enforces exact 1:1 Reference.ID set equality against the target snapshot/writePlan.
- Enforces strict bidirectional 1:1 Location <-> Citavi Attachments/ mapping with ZIP CRC-32 and local CacheFilePath SHA-256
  (for uncached Citavi Cloud attachments with snapshot LinkedResourceType==2 and absent/empty CacheFilePath, skips only the
  local-cache SHA-256 check while retaining 1:1 SQLite<->ZIP mapping, size > 0, and ZIP CRC-32 verification),
  explicitly reporting excluded Covers, RecycleBin, library (type 0), and web (type 5) locations.
- Writes <archiveEvidence schema="1"> atomically via os.replace() with UTC timestamps ending in 'Z'.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import tempfile
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr
import zlib

from .config import Config
from .safety import BridgeError, _is_link_or_junction, exact_confined, read_bytes, xml
from .write_transport import hash_dotnet_outer_xml

_ARCHIVE_MAX_AGE = timedelta(hours=24)
_MAX_ENTRIES = 200_000
_MAX_CD_SIZE = 67_108_864  # 64 MiB
_MAX_ARCHIVE_INFO_SIZE = 65_536  # 64 KiB
_MAX_CTV6_SIZE = 256 * 1024 * 1024  # 256 MiB
_CHUNK_SIZE = 65_536

_EOCD_SIG = 0x06054B50
_ZIP64_LOC_SIG = 0x07064B50
_ZIP64_EOCD_SIG = 0x06064B50
_CD_SIG = 0x02014B50
_LFH_SIG = 0x04034B50


_LOCAL_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _format_utc_z(dt: datetime, sub_us_digit: str = "") -> str:
    utc = dt.astimezone(timezone.utc)
    if sub_us_digit:
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%f") + sub_us_digit + "Z"
    return utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_iso_utc_with_ticks(raw: str) -> tuple[datetime, str]:
    """Parse ISO-8601 timestamp with explicit UTC/offset and preserve optional 7th fractional digit (.NET 100ns tick)."""
    if not isinstance(raw, str) or not raw.strip():
        raise BridgeError("archive-info-invalid-timestamp")
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    m = re.search(r"\.(\d{7,})(?=[+-]\d{2}:\d{2}\Z|\Z)", s)
    sub_us_digit = m.group(1)[6] if m else ""
    s_norm = re.sub(r"(\.\d{6})\d+(?=[+-]\d{2}:\d{2}\Z|\Z)", r"\1", s)
    try:
        dt = datetime.fromisoformat(s_norm)
    except ValueError as exc:
        raise BridgeError("archive-info-invalid-timestamp") from exc
    if dt.tzinfo is None:
        raise BridgeError("archive-info-invalid-timestamp")
    return dt.astimezone(timezone.utc), sub_us_digit


def _validate_safe_local_cache_file(raw_path: str) -> Path:
    """Validate CacheFilePath as a local drive-letter file with no UNC/device prefix or symlinks/junctions."""
    if (
        not isinstance(raw_path, str)
        or not raw_path.strip()
        or raw_path.startswith(("\\\\", "//"))
        or not _LOCAL_DRIVE_RE.match(raw_path)
    ):
        raise BridgeError("archive-cache-path-missing")
    p = Path(raw_path)
    if ".." in p.parts:
        raise BridgeError("archive-cache-path-missing")
    if not p.exists() or not p.is_file():
        raise BridgeError("archive-cache-file-missing")
    if _is_link_or_junction(p):
        raise BridgeError("archive-cache-path-unsafe-link")
    for parent in p.parents:
        if _is_link_or_junction(parent):
            raise BridgeError("archive-cache-path-unsafe-link")
    return p


def _parse_sqlite_guid(val: object) -> str:
    if isinstance(val, bytes):
        if len(val) != 16:
            raise BridgeError("archive-invalid-guid")
        return str(uuid.UUID(bytes_le=val))
    if isinstance(val, str):
        try:
            return str(uuid.UUID(val.strip()))
        except ValueError as exc:
            raise BridgeError("archive-invalid-guid") from exc
    raise BridgeError("archive-invalid-guid")


def _extract_snapshot_element_bytes(target_bytes: bytes) -> tuple[bytes, ET.Element]:
    """Return exact UTF-8 bytes and parsed ET.Element of <CitaviExchangeData> from a snapshot or writePlan."""
    root = xml(target_bytes, 256 * 1024 * 1024)
    text = target_bytes.decode("utf-8-sig", errors="strict")
    if root.tag == "CitaviExchangeData":
        start = text.find("<CitaviExchangeData")
        end = text.rfind("</CitaviExchangeData>")
        if start < 0 or end < 0:
            raise BridgeError("invalid-snapshot-xml")
        end += len("</CitaviExchangeData>")
        return text[start:end].encode("utf-8"), root
    if root.tag == "writePlan":
        snap_el = root.find("before/CitaviExchangeData")
        if snap_el is None:
            raise BridgeError("invalid-write-plan-snapshot")
        before_pos = text.find("<before>")
        if before_pos < 0:
            before_pos = text.find("<before ")
        if before_pos < 0:
            raise BridgeError("invalid-write-plan-snapshot")
        start = text.find("<CitaviExchangeData", before_pos)
        end = text.find("</CitaviExchangeData>", start) if start >= 0 else -1
        if start < 0 or end < 0:
            raise BridgeError("invalid-write-plan-snapshot")
        end += len("</CitaviExchangeData>")
        return text[start:end].encode("utf-8"), snap_el
    raise BridgeError("invalid-target-xml-root")


def _find_latest_snapshot_or_plan(config: Config) -> Path:
    """Locate the newest snapshot or writePlan XML in the active session's output or bridge folder."""
    candidates: list[Path] = []
    search_dirs = [config.output_root, config.bridge_root / config.session]
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            if _is_link_or_junction(entry) or not entry.is_file() or entry.suffix.lower() != ".xml":
                continue
            candidates.append(entry)
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for cand in candidates:
        try:
            with cand.open("rb") as fh:
                head = fh.read(512).decode("utf-8-sig", errors="ignore")
            if re.search(r"<(writePlan|CitaviExchangeData)\b", head):
                return cand
        except OSError:
            continue
    raise BridgeError("no-snapshot-or-plan-found")


def _stream_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _read_exact(fh, count: int) -> bytes:
    data = fh.read(count)
    if len(data) != count:
        raise BridgeError("archive-zip-truncated")
    return data


def _verify_zip_entry(
    fh,
    local_offset: int,
    method: int,
    comp_size: int,
    uncomp_size: int,
    expected_crc: int,
    max_capture: int,
    capture: bool,
) -> tuple[bytes | None, str]:
    if method not in (0, 8):
        raise BridgeError("archive-zip-unsupported-method")
    if local_offset < 0 or comp_size < 0 or uncomp_size < 0:
        raise BridgeError("archive-zip-invalid-header")
    fh.seek(local_offset)
    lfh = _read_exact(fh, 30)
    if struct.unpack_from("<I", lfh, 0)[0] != _LFH_SIG:
        raise BridgeError("archive-zip-invalid-header")
    lfh_name_len, lfh_extra_len = struct.unpack_from("<HH", lfh, 26)
    fh.seek(local_offset + 30 + lfh_name_len + lfh_extra_len)

    crc = 0
    sha = hashlib.sha256()
    total_out = 0
    captured = bytearray() if capture else None
    remaining = comp_size

    if method == 0:
        if comp_size != uncomp_size:
            raise BridgeError("archive-zip-size-mismatch")
        while remaining > 0:
            chunk = fh.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                raise BridgeError("archive-zip-truncated")
            remaining -= len(chunk)
            crc = zlib.crc32(chunk, crc)
            sha.update(chunk)
            total_out += len(chunk)
            if capture:
                if total_out > max_capture:
                    raise BridgeError("archive-entry-too-large")
                captured.extend(chunk)
    else:
        decomp = zlib.decompressobj(-15)
        while remaining > 0:
            chunk = fh.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                raise BridgeError("archive-zip-truncated")
            remaining -= len(chunk)
            pending = chunk
            while pending:
                try:
                    out = decomp.decompress(pending, _CHUNK_SIZE)
                except zlib.error as exc:
                    raise BridgeError("archive-zip-crc-mismatch") from exc
                if out:
                    crc = zlib.crc32(out, crc)
                    sha.update(out)
                    total_out += len(out)
                    if total_out > uncomp_size:
                        raise BridgeError("archive-zip-size-mismatch")
                    if capture:
                        if total_out > max_capture:
                            raise BridgeError("archive-entry-too-large")
                        captured.extend(out)
                pending = decomp.unconsumed_tail
        try:
            tail = decomp.flush(_CHUNK_SIZE)
        except zlib.error as exc:
            raise BridgeError("archive-zip-crc-mismatch") from exc
        if tail:
            crc = zlib.crc32(tail, crc)
            sha.update(tail)
            total_out += len(tail)
            if total_out > uncomp_size:
                raise BridgeError("archive-zip-size-mismatch")
            if capture:
                if total_out > max_capture:
                    raise BridgeError("archive-entry-too-large")
                captured.extend(tail)
        if not decomp.eof or decomp.unused_data:
            raise BridgeError("archive-zip-crc-mismatch")

    if total_out != uncomp_size:
        raise BridgeError("archive-zip-size-mismatch")
    if (crc & 0xFFFFFFFF) != (expected_crc & 0xFFFFFFFF):
        raise BridgeError("archive-zip-crc-mismatch")

    return (bytes(captured) if captured is not None else None), sha.hexdigest()


def _scan_and_verify_zip(archive_path: Path) -> dict:
    """Verify full file SHA-256 + every ZIP/ZIP64 entry's CRC-32 and SHA-256 on one open file handle."""
    with archive_path.open("rb") as fh:
        file_size = os.fstat(fh.fileno()).st_size
        if file_size < 22:
            raise BridgeError("archive-zip-invalid")

        h = hashlib.sha256()
        while True:
            chunk = fh.read(_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
        archive_sha256 = h.hexdigest()

        fh.seek(0)
        sig = fh.read(4)
        if sig != b"PK\x03\x04":
            raise BridgeError("archive-zip-invalid")

        tail_len = min(file_size, 65557)
        tail_start = file_size - tail_len
        fh.seek(tail_start)
        tail = _read_exact(fh, tail_len)
        eocd_pos = -1
        for i in range(tail_len - 22, -1, -1):
            if struct.unpack_from("<I", tail, i)[0] == _EOCD_SIG:
                comment_len = struct.unpack_from("<H", tail, i + 20)[0]
                if i + 22 + comment_len == tail_len:
                    eocd_pos = i
                    break
        if eocd_pos < 0:
            raise BridgeError("archive-zip-invalid")

        eocd_file_offset = tail_start + eocd_pos
        total_entries = struct.unpack_from("<H", tail, eocd_pos + 10)[0]
        cd_size = struct.unpack_from("<I", tail, eocd_pos + 12)[0]
        cd_offset = struct.unpack_from("<I", tail, eocd_pos + 16)[0]

        if total_entries == 0xFFFF or cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
            if eocd_file_offset < 20:
                raise BridgeError("archive-zip64-invalid")
            fh.seek(eocd_file_offset - 20)
            loc = _read_exact(fh, 20)
            if struct.unpack_from("<I", loc, 0)[0] != _ZIP64_LOC_SIG:
                raise BridgeError("archive-zip64-invalid")
            z64_offset = struct.unpack_from("<Q", loc, 8)[0]
            if z64_offset < 0 or file_size < 56 or z64_offset > file_size - 56:
                raise BridgeError("archive-zip64-invalid")
            fh.seek(z64_offset)
            z64 = _read_exact(fh, 56)
            if struct.unpack_from("<I", z64, 0)[0] != _ZIP64_EOCD_SIG:
                raise BridgeError("archive-zip64-invalid")
            total_entries = struct.unpack_from("<Q", z64, 32)[0]
            cd_size = struct.unpack_from("<Q", z64, 40)[0]
            cd_offset = struct.unpack_from("<Q", z64, 48)[0]

        if (
            total_entries < 2
            or total_entries > _MAX_ENTRIES
            or cd_offset < 0
            or cd_size < 0
            or cd_offset > file_size
            or cd_size > file_size - cd_offset
            or cd_size > _MAX_CD_SIZE
        ):
            raise BridgeError("archive-zip-invalid")

        fh.seek(cd_offset)
        cd = _read_exact(fh, cd_size)

        pos = 0
        archive_info_count = 0
        ctv6_count = 0
        archive_info_bytes: bytes | None = None
        ctv6_bytes: bytes | None = None
        crc_entries_verified = 0
        excluded_covers = 0
        excluded_recycle_bin = 0
        zip_attachments: dict[str, tuple[int, str]] = {}
        seen_names: set[str] = set()

        for _ in range(total_entries):
            if pos + 46 > len(cd) or struct.unpack_from("<I", cd, pos)[0] != _CD_SIG:
                raise BridgeError("archive-zip-invalid")
            flags, method = struct.unpack_from("<HH", cd, pos + 8)
            if flags & 0x0001:
                raise BridgeError("archive-zip-encrypted-not-allowed")
            expected_crc, comp_size, uncomp_size = struct.unpack_from("<III", cd, pos + 16)
            name_len, extra_len, comment_len = struct.unpack_from("<HHH", cd, pos + 28)
            local_offset = struct.unpack_from("<I", cd, pos + 42)[0]
            entry_end = pos + 46 + name_len + extra_len + comment_len
            if entry_end > len(cd):
                raise BridgeError("archive-zip-invalid")

            name_bytes = cd[pos + 46 : pos + 46 + name_len]
            try:
                full_name = name_bytes.decode("utf-8" if (flags & 0x0800) else "cp437", errors="strict")
            except UnicodeDecodeError as exc:
                raise BridgeError("archive-zip-invalid") from exc

            if uncomp_size == 0xFFFFFFFF or comp_size == 0xFFFFFFFF or local_offset == 0xFFFFFFFF:
                ep = pos + 46 + name_len
                ep_end = ep + extra_len
                while ep + 4 <= ep_end:
                    tag, sz = struct.unpack_from("<HH", cd, ep)
                    ep += 4
                    if ep + sz > ep_end:
                        break
                    if tag == 0x0001:
                        zp = ep
                        if uncomp_size == 0xFFFFFFFF and zp + 8 <= ep + sz:
                            uncomp_size = struct.unpack_from("<Q", cd, zp)[0]
                            zp += 8
                        if comp_size == 0xFFFFFFFF and zp + 8 <= ep + sz:
                            comp_size = struct.unpack_from("<Q", cd, zp)[0]
                            zp += 8
                        if local_offset == 0xFFFFFFFF and zp + 8 <= ep + sz:
                            local_offset = struct.unpack_from("<Q", cd, zp)[0]
                        break
                    ep += sz

            pos = entry_end
            normalized = full_name.replace("\\", "/")
            if normalized.startswith("/") or ".." in normalized.split("/") or (len(normalized) >= 2 and normalized[1] == ":"):
                raise BridgeError("archive-zip-path-traversal")

            is_dir = normalized.endswith("/")
            if is_dir:
                continue

            lower_key = normalized.lower()
            if lower_key in seen_names:
                raise BridgeError("archive-zip-duplicate-entry")
            seen_names.add(lower_key)

            if normalized == "ArchiveInfo.json":
                archive_info_count += 1
                if uncomp_size <= 0 or uncomp_size > _MAX_ARCHIVE_INFO_SIZE:
                    raise BridgeError("archive-info-invalid")
                archive_info_bytes, _ = _verify_zip_entry(
                    fh, local_offset, method, comp_size, uncomp_size, expected_crc, _MAX_ARCHIVE_INFO_SIZE, True
                )
                crc_entries_verified += 1
            elif lower_key.endswith(".ctv6") and "/" not in normalized:
                ctv6_count += 1
                if uncomp_size < 512 or uncomp_size > _MAX_CTV6_SIZE:
                    raise BridgeError("archive-ctv6-invalid")
                ctv6_bytes, _ = _verify_zip_entry(
                    fh, local_offset, method, comp_size, uncomp_size, expected_crc, _MAX_CTV6_SIZE, True
                )
                crc_entries_verified += 1
            else:
                _, entry_sha = _verify_zip_entry(
                    fh, local_offset, method, comp_size, uncomp_size, expected_crc, 0, False
                )
                crc_entries_verified += 1
                if lower_key.startswith("citavi attachments/"):
                    sub = normalized[len("Citavi Attachments/") :]
                    sub_lower = sub.lower()
                    if sub_lower.startswith("covers/"):
                        excluded_covers += 1
                    elif sub_lower.startswith("recyclebin/"):
                        excluded_recycle_bin += 1
                    else:
                        if "/" in sub or not sub:
                            raise BridgeError("archive-unexpected-attachment-subpath")
                        zip_attachments[lower_key] = (uncomp_size, entry_sha)

    if archive_info_count != 1 or ctv6_count != 1 or archive_info_bytes is None or ctv6_bytes is None:
        raise BridgeError("archive-structure-invalid")

    return {
        "archive_sha256": archive_sha256,
        "archive_info_bytes": archive_info_bytes,
        "ctv6_bytes": ctv6_bytes,
        "crc_entries_verified": crc_entries_verified,
        "excluded_covers": excluded_covers,
        "excluded_recycle_bin": excluded_recycle_bin,
        "zip_attachments": zip_attachments,
    }


def _parse_address_json(raw: str) -> tuple[int | None, str, str]:
    """Return (linked_resource_type, uri_string, cache_file_path) from Citavi Location.Address JSON."""
    if not raw or not raw.strip():
        return (None, "", "")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BridgeError("archive-invalid-location-address") from exc
    if not isinstance(obj, dict):
        raise BridgeError("archive-invalid-location-address")
    lrt_raw = obj.get("LinkedResourceType")
    if lrt_raw is None:
        lrt = None
    elif isinstance(lrt_raw, int) and not isinstance(lrt_raw, bool):
        lrt = lrt_raw
    else:
        raise BridgeError("archive-invalid-location-address")
    uri = obj.get("UriString")
    cache_path = obj.get("CacheFilePath")
    if cache_path is not None and not isinstance(cache_path, str):
        raise BridgeError("archive-invalid-location-address")
    return (
        lrt,
        uri if isinstance(uri, str) else "",
        cache_path if isinstance(cache_path, str) else "",
    )


def verify_and_write_archive_evidence(
    config: Config,
    archive_path: str | None = None,
    *,
    snapshot_or_plan_path: str | None = None,
    output_path: str | None = None,
    now: datetime | None = None,
    snapshot_fallback_fn=None,
) -> dict:
    """Verify a Citavi .ctv6archive fail-closed and write <archiveEvidence schema="1"> XML atomically."""
    if not config.input_roots:
        raise BridgeError("no-input-roots-configured")

    if archive_path is None or (isinstance(archive_path, str) and not archive_path.strip()):
        raw_arch = config.input_roots[0]
    else:
        cleaned = archive_path.strip()
        if len(cleaned) > 3:
            cleaned = cleaned.rstrip("\\/")
        raw_arch = Path(cleaned)
    if not raw_arch.is_absolute():
        raise BridgeError("archive-path-outside-input-roots")
    arch_candidate = exact_confined(raw_arch, config.input_roots, exists=True)
    if arch_candidate.is_dir():
        try:
            archives = [
                entry
                for entry in arch_candidate.iterdir()
                if not _is_link_or_junction(entry) and entry.is_file() and entry.suffix.lower() == ".ctv6archive"
            ]
            if not archives:
                raise BridgeError("archive-file-not-found")
            archives.sort(key=lambda p: p.stat(follow_symlinks=False).st_mtime, reverse=True)
        except OSError as exc:
            raise BridgeError("archive-file-not-readable") from exc
        arch_file = exact_confined(archives[0], config.input_roots, exists=True)
    elif arch_candidate.is_file():
        arch_file = arch_candidate
    else:
        raise BridgeError("archive-file-not-found")

    if snapshot_or_plan_path:
        raw_target = Path(snapshot_or_plan_path)
        if not raw_target.is_absolute():
            raise BridgeError("snapshot-path-outside-allowed-roots")
        allowed_target_roots = (config.output_root, config.bridge_root, *config.input_roots)
        target_file = exact_confined(raw_target, allowed_target_roots, exists=True)
        if not target_file.is_file():
            raise BridgeError("snapshot-or-plan-not-found")
    else:
        try:
            target_file = _find_latest_snapshot_or_plan(config)
        except BridgeError as exc:
            if exc.code == "no-snapshot-or-plan-found" and snapshot_fallback_fn is not None:
                exported = snapshot_fallback_fn()
                raw_exported = Path(exported)
                if not raw_exported.is_absolute():
                    raise BridgeError("snapshot-path-outside-allowed-roots")
                allowed_target_roots = (config.output_root, config.bridge_root, *config.input_roots)
                target_file = exact_confined(raw_exported, allowed_target_roots, exists=True)
                if not target_file.is_file():
                    raise BridgeError("snapshot-or-plan-not-found")
            else:
                raise

    if output_path:
        raw_out = Path(output_path)
        if not raw_out.is_absolute():
            raise BridgeError("output-path-must-be-absolute")
        out_file = exact_confined(raw_out, config.input_roots, exists=False)
    else:
        safe_proj = re.sub(r"[^A-Za-z0-9._-]+", "-", config.project_name.strip().lower()).strip("-") or "projekt"
        out_file = exact_confined(
            config.input_roots[0] / f"archiv-beleg-{safe_proj}.xml",
            config.input_roots,
            exists=False,
        )

    current_utc = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)

    # 1. Load target snapshot & compute exact CitaviWritePlans.Hash(CitaviExchangeData)
    target_bytes = read_bytes(target_file, 256 * 1024 * 1024)
    snap_bytes, snap_root = _extract_snapshot_element_bytes(target_bytes)
    snapshot_sha256 = hash_dotnet_outer_xml(snap_bytes)

    expected_ref_ids: set[str] = set()
    for ref_el in snap_root.findall("References/Reference"):
        rid = ref_el.get("id", "")
        try:
            parsed = str(uuid.UUID(rid))
        except ValueError as exc:
            raise BridgeError("invalid-snapshot-reference-id") from exc
        if parsed != rid or rid in expected_ref_ids:
            raise BridgeError("invalid-snapshot-reference-id")
        expected_ref_ids.add(rid)

    # 2. Full ZIP/ZIP64 + CRC-32 + SHA-256 scan
    scan = _scan_and_verify_zip(arch_file)

    # 3. Verify ArchiveInfo.json (project name + <24h freshness)
    try:
        info_obj = json.loads(scan["archive_info_bytes"].decode("utf-8-sig", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BridgeError("archive-info-invalid") from exc
    if not isinstance(info_obj, dict):
        raise BridgeError("archive-info-invalid")
    orig_name = info_obj.get("OriginalProjectName")
    arch_dt_str = info_obj.get("ArchiveDateTime")
    if not isinstance(orig_name, str) or not isinstance(arch_dt_str, str):
        raise BridgeError("archive-info-invalid")
    if orig_name != config.project_name:
        raise BridgeError("archive-project-name-mismatch")
    archive_created_utc, archive_sub_us_digit = _parse_iso_utc_with_ticks(arch_dt_str)
    if archive_created_utc > current_utc or (current_utc - archive_created_utc) >= _ARCHIVE_MAX_AGE:
        raise BridgeError("archive-evidence-stale")

    # 4. Extract .ctv6 to temp file, open strictly read-only, verify Reference & Location tables
    tmp_db_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="citavi-arch-", suffix=".ctv6")
        tmp_db_path = Path(tmp_name)
        try:
            os.write(fd, scan["ctv6_bytes"])
        finally:
            os.close(fd)

        conn = sqlite3.connect(f"{tmp_db_path.as_uri()}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA query_only = ON")
            cur = conn.cursor()

            # Reference.ID 1:1 check
            actual_ref_ids: set[str] = set()
            for (raw_id,) in cur.execute("SELECT ID FROM Reference"):
                rid = _parse_sqlite_guid(raw_id)
                if rid in actual_ref_ids:
                    raise BridgeError("archive-duplicate-reference-id")
                actual_ref_ids.add(rid)

            if actual_ref_ids != expected_ref_ids:
                raise BridgeError("archive-reference-ids-mismatch")

            # Location table check
            db_locations: dict[str, tuple[str, str]] = {}
            db_att_loc_ids: set[str] = set()
            for raw_lid, raw_rid, raw_addr in cur.execute("SELECT ID, ReferenceID, Address FROM Location"):
                lid = _parse_sqlite_guid(raw_lid)
                if lid in db_locations:
                    raise BridgeError("archive-duplicate-location-id")
                lrid = _parse_sqlite_guid(raw_rid) if raw_rid is not None else ""
                if lrid and lrid not in actual_ref_ids:
                    raise BridgeError("archive-orphan-location-reference")
                addr = raw_addr if isinstance(raw_addr, str) else ""
                db_locations[lid] = (lrid, addr)
                lrt, _, _ = _parse_address_json(addr)
                if lrt in (1, 2):
                    db_att_loc_ids.add(lid)
                elif lrt not in (None, 0, 5):
                    raise BridgeError("archive-unsupported-location-type")
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BridgeError("archive-sqlite-read-failed") from exc
    finally:
        if tmp_db_path is not None and tmp_db_path.exists():
            try:
                tmp_db_path.unlink()
            except OSError:
                pass

    # 5. Bidirectional Snapshot Location <-> SQLite Location <-> ZIP Citavi Attachments/ <-> CacheFilePath SHA-256
    snap_loc_ids: set[str] = set()
    expected_att_locs: dict[str, tuple[str, int, str]] = {}
    excluded_library_locations = 0
    excluded_web_locations = 0

    for loc_el in snap_root.findall("Locations/Location"):
        lid = loc_el.get("id", "")
        if not lid or lid in snap_loc_ids:
            raise BridgeError("archive-location-mismatch")
        snap_loc_ids.add(lid)
        exp_rid = (loc_el.findtext("ReferenceID") or "").strip()
        db_loc = db_locations.get(lid)
        if db_loc is None or (exp_rid and db_loc[0] != exp_rid):
            raise BridgeError("archive-location-mismatch")
        snap_addr = loc_el.findtext("Address") or ""
        lrt, local_uri, cache_path = _parse_address_json(snap_addr)
        if config.project_type == "DesktopSQLite" and lrt in (1, 2):
            db_kind, db_name, _ = _parse_address_json(db_loc[1])
            if (lrt != 1 or db_kind != 1 or not local_uri or Path(local_uri).name != local_uri
                    or ":" in local_uri or local_uri.endswith((".", " ")) or local_uri != db_name):
                raise BridgeError("archive-attachment-mapping-mismatch")
            from .safety import exact_canonical_child
            local = exact_canonical_child(Path(config.project_path).parent, "Citavi Attachments", local_uri, must_exist=True)
            if cache_path and Path(cache_path) != local:
                raise BridgeError("archive-attachment-mapping-mismatch")
            cache_path = str(local)
        if lrt in (1, 2):
            expected_att_locs[lid] = (exp_rid, lrt, cache_path)
        elif lrt is None or lrt == 0:
            excluded_library_locations += 1
        elif lrt == 5:
            excluded_web_locations += 1
        else:
            raise BridgeError("archive-unsupported-location-type")

    if set(db_locations.keys()) != snap_loc_ids:
        raise BridgeError("archive-location-mismatch")
    if db_att_loc_ids != set(expected_att_locs.keys()):
        raise BridgeError("archive-attachment-mapping-mismatch")

    zip_attachments: dict[str, tuple[int, str]] = scan["zip_attachments"]
    claimed_members: set[str] = set()

    for lid, (_, snap_lrt, cache_path) in expected_att_locs.items():
        _, db_addr = db_locations[lid]
        db_lrt, db_uri, _ = _parse_address_json(db_addr)
        if (
            db_lrt not in (1, 2)
            or not db_uri
            or "/" in db_uri
            or "\\" in db_uri
            or db_uri in (".", "..")
            or Path(db_uri).name != db_uri
        ):
            raise BridgeError("archive-attachment-mapping-mismatch")
        member_key = f"citavi attachments/{db_uri}".lower()
        zip_info = zip_attachments.get(member_key)
        if zip_info is None or zip_info[0] <= 0:
            raise BridgeError("archive-attachment-missing-in-zip")
        if member_key in claimed_members:
            raise BridgeError("archive-attachment-duplicate-mapping")
        claimed_members.add(member_key)

        if not cache_path or not cache_path.strip():
            # Uncached Citavi Cloud attachment (snapshot LinkedResourceType==2 without local CacheFilePath yet):
            # 1:1 SQLite-to-ZIP presence, non-empty size, and ZIP CRC32 are already verified above.
            if snap_lrt != 2:
                raise BridgeError("archive-cache-path-missing")
        else:
            cache_file = _validate_safe_local_cache_file(cache_path)
            cache_ext = cache_file.suffix
            arch_ext = Path(db_uri).suffix
            if cache_ext and cache_ext.lower() != arch_ext.lower():
                raise BridgeError("archive-attachment-extension-mismatch")
            cache_sha = _stream_file_sha256(cache_file)
            if cache_sha.lower() != zip_info[1].lower():
                raise BridgeError("archive-attachment-sha256-mismatch")

    if claimed_members != set(zip_attachments.keys()):
        raise BridgeError("archive-extra-unclaimed-attachment")

    # 6. Write <archiveEvidence schema="1"> atomically with strict UTC 'Z' timestamps (preserving .NET 7th tick digit)
    archive_created_str = _format_utc_z(archive_created_utc, archive_sub_us_digit)
    inspected_str = _format_utc_z(current_utc)
    sorted_ref_ids = sorted(expected_ref_ids)

    attrs = {
        "schema": "1",
        "projectKey": config.project_key,
        "projectName": config.project_name,
        "projectPath": config.project_path,
        "archivePath": str(arch_file),
        "archiveSha256": scan["archive_sha256"],
        "archiveCreatedUtc": archive_created_str,
        "inspectedUtc": inspected_str,
        "snapshotSha256": snapshot_sha256,
        "referenceCount": str(len(sorted_ref_ids)),
        "referenceIdsVerified": "true",
        "attachmentMappingVerified": "true",
        "crcVerified": "true",
        "crcEntriesVerified": str(scan["crc_entries_verified"]),
        "attachmentsVerified": str(len(claimed_members)),
        "excludedCovers": str(scan["excluded_covers"]),
        "excludedRecycleBin": str(scan["excluded_recycle_bin"]),
        "excludedLibraryLocations": str(excluded_library_locations),
        "excludedWebLocations": str(excluded_web_locations),
    }
    attr_text = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
    ref_lines = "".join(f'<reference id={quoteattr(rid)} />' for rid in sorted_ref_ids)
    evidence_xml = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f"<archiveEvidence {attr_text}><references>{ref_lines}</references></archiveEvidence>"
    ).encode("utf-8")

    out_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_file.parent / f".{out_file.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp_out.open("xb") as fh:
            fh.write(evidence_xml)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_out, out_file)
    finally:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass

    return {
        "evidence_path": str(out_file),
        "archive_path": str(arch_file),
        "target_snapshot_or_plan_path": str(target_file),
        "archive_sha256": scan["archive_sha256"],
        "snapshot_sha256": snapshot_sha256,
        "archive_created_utc": archive_created_str,
        "inspected_utc": inspected_str,
        "reference_count": len(sorted_ref_ids),
        "crc_entries_verified": scan["crc_entries_verified"],
        "attachments_verified": len(claimed_members),
        "excluded_covers": scan["excluded_covers"],
        "excluded_recycle_bin": scan["excluded_recycle_bin"],
        "excluded_library_locations": excluded_library_locations,
        "excluded_web_locations": excluded_web_locations,
        "reference_ids_verified": True,
        "attachment_mapping_verified": True,
        "crc_verified": True,
    }
