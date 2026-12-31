"""Double-gated 2-step planned write transport for bruecke-10.1 (Stufe 2d).

Enforces every Citavi safety boundary:
- Separate from read-only FileClient; refuses all operations unless write_mode is
  explicitly authorized in ALLOWED_WRITE_MODES.
- Zero delete operations (strict allowlist matching WritePlans.cs non-delete ops).
- Mandatory 2-step flow: prepare-write-plan -> apply-write-plan
  (verifying SHA-256 of the immutable plan + <24h archiveEvidence in Cloud modes)
  -> separate explicit save.
- Zero automatic retries; failed-or-unknown stays honest; remoteVerified=false in Cloud.
- Full ClientLock + manifest recheck + pre_publish_check under acquired lock.
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
import time
import uuid
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from xml.sax.saxutils import quoteattr

from . import archive_wait
from .changes import linked_changes, previous_values, undo_call
from .client import read_reply_xml
from .config import BRIDGE_RELEASE, Config
from .execution import Execution, current_execution, record
from .hints import hint_for_code
from .safety import (
    BridgeError,
    ClientLock,
    _validate_control_error_value,
    cancel_before_claim,
    confined,
    exact_canonical_child,
    exact_confined,
    format_error_envelope,
    publish_new,
    read_bytes,
    strict_json,
    xml,
)

ALLOWED_WRITE_MODES = frozenset({"CloudTestWrites", "CloudOriginalWrites", "LocalWrites"})
CLOUD_WRITE_MODES = ALLOWED_WRITE_MODES
WRITE_PROTOCOL_OPERATIONS = frozenset({
    "prepare-write-plan",
    "apply-write-plan",
    "save",
    "compare-write-state",
    "rebaseline-write-state",
    "create-archive",
})

# Exact non-delete planned operations supported by bruecke-10.1 WritePlans.cs:15.
# Only merge-persons(deleteEmptySource=true) may delete an explicitly empty source person;
# undo-composite may only remove metadata-only references created by its own composite-plan.
ALLOWED_PLAN_OPERATIONS = frozenset({
    "apply-batch",
    "create-category-paths",
    "assign-categories",
    "rename-categories",
    "create-categories",
    "assign-categories-batch",
    "composite-plan",
    "undo-composite",
    "import-record",
    "remove-attachment",
    "create-person",
    "rename-person",
    "replace-reference-persons",
    "merge-persons",
    "set-publishers", "edit-periodicals", "create-periodical", "set-person-sex",
    "merge-periodicals",
    "set-reference-periodical",
    "set-reference-series",
    "set-parent-reference",
    "convert-commentary",
    "change-reference-type",
    "undo",
    "undo-persons",
    "undo-relations",
    "create-knowledge-item",
    "update-knowledge-item",
    "add-pdf-highlight",
    "undo-knowledge",
    "reorder-categories",
    "reorder-organizer",
    "add-subheading",
    "set-citation-style",
    "assign-groups",
    "assign-keywords",
    "add-reference-link",
    "add-task",
    "update-task",
    "add-saved-search",
    "undo-organize",
})

# How long the bridge window waits for the person before it treats the plan as declined. The macro accepts 10 to 120.
DECISION_SECONDS = 120

_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_XML_DECL_RE = re.compile(r"^\s*(?:<\?xml\s+[^?]*\?>\s*)?", re.DOTALL)
_ARCHIVE_MAX_AGE = timedelta(hours=24)


def strip_xml_prolog(data: bytes) -> bytes:
    """Return UTF-8 bytes of the root element without BOM/XML declaration, preserving wire character refs."""
    text = data.decode("utf-8-sig", errors="strict")
    stripped = _XML_DECL_RE.sub("", text, count=1).strip()
    return stripped.encode("utf-8")


def _escape_dotnet_text(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_dotnet_attr(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("\r", "&#xD;")
        .replace("\n", "&#xA;")
    )


def _is_self_closing_start_tag(raw: bytes, start_offset: int) -> bool:
    """Inspect raw UTF-8 XML bytes at an element start offset to distinguish <x/> from <x></x>."""
    i = start_offset
    n = len(raw)
    quote = 0
    while i < n:
        b = raw[i]
        if quote:
            if b == quote:
                quote = 0
        else:
            if b in (34, 39):  # " or '
                quote = b
            elif b == 62:  # '>'
                return i > start_offset and raw[i - 1] == 47  # '/'
        i += 1
    return False


def dotnet_outer_xml_bytes(data: bytes) -> bytes:
    """Reproduce .NET XmlDocument(PreserveWhitespace=true).DocumentElement.OuterXml as UTF-8 bytes.

    Matches CitaviWritePlans.Hash(plan.DocumentElement) in bruecke-10.1 bit-for-bit,
    including literal CR/LF/TAB in text nodes, &#xD;/&#xA; in double-quoted attributes,
    `<tag />` for self-closing empty elements, and `<tag></tag>` for explicit empty elements.
    """
    # Validate strict UTF-8 and reject DTD/entity declarations first.
    xml(data, 64 * 1024 * 1024)
    out: list[str] = []
    # Stack entries: [name, start_byte_offset, has_children, open_tag_closed]
    stack: list[list] = []
    in_cdata = False

    parser = expat.ParserCreate("utf-8")
    parser.ordered_attributes = True

    def _close_parent_open_tag() -> None:
        if stack and not stack[-1][3]:
            out.append(">")
            stack[-1][3] = True
            stack[-1][2] = True

    def start_element(name: str, attrs: list[str]) -> None:
        _close_parent_open_tag()
        start_idx = parser.CurrentByteIndex
        parts = ["<", name]
        for idx in range(0, len(attrs), 2):
            parts.append(" ")
            parts.append(attrs[idx])
            parts.append('="')
            parts.append(_escape_dotnet_attr(attrs[idx + 1]))
            parts.append('"')
        out.append("".join(parts))
        stack.append([name, start_idx, False, False])

    def end_element(name: str) -> None:
        _, start_idx, has_children, open_closed = stack.pop()
        if not has_children and not open_closed:
            if _is_self_closing_start_tag(data, start_idx):
                out.append(" />")
            else:
                out.append(f"></{name}>")
        else:
            out.append(f"</{name}>")

    def char_data(text: str) -> None:
        if not stack:
            return
        _close_parent_open_tag()
        out.append(text if in_cdata else _escape_dotnet_text(text))

    def comment(text: str) -> None:
        if not stack:
            return
        _close_parent_open_tag()
        out.append(f"<!--{text}-->")

    def proc_instr(target: str, pi_data: str) -> None:
        if not stack:
            return
        _close_parent_open_tag()
        out.append(f"<?{target} {pi_data}?>" if pi_data else f"<?{target}?>")

    def start_cdata() -> None:
        nonlocal in_cdata
        if not stack:
            return
        _close_parent_open_tag()
        out.append("<![CDATA[")
        in_cdata = True

    def end_cdata() -> None:
        nonlocal in_cdata
        if not stack:
            return
        out.append("]]>")
        in_cdata = False

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = char_data
    parser.CommentHandler = comment
    parser.ProcessingInstructionHandler = proc_instr
    parser.StartCdataSectionHandler = start_cdata
    parser.EndCdataSectionHandler = end_cdata
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise BridgeError("invalid-utf8-xml") from exc
    return "".join(out).encode("utf-8")


def hash_xml_element_bytes(element_bytes: bytes) -> str:
    return hashlib.sha256(element_bytes).hexdigest()


def hash_dotnet_outer_xml(data: bytes) -> str:
    """Compute the exact SHA-256 matching CitaviWritePlans.Hash(plan.DocumentElement)."""
    return hashlib.sha256(dotnet_outer_xml_bytes(data)).hexdigest()


def _parse_utc_timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("empty")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.utcoffset() is None or dt.utcoffset().total_seconds() != 0:
        raise ValueError("non-utc")
    return dt.astimezone(timezone.utc)


def validate_archive_evidence(
    evidence_bytes: bytes,
    config: Config,
    *,
    now: datetime | None = None,
) -> bytes:
    """Validate <archiveEvidence> XML against project identity and <24h UTC freshness; return outer element bytes."""
    root = xml(evidence_bytes, 1024 * 1024)
    if (
        root.tag != "archiveEvidence"
        or root.get("schema") != "1"
        or root.get("projectKey") != config.project_key
        or root.get("projectName") != config.project_name
        or not config.same_project(root.get("projectPath", ""))
        or root.get("referenceIdsVerified") != "true"
        or root.get("attachmentMappingVerified") != "true"
        or root.get("crcVerified") != "true"
    ):
        raise BridgeError("archive-evidence-invalid")

    current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    try:
        created = _parse_utc_timestamp(root.get("archiveCreatedUtc", ""))
        inspected = _parse_utc_timestamp(root.get("inspectedUtc", ""))
    except ValueError as exc:
        raise BridgeError("archive-evidence-stale") from exc

    if (
        created > current
        or inspected > current
        or inspected < created
        or (current - created) >= _ARCHIVE_MAX_AGE
        or (current - inspected) >= _ARCHIVE_MAX_AGE
    ):
        raise BridgeError("archive-evidence-stale")

    return strip_xml_prolog(evidence_bytes)


def _build_command_bytes(attrs: dict[str, str], child_fragments: tuple[bytes, ...] = ()) -> bytes:
    attr_text = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
    if not child_fragments:
        return f'<?xml version="1.0" encoding="utf-8"?><command {attr_text} />'.encode("utf-8")
    parts = [f'<?xml version="1.0" encoding="utf-8"?><command {attr_text}>'.encode("utf-8")]
    parts.extend(child_fragments)
    parts.append(b"</command>")
    return b"".join(parts)


def _parse_tri_bool(raw: str | None, *, default_when_absent: bool | None) -> bool | None:
    if raw is None or raw == "":
        return default_when_absent
    low = raw.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return None


def _parse_non_negative_int(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    cleaned = raw.strip()
    if not cleaned.isdigit():
        return None
    return int(cleaned)


def _parse_drift(node: ET.Element, context: dict) -> dict:
    def invalid():
        raise BridgeError("invalid-bridge-error-format", "failed-or-unknown", **context)

    kinds = ("added", "removed", "modified")
    count_keys = {k + "Count" for k in kinds}
    id_keys = {k + "Ids" for k in kinds}
    if set(node.attrib) != count_keys or (node.text or "").strip() or (node.tail or "").strip():
        invalid()
    summary: dict = {k + "_count": _parse_non_negative_int(node.get(k + "Count")) for k in kinds}
    if None in summary.values():
        invalid()
    summary.update(added_ref_ids=[], removed_ref_ids=[], modified_refs=[], changed_sections=[])
    for ch in node:
        if (len(ch) and ch.tag != "changedSection") or (ch.text or "").strip() or (ch.tail or "").strip():
            invalid()
        attrs = set(ch.attrib)
        if ch.tag in ("addedRef", "removedRef") and attrs == {"id"} and ch.get("id"):
            summary[ch.tag[:-3] + "_ref_ids"].append(ch.attrib["id"])
        elif ch.tag == "modifiedRef" and ch.get("id") and attrs <= {"id", "fields", "metadataOnly"}:
            fields = [f for f in ch.get("fields", "").split(",") if f]
            flag = ch.get("metadataOnly", "false")
            if flag not in ("true", "false") or (
                flag == "true" and (not fields or not set(fields) <= {"ModifiedOn", "ModifiedBy"})
            ):
                invalid()
            summary["modified_refs"].append({
                "id": ch.attrib["id"], "fields": fields, "metadata_only": flag == "true",
            })
        elif ch.tag == "changedSection" and ch.get("name") and attrs <= ({"name", "reason"} | count_keys | id_keys):
            section: dict = {"name": ch.attrib["name"]}
            if "reason" in attrs:
                if ch.get("reason") == "section-structure" and not (attrs & id_keys):
                    pass
                elif section["name"] != "CitaviExchangeData" or ch.get("reason") not in {
                    "export-attributes", "section-order", "export-structure", "summary-unavailable"
                }:
                    invalid()
                section["reason"] = ch.get("reason")
            total = 0
            for kind in kinds:
                ids = ch.get(kind + "Ids", "").split(",") if ch.get(kind + "Ids") else []
                count = _parse_non_negative_int(ch.get(kind + "Count", str(len(ids))))
                if count is None or count < len(ids) or "" in ids or len(set(ids)) != len(ids):
                    invalid()
                total += len(ids)
                section[kind + "_ids"] = ids
                section[kind + "_count"] = count
            if total > 25:
                invalid()
            section["truncated"] = total < sum(section[k + "_count"] for k in kinds)
            if len(ch):
                if (section.get("reason") == "section-structure" and total == 0 and len(ch) == 1
                        and ch[0].tag == "detail"):
                    item = ch[0]
                    if (len(item) or set(item.attrib) != {"element", "before", "after"}
                            or (item.text or "").strip() or (item.tail or "").strip()
                            or not item.attrib["element"]
                            or any(len(v) > 256 for v in item.attrib.values())):
                        invalid()
                    section["detail"] = {
                        "element": item.attrib["element"],
                        "before": item.attrib["before"],
                        "after": item.attrib["after"],
                    }
                elif (section.get("reason") == "export-attributes" and total == 0
                        and 1 <= len(ch) <= 10 and all(item.tag == "detail" for item in ch)):
                    details = []
                    for item in ch:
                        if (len(item) or set(item.attrib) != {"element", "before", "after"}
                                or (item.text or "").strip() or (item.tail or "").strip()
                                or not item.attrib["element"]
                                or any(len(v) > 256 for v in item.attrib.values())):
                            invalid()
                        details.append({
                            "element": item.attrib["element"],
                            "before": item.attrib["before"],
                            "after": item.attrib["after"],
                        })
                    section["details"] = details
                else:
                    links = []
                    expected = {value: kind for kind in kinds for value in section[kind + "_ids"]}
                    if len(expected) != total or len(ch) != total or "reason" in section:
                        invalid()
                    for item in ch:
                        if (item.tag != "link" or len(item) or set(item.attrib) != {"parentId", "before", "after"}
                                or (item.text or "").strip() or (item.tail or "").strip()):
                            invalid()
                        parent = item.attrib["parentId"]
                        kind = expected.pop(parent, None)
                        before = item.attrib["before"].split(";") if item.attrib["before"] else []
                        after = item.attrib["after"].split(";") if item.attrib["after"] else []
                        if (before == after or kind != ("added" if not before else "removed" if not after else "modified")
                                or any(not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", i)
                                       for i in [parent, *before, *after])):
                            invalid()
                        links.append({"parent_id": parent, "before": before, "after": after})
                    section["links"] = links
            summary["changed_sections"].append(section)
        else:
            invalid()
    for kind, key in (("modified", "modified_refs"), ("added", "added_ref_ids"), ("removed", "removed_ref_ids")):
        shown = len(summary[key])
        if shown > 50 or shown > summary[kind + "_count"]:
            invalid()
        summary[kind + "_shown"] = shown
        summary[kind + "_omitted"] = summary[kind + "_count"] - shown
        summary[kind + "_truncated"] = summary[kind + "_omitted"] > 0
    summary["truncated"] = any(summary[k + "_truncated"] for k in kinds) or any(
        section["truncated"] for section in summary["changed_sections"]
    )
    if not any(summary[k + "_count"] for k in kinds):
        causes = {"section-structure": "Abschnittsstruktur oder Kennungen weichen ab.",
                  "export-attributes": "Die Kopfdaten des Projektexports weichen ab.",
                  "section-order": "Die Abschnitte des Projektexports stehen in anderer Reihenfolge.",
                  "export-structure": "Die XML-Struktur oder Versionsangabe des Exports weicht ab.",
                  "summary-unavailable": "Der Vergleich konnte die Abweichung nicht weiter aufschlüsseln."}
        def _fmt_sec(sec: dict) -> str:
            if "reason" not in sec:
                return "Abschnitt geändert: " + sec["name"]
            base = sec["name"] + " – " + causes[sec["reason"]]
            if sec.get("details"):
                parts = [f"{d['element']}: '{d['before']}' -> '{d['after']}'" for d in sec["details"]]
                return f"{base} ({', '.join(parts)})"
            if sec.get("detail"):
                d = sec["detail"]
                return f"{base} ({d['element']}: '{d['before']}' -> '{d['after']}')"
            return base

        reasons = [_fmt_sec(sec) for sec in summary["changed_sections"]]
        summary["explanation"] = " ".join(reasons) or (
            "Kein einzelner Titel als geändert ausgewiesen. Der Prüfstand wurde nicht bestätigt. "
            "Sicherungsjournal und Projektzustand vor dem Neuabgleich prüfen.")
    # Do not infer a metadata-only project diff from a capped sample of references.
    summary["metadata_only"] = (
        not summary["changed_sections"] and not summary["added_count"] and not summary["removed_count"]
        and not summary["added_ref_ids"] and not summary["removed_ref_ids"]
        and 0 < summary["modified_count"] == len(summary["modified_refs"])
        and all(ref["metadata_only"] for ref in summary["modified_refs"])
    )
    return summary


def _composite_steps(raw: str) -> list[dict]:
    from .write_proposals import _COMPOSITE_STEP_OPS

    entries = raw.split(",")
    if not 1 <= len(entries) <= 15:
        raise BridgeError("invalid-bridge-error-format", "failed-or-unknown")
    steps = []
    for index, entry in enumerate(entries):
        op, _, status = entry.partition(":")
        if op not in _COMPOSITE_STEP_OPS | {"set-publishers"} or status not in {"applied", "open", "rolled-back", "not-started", "rejected"}:
            raise BridgeError("invalid-bridge-error-format", "failed-or-unknown")
        steps.append({"index": index, "operation": op, "status": status})
    return steps


def _extract_bridge_apply_meta(result: ET.Element, *, plan_sdk_save: bool | None) -> dict:
    """Extract typed upload-save, verification-scope, compensation, and native journal fields from bridge result."""
    meta: dict = {}
    state = (result.get("state") or "").strip()
    if state:
        meta["bridge_state"] = state
    raw_upload_count = result.get("sdkUploadSaveCount")
    if raw_upload_count is not None and raw_upload_count != "":
        meta["sdk_upload_save_count"] = _parse_non_negative_int(raw_upload_count)
    raw_upload_outcome = (result.get("uploadOutcome") or "").strip()
    if raw_upload_outcome:
        meta["upload_outcome"] = raw_upload_outcome
    comp = (result.get("postDiffCompensation") or "").strip()
    if comp:
        meta["post_diff_compensation"] = comp
    native_req = (result.get("nativeRequestId") or "").strip()
    if native_req:
        meta["native_request_id"] = native_req
    plan_journal = (result.get("planJournal") or "").strip()
    if plan_journal:
        meta["plan_journal"] = plan_journal
    if plan_sdk_save is not None:
        meta["sdk_save_during_apply"] = plan_sdk_save
    return meta


_CATALOGUE_PLANS = ("set-publishers", "edit-periodicals", "create-periodical", "set-person-sex")


def _series_details(result) -> dict:
    """Series the plan assigned, and what an undo did with the series the plan had created."""
    details = {}
    if result.get("seriesTitleId"):
        details["series_title_id"] = result.get("seriesTitleId")
        details["series_created"] = result.get("seriesCreated") == "true"
    removed = result.get("removedSeriesTitleIds") or result.get("removedSeriesTitleId")
    if removed:
        details["removed_series_title_ids"] = removed.split(",")
    remaining = result.get("remainingSeriesTitleIds") or result.get("remainingSeriesTitleId")
    if remaining:
        details["remaining_series_title_ids"] = remaining.split(",")
    return details


def _remaining_import_details(result) -> dict:
    """Persons, publishers, periodicals and series an undone import had created. The bridge leaves them in the project."""
    raw = result.get("remainingImportedEntities") or ""
    entities = [dict(zip(("section", "id"), item.split(":", 1))) for item in raw.split(",") if ":" in item]
    if not entities:
        return {}
    return {"remaining_imported_entities": entities,
            "remaining_imported_entities_note": "Der Titel ist entfernt. Personen, Verlage, Zeitschriften oder Reihen, die der Import neu "
                                                "angelegt hat, bleiben im Projekt, weil sie anderswo verwendet sein können. "
                                                "Unbenutzte löscht die Person bei Bedarf in Citavi."}


def _attachment_details(result: ET.Element) -> dict | None:
    item = result.find("attachment")
    if item is None:
        return None
    before = _parse_non_negative_int(item.get("sourceBytes") or "")
    after = _parse_non_negative_int(item.get("citaviBytes") or "")
    warning = None
    if not before or after is None:
        warning = "Die Dateigrösse im Citavi-Cache konnte nicht verglichen werden."
    elif abs(before - after) * 5 >= before:
        warning = f"Die Dateigrösse im Citavi-Cache weicht um mindestens 20 % ab ({before} → {after} Bytes)."
    return {"file_name": item.get("fileName"), "location_id": item.get("locationId"),
            "source_bytes": before, "citavi_bytes": after, "measurement": "local-sdk-cache",
            "size_warning": warning}


def _build_apply_verification(result: ET.Element) -> dict:
    """Map bruecke-10.1 diffVerified / highlightDiffVerified attributes to typed verification fields."""
    # A missing value is unknown. Only an explicit "true" from the bridge confirms the comparison.
    diff_verified = _parse_tri_bool(result.get("diffVerified"), default_when_absent=None)
    highlight_diff_verified = _parse_tri_bool(result.get("highlightDiffVerified"), default_when_absent=None)
    warnings: list[str] = []
    if diff_verified is False:
        scope = "unverified"
        warnings.append("Bruecke meldet diffVerified=false: Nachher-Diff konnte nicht vollstaendig verifiziert werden.")
    elif diff_verified is None or highlight_diff_verified is None:
        scope = "unknown"
        warnings.append("Verifikationsstatus der Bruecke (diffVerified/highlightDiffVerified) ist unbekannt.")
    elif highlight_diff_verified is False:
        scope = "partial-highlight-unexported"
        warnings.append("Bruecke meldet highlightDiffVerified=false: PDF-Markierung im Snapshot-Export nicht vollstaendig verifizierbar.")
    else:
        scope = "full"
    return {
        "diff_verified": diff_verified,
        "highlight_diff_verified": highlight_diff_verified,
        "verification_scope": scope,
        "verification_warnings": warnings,
    }


def _control_save_warning(sdk_save_during_apply: bool | None) -> str | None:
    if sdk_save_during_apply is True:
        return (
            "Achtung: Dieser Plan fuehrt bereits waehrend apply_write_plan interne SDK-Speichervorgaenge "
            "(PDF-Upload) aus; nach apply_write_plan ist zusaetzlich ein abschliessendes save_project erforderlich."
        )
    if sdk_save_during_apply is None:
        return (
            "Hinweis: sdkSaveDuringApply im Schreibplan ist unbekannt; vor apply_write_plan manuell pruefen, "
            "ob interne SDK-Speichervorgaenge ausgeloest werden."
        )
    return None


class PlanWriteTransport:
    """Strictly double-gated 2-step planned write client for bruecke-10.1."""

    def __init__(
        self,
        config: Config,
        *,
        write_mode: str = "readonly",
        lock_wait_seconds: float | None = None,
        pre_publish_check=None,
        activation_lock_path: Path | None = None,
        setup_lock_path: Path | None = None,
        now_fn=None,
    ):
        self.config = config
        self.write_mode = write_mode
        self.lock_wait_seconds = (
            min(float(config.timeout_seconds), 10.0) if lock_wait_seconds is None else float(lock_wait_seconds)
        )
        self.pre_publish_check = pre_publish_check
        self.activation_lock_path = activation_lock_path
        self.setup_lock_path = setup_lock_path
        self._now = now_fn or (lambda: datetime.now(timezone.utc))

    def _require_write_authorized(self) -> None:
        if self.write_mode not in ALLOWED_WRITE_MODES:
            raise BridgeError("write-mode-not-authorized")
        if self.write_mode == "LocalWrites":
            if self.config.project_type != "DesktopSQLite":
                raise BridgeError("write-mode-project-type-mismatch")
            from .safety import local_project
            local_project(self.config.project_path, self.config.bridge_root.parent)
        elif self.config.project_type != "DesktopCloud":
            raise BridgeError("write-mode-project-type-mismatch")

    @property
    def session_dir(self) -> Path:
        try:
            resolved = exact_canonical_child(self.config.bridge_root, self.config.session, must_exist=True)
        except (FileNotFoundError, BridgeError, OSError) as exc:
            raise BridgeError("session-directory-changed") from exc
        if resolved != self.config.bridge_root / self.config.session or not resolved.is_dir():
            raise BridgeError("session-directory-changed")
        return resolved

    def check_manifest(self):
        c, folder = self.config, self.session_dir
        try:
            path = exact_canonical_child(folder, "manifest.xml", must_exist=True)
        except (FileNotFoundError, BridgeError, OSError) as exc:
            raise BridgeError("manifest-binding-mismatch") from exc
        m = xml(read_bytes(path, 64 * 1024))
        expected = {
            "version": "6",
            "attemptProtocol": "1",
            "implementationVersion": c.implementation_version,
            "state": "open",
            "session": c.session,
            "projectKey": c.project_key,
            "projectName": c.project_name,
            "projectType": c.project_type,
            "processId": str(c.process_id),
            "startedUtc": c.started_utc,
        }
        if (
            m.tag != "bridge"
            or any(m.get(k) != v for k, v in expected.items())
            or not c.same_project(m.get("projectPath", ""))
            or not Path(m.get("directory", "")).is_absolute()
            or os.path.normcase(m.get("directory", "")) != os.path.normcase(str(folder))
        ):
            raise BridgeError("manifest-binding-mismatch")
        if m.get("planProtocol") != "1" or m.get("cloudMode") != self.write_mode:
            raise BridgeError("write-mode-manifest-mismatch")
        return m

    def _reply(self, path: Path, request_id: str, attempt_id: str, parsed=None):
        result = parsed if parsed is not None else read_reply_xml(path, self.session_dir)
        c = self.config
        if (
            result.tag != "result"
            or result.get("requestId") != request_id
            or result.get("attemptId") != attempt_id
            or result.get("session") != c.session
            or result.get("projectKey") != c.project_key
            or not c.same_project(result.get("projectPath", ""))
        ):
            raise BridgeError("response-binding-mismatch", "failed-or-unknown")
        return result

    def _read_confined_input(self, value: str, suffix: str, limit: int) -> bytes:
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise BridgeError("absolute-input-path-required")
        try:
            path = confined(Path(value), self.config.input_roots + (self.config.output_root,))
        except FileNotFoundError as exc:
            raise BridgeError("invalid-input-file") from exc
        if path.suffix.lower() != suffix or not path.is_file() or path.is_relative_to(self.config.bridge_root):
            raise BridgeError("invalid-input-file")
        return read_bytes(path, limit)

    def _execute_write_op(
        self,
        operation: str,
        extra_attrs: dict[str, str],
        child_fragments: tuple[bytes, ...] = (),
        *,
        timeout_override: float | None = None,
        decision_seconds: int = 0,
        plan_operation: str | None = None,
        plan_sdk_save: bool | None = None,
        on_publish=None,
    ):
        self._require_write_authorized()
        if operation not in WRITE_PROTOCOL_OPERATIONS:
            raise BridgeError("operation-not-allowed-in-write-plan")
        self.check_manifest()
        effective_timeout = max(float(self.config.timeout_seconds), float(timeout_override)) if timeout_override else float(self.config.timeout_seconds)
        folder = self.session_dir
        lock_path = confined(folder / "client.lock", (folder,), exists=False)
        archive_wait.require_idle(self.config)
        with ClientLock(lock_path, wait_seconds=self.lock_wait_seconds):
            manifest = self.check_manifest()
            # Plans may contain embedded highlights. Leave comparison and pending saves available.
            if (operation in {"create-archive", "prepare-write-plan", "apply-write-plan"}
                    and manifest.get("bridgeVersion") != BRIDGE_RELEASE):
                raise BridgeError("pdf-gate-version-mismatch", "rejected-before-mutation")
            request_id, attempt_id = uuid.uuid4().hex, uuid.uuid4().hex
            for suffix in (
                ".request.xml", ".claimed.xml", ".response.xml", ".journal.xml",
                ".write-plan.xml", ".plan-before.snapshot.xml", ".rebaseline-snapshot.xml",
                ".request.xml.cancelled",
            ):
                if (folder / (request_id + suffix)).exists():
                    raise BridgeError("request-id-collision")
            receipt = folder / (attempt_id + ".duplicate-result.xml")
            if receipt.exists():
                raise BridgeError("attempt-id-collision")
            # Envelope TTL bounds command pickup by the running Citavi macro (<= 120s, always within C# CheckEnvelope ceiling).
            # Response polling deadline below still uses the full effective_timeout (e.g. 300s for 500-MB create-archive).
            envelope_ttl = min(effective_timeout, 120.0)
            expires = datetime.now(timezone.utc) + timedelta(seconds=envelope_ttl)
            attrs = {
                "operation": operation,
                "session": self.config.session,
                "projectKey": self.config.project_key,
                "projectName": self.config.project_name,
                "projectType": self.config.project_type,
                "projectPath": self.config.project_path,
                "requestId": request_id,
                "attemptId": attempt_id,
                "expiresUtc": expires.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                **({"decisionSeconds": str(decision_seconds)} if decision_seconds else {}),
                **extra_attrs,
            }
            payload_bytes = _build_command_bytes(attrs, child_fragments)
            # Re-verify well-formedness of composed command before publishing.
            xml(payload_bytes, 64 * 1024 * 1024)
            request_path = folder / (request_id + ".request.xml")
            context = {"request_id": request_id, "attempt_id": attempt_id, "session": self.config.session}
            record(context, published=False)

            @contextlib.contextmanager
            def _publish_guard():
                # Acquire setup.lock BEFORE activation.lock (same lock order as setup.py: setup.lock -> activation.lock)
                # so machine.json cannot disappear or switch to readonly before request publication.
                setup_cm = (
                    ClientLock(self.setup_lock_path, wait_seconds=self.lock_wait_seconds)
                    if self.setup_lock_path is not None
                    else contextlib.nullcontext()
                )
                act_cm = (
                    ClientLock(self.activation_lock_path, wait_seconds=self.lock_wait_seconds)
                    if self.activation_lock_path is not None
                    else contextlib.nullcontext()
                )
                with setup_cm:
                    with act_cm:
                        self.check_manifest()
                        if self.pre_publish_check is not None:
                            self.pre_publish_check()
                        yield

            try:
                if self.setup_lock_path is not None or self.activation_lock_path is not None or self.pre_publish_check is not None:
                    publish_new(request_path, payload_bytes, publish_guard=_publish_guard)
                else:
                    publish_new(request_path, payload_bytes)
            except OSError as exc:
                published = getattr(exc, "publication_completed", None)
                record(context, published=published is not False)
                raise BridgeError(
                    "request-publication-failed",
                    "rejected-before-publication" if published is False else "failed-or-unknown",
                    **context,
                ) from exc
            record(context, published=True)
            if on_publish is not None:
                on_publish(request_id, attempt_id)
            # A large backup takes many minutes. It is awaited as long as Citavi lives, but the pickup is not.
            long_wait = operation == "create-archive"
            pickup = time.monotonic() + envelope_ttl
            alive_check = time.monotonic() + 5
            deadline = time.monotonic() + effective_timeout
            thinking_time = decision_seconds
            response_path = folder / (request_id + ".response.xml")
            try:
                while True:
                    if receipt.exists():
                        duplicate = self._reply(receipt, request_id, attempt_id)
                        if duplicate.get("ok") != "false" or duplicate.get("outcome") != "not-executed-duplicate":
                            raise BridgeError("invalid-duplicate-receipt", "failed-or-unknown")
                        raise BridgeError("duplicate-not-executed", "not-executed-duplicate", **context)
                    if response_path.exists():
                        candidate = read_reply_xml(response_path, folder)
                        if candidate.get("attemptId") == attempt_id:
                            result = self._reply(response_path, request_id, attempt_id, candidate)
                            if result.get("ok") != "true":
                                children = list(result)
                                err_nodes = [ch for ch in children if ch.tag == "error"]
                                drift_nodes = [ch for ch in children if ch.tag == "drift"]
                                other_nodes = [ch for ch in children if ch.tag not in ("error", "drift")]
                                if (
                                    result.get("ok") != "false"
                                    or "error" in result.attrib
                                    or len(err_nodes) != 1
                                    or len(drift_nodes) > 1
                                    or other_nodes
                                    or len(err_nodes[0])
                                    or err_nodes[0].attrib
                                    or (result.text or "").strip()
                                    or (err_nodes[0].tail or "").strip()
                                ):
                                    raise BridgeError("invalid-bridge-error-format", "failed-or-unknown", **context)
                                failure_meta = _extract_bridge_apply_meta(result, plan_sdk_save=None)
                                before_mutation = (
                                    result.get("mutationAttempted") == "false"
                                    and result.get("failurePhase") == "before-mutation"
                                )
                                drift_summary = None
                                if drift_nodes:
                                    if operation != "compare-write-state":
                                        raise BridgeError("invalid-bridge-error-format", "failed-or-unknown", **context)
                                    drift_summary = _parse_drift(drift_nodes[0], context)
                                # PDF denials carry only a fixed client hint, even when the mutation evidence is inconsistent.
                                pdf_denied = result.get("errorCode") == "pdf-read-disabled"
                                err_text = result.get("innerError") or err_nodes[0].text or ""
                                if not pdf_denied:
                                    failure_meta["bridge_error"] = err_text
                                rollback = result.get("compositeRollback")
                                if rollback is not None:
                                    failure_meta["composite_rollback"] = rollback
                                if plan_operation == "composite-plan" and "compositeSteps" in result.attrib:
                                    failure_meta["composite_steps"] = _composite_steps(result.attrib["compositeSteps"])
                                rolled_back_cleanly = (
                                    operation == "apply-write-plan"
                                    and plan_sdk_save is False
                                    and result.get("rolledBackCleanly") == "true"
                                    and result.get("state") == "plan-rolled-back-clean"
                                    and result.get("permanentSaveBlocked", None) == "false"
                                    and result.get("comparisonRequired", None) == "false"
                                    and result.get("sdkSaveDuringApply", "false") == "false"
                                    and result.get("sdkUploadSaveCount", "0") == "0"
                                    and result.get("archiveAnchorValid", None) == "true"
                                    and plan_operation != "undo-composite"
                                    and (rollback == "verified" if plan_operation == "composite-plan" else rollback is None)
                                )
                                # A comparison can update the safety ledger without mutating the project.
                                if drift_summary is not None:
                                    failure_meta["drift"] = drift_summary
                                    err_code = "plan-drift-detected"
                                elif rolled_back_cleanly:
                                    failure_meta["rolled_back_cleanly"] = True
                                    err_code = "clean-rollback-preserved-baseline"
                                elif (
                                    before_mutation and rollback is None
                                    and result.get("rolledBackCleanly") != "true"
                                    and result.get("state") not in ("plan-failed-or-unknown", "plan-rolled-back-clean")
                                ):
                                    declined = result.get("errorCode") == "user-declined"
                                    err_code = ("pdf-read-disabled" if pdf_denied
                                                else "user-declined" if declined
                                                else "person-name-not-unique" if "PERSON_NAME_NOT_UNIQUE" in err_text
                                                else "bridge-rejected-before-mutation")
                                else:
                                    raise BridgeError(
                                        "bridge-reported-failure", "failed-or-unknown",
                                        **failure_meta, **context,
                                    )
                                raise BridgeError(
                                    err_code, "rolled-back-verified" if rolled_back_cleanly and plan_operation == "change-reference-type" else "rejected-before-mutation",
                                    # A person who said no is not asked again on the adapter's own initiative.
                                    safe_to_retry_after_fix=err_code != "user-declined",
                                    project_mutated=False, **failure_meta, **context,
                                )
                            self.check_manifest()
                            return result, context
                    if long_wait and time.monotonic() >= alive_check:
                        alive_check = time.monotonic() + 5
                        if not archive_wait.process_alive(self.config) and not response_path.exists():
                            raise BridgeError("bridge-process-ended", "failed-or-unknown", **context)
                        if time.monotonic() >= pickup and cancel_before_claim(
                                request_path, request_path.with_name(request_path.name + ".cancelled")):
                            raise BridgeError("request-timeout", "cancelled-before-claim",
                                              cancelled_before_claim=True, **context)
                    if time.monotonic() >= deadline:
                        target = request_path.with_name(request_path.name + ".cancelled")
                        cancelled = cancel_before_claim(request_path, target)
                        if not cancelled and thinking_time:
                            # The bridge has the order. The person may have used the whole time to read the plan.
                            deadline += thinking_time
                            thinking_time = 0
                            continue
                        raise BridgeError(
                            "request-timeout",
                            "cancelled-before-claim" if cancelled else "failed-or-unknown",
                            cancelled_before_claim=cancelled,
                            **context,
                        )
                    time.sleep(0.05)
            except BridgeError as exc:
                if exc.outcome == "rejected-before-publication":
                    exc.outcome = "failed-or-unknown"
                exc.details = {**context, **exc.details}
                raise
            except (OSError, ValueError) as exc:
                raise BridgeError("response-io-or-format-error", "failed-or-unknown", **context) from exc

    def _control(self, context=None, **extra) -> dict:
        return {
            "outcome": "success",
            "adapter_read_only": False,
            "write_mode": self.write_mode,
            "remoteVerified": False,
            "readScope": "cloud-sdk-cache" if self.config.project_type == "DesktopCloud" else "local-sdk-state",
            **(context or {}),
            **extra,
        }

    def prepare_write_plan(self, proposal_xml: str, name: str = "write-plan") -> dict:
        self._require_write_authorized()
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name):
            raise BridgeError("invalid-artifact-name")
        if type(proposal_xml) is not str or not proposal_xml.strip():
            raise BridgeError("invalid-proposal-xml")
        raw_prop = proposal_xml.encode("utf-8")
        prop_root = xml(raw_prop, 4 * 1024 * 1024)
        if prop_root.tag != "proposal":
            raise BridgeError("invalid-proposal-xml")
        op = prop_root.get("operation", "")
        if op not in ALLOWED_PLAN_OPERATIONS:
            raise BridgeError("operation-not-allowed-in-write-plan")

        fragment = strip_xml_prolog(raw_prop)
        result, context = self._execute_write_op("prepare-write-plan", {}, (fragment,))
        try:
            expected_name = context["request_id"] + ".write-plan.xml"
            expected_file = exact_canonical_child(self.session_dir, expected_name, must_exist=False)
            supplied = result.get("planFile", "")
            if (
                not supplied
                or not Path(supplied).is_absolute()
                or ".." in Path(supplied).parts
                or os.path.normcase(supplied) != os.path.normcase(str(expected_file))
            ):
                raise BridgeError("unexpected-plan-path", "failed-or-unknown", **context)
            expected_file = exact_canonical_child(self.session_dir, expected_name, must_exist=True)
            plan_bytes = read_bytes(expected_file, 64 * 1024 * 1024)
            plan_root = xml(plan_bytes, 64 * 1024 * 1024)
            if plan_root.tag != "writePlan":
                raise BridgeError("invalid-write-plan", "failed-or-unknown", **context)
            actual_sha = hash_dotnet_outer_xml(plan_bytes)
            reported_sha = (result.get("planSha256") or "").lower()
            if not _SHA256_RE.fullmatch(reported_sha) or actual_sha != reported_sha:
                raise BridgeError("plan-hash-mismatch", "failed-or-unknown", **context)
            sdk_save_during_apply = _parse_tri_bool(
                plan_root.get("sdkSaveDuringApply"),
                default_when_absent=None,
            )
            cmd_el = plan_root.find("command")
            native_request_id = (cmd_el.get("requestId") or "").strip() if cmd_el is not None else ""
            out_target = confined(
                self.config.output_root / f"{name}-{uuid.uuid4().hex}.xml",
                (self.config.output_root,),
                exists=False,
            )
            publish_new(out_target, plan_bytes)
            pruned_plans = self._prune_old_session_plans(keep_latest=8, keep_path=out_target)
        except BridgeError as exc:
            exc.outcome = "failed-or-unknown"
            exc.details = {**context, **exc.details}
            raise
        except Exception as exc:
            raise BridgeError("plan-processing-error", "failed-or-unknown", **context) from exc

        raw_prep_state = result.get("state")
        untrusted_prep: dict = {}
        if raw_prep_state is None or raw_prep_state == "plan-prepared-no-project-mutation":
            ctrl_prep_state = "plan-prepared-no-project-mutation"
        else:
            ctrl_prep_state = "unknown"
            untrusted_prep["bridge_state"] = raw_prep_state
        extra_ctrl: dict = {
            "state": ctrl_prep_state,
            "planned_operation": op,
            "local_artifact_created": True,
            "requires_manual_checkbox_for_apply": True,
            "requires_archive_evidence_for_apply": self.write_mode in CLOUD_WRITE_MODES,
            "sdk_save_during_apply": sdk_save_during_apply,
            "requires_final_save_after_apply": True,
        }
        save_warning = _control_save_warning(sdk_save_during_apply)
        if save_warning is not None:
            extra_ctrl["save_warning"] = save_warning
        return {
            "control": self._control(context, **extra_ctrl),
            "data": {
                "plan_path": str(out_target),
                "plan_sha256": actual_sha,
                "plan_sha256_basis": "canonical-writePlan-outer-xml",
                "bytes": len(plan_bytes),
                "operation": op,
                "sdk_save_during_apply": sdk_save_during_apply,
                "native_request_id": native_request_id,
                "pruned_old_plans": pruned_plans,
                "periodical_assignments": [
                    {"reference_id": step.find("relations").get("referenceId"),
                     "previous": step.find("periodicalSource").get("previous"),
                     "periodical_from_step": int(step.find("relations").get("periodicalFromStep"))}
                    for step in plan_root.findall("command/step[periodicalSource]")
                ],
                "catalogue_changes": [
                    {"operation": plan.get("operation"), "affected_count": len(plan.findall("before/state/references/reference")),
                     "reference_ids": [r.get("id") for r in plan.findall("before/state/references/reference")],
                     "before": [dict(e.attrib) for e in plan.findall("before/state/entry")],
                     "after": [dict(e.attrib) for e in plan.findall("after/state/entry")]}
                    for path in ("command/relationPlan", "command/step/cataloguePreview/relationPlan")
                    for plan in plan_root.findall(path) if plan.get("operation") in _CATALOGUE_PLANS
                ] + [row for row in linked_changes(plan_root) if row["operation"] not in _CATALOGUE_PLANS],
                "type_changes": [
                    {
                        "reference_id": item.get("referenceId"),
                        "expected_type": item.get("expectedType"),
                        "target_type": item.get("targetType"),
                        "parent_reference_id": item.get("parentReferenceId"),
                        "hidden_fields": list(filter(None, item.get("hiddenFields", "").split(","))),
                        **{role.lower(): list(filter(None, item.attrib[role].split(",")))
                           for role in ("Authors", "Editors", "Collaborators") if role in item.attrib},
                    }
                    for path in ("command/relationPlan/typeChange", "command/step/typePreview/typeChange")
                    for item in plan_root.findall(path)
                ],
                **({"field_changes": before} if (before := previous_values(plan_root)) else {}),
                **untrusted_prep,
            },
        }

    def _prune_old_session_plans(self, *, keep_latest: int = 8, keep_path: Path | None = None) -> int:
        """Nonfatally prune old bridge-owned <writePlan> XML artifacts in output_root beyond keep_latest.

        Enforces exact_confined (checking Windows reparse points/junctions), checks the root tag (<writePlan>) and its
        projectKey/projectPath binding, and re-verifies file identity (st_ino, st_size, st_mtime_ns) immediately before
        unlink(). Never deletes unrelated XMLs. This runs after every plan and a plan holds the whole project, so only the
        start and the end of each file are read. A file that is about to be deleted is read completely first.
        """
        limit = 64 * 1024 * 1024

        def bound(root: ET.Element) -> bool:
            return (root.tag == "writePlan" and root.get("projectKey") == self.config.project_key
                    and self.config.same_project(root.get("projectPath", "")))

        def complete_plan(path: Path, size: int) -> bool:
            """A broken file must not take the place of a complete plan among the kept ones."""
            if size > limit:
                return False
            with path.open("rb") as handle:
                head = handle.read(1 << 16)
                handle.seek(max(0, size - 64))
                tail = handle.read(64).rstrip()
            if b"\x00" in head or b"<!DOCTYPE" in head.upper() or b"<!ENTITY" in head.upper():
                return False
            if not tail.endswith((b"</writePlan>", b"/>")):
                return False
            parser = ET.XMLPullParser(events=("start",))
            parser.feed(head)
            return bound(next(parser.read_events())[1])

        try:
            out_dir = self.config.output_root
            if not out_dir.is_dir() or out_dir.is_symlink():
                return 0
            keep_norm = os.path.normcase(str(keep_path.resolve())) if keep_path is not None else ""
            candidates: list[tuple[int, Path, tuple[int, int, int]]] = []
            for entry in out_dir.iterdir():
                try:
                    if entry.suffix.lower() != ".xml":
                        continue
                    safe_entry = exact_confined(entry, (out_dir,))
                    if keep_norm and os.path.normcase(str(safe_entry)) == keep_norm:
                        continue
                    st = safe_entry.lstat()
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    if not complete_plan(safe_entry, st.st_size):
                        continue
                    ident = (st.st_ino, st.st_size, st.st_mtime_ns)
                    candidates.append((st.st_mtime_ns, safe_entry, ident))
                except (BridgeError, OSError, ET.ParseError, StopIteration):
                    continue
            candidates.sort(key=lambda item: item[0], reverse=True)
            allowed_others = max(0, keep_latest - (1 if keep_path is not None else 0))
            removed = 0
            for _, old_path, expected_ident in candidates[allowed_others:]:
                try:
                    rechecked = exact_confined(old_path, (out_dir,))
                    if not bound(xml(read_bytes(rechecked, limit), limit)):
                        continue
                    cur_st = rechecked.lstat()
                    if (cur_st.st_ino, cur_st.st_size, cur_st.st_mtime_ns) != expected_ident:
                        continue
                    rechecked.unlink()
                    removed += 1
                except (BridgeError, OSError):
                    continue
            return removed
        except Exception:
            return 0

    def _estimate_apply_timeout(self, cmd_el: ET.Element, plan_sdk_save: bool | None) -> float:
        """Compute polling timeout for apply-write-plan (matching C#'s 10-min CloudAttachmentUpload ceiling)."""
        pdf_count = 0
        total_pdf_bytes = 0
        allowed_roots = tuple(
            r for r in (self.config.bridge_root.parent, self.config.bridge_root, *self.config.input_roots)
            if r is not None
        )
        for file_el in cmd_el.findall(".//file"):
            src = (file_el.get("source") or "").strip()
            if not src:
                continue
            pdf_count += 1
            # Reject UNC, mixed-separator (\/host/...), or non-drive-letter paths BEFORE any filesystem probe.
            if not re.match(r"^[A-Za-z]:[\\/]", src) or ".." in Path(src).parts:
                continue
            norm_src = os.path.normcase(os.path.normpath(src))
            if not any(
                norm_src.startswith(os.path.normcase(os.path.normpath(str(r))).rstrip("\\/") + os.sep)
                for r in allowed_roots
            ):
                continue
            try:
                safe_p = exact_confined(Path(src), allowed_roots, exists=True)
                if not safe_p.is_symlink() and safe_p.is_file():
                    total_pdf_bytes += max(0, safe_p.stat(follow_symlinks=False).st_size)
            except (BridgeError, OSError):
                pass
        if plan_sdk_save is True or pdf_count > 0:
            total_pdf_mb = total_pdf_bytes / (1024.0 * 1024.0)
            return min(600.0, max(180.0, 120.0 + total_pdf_mb * 15.0 + pdf_count * 20.0))
        return 120.0

    def apply_write_plan(
        self,
        plan_path: str,
        expected_plan_sha256: str,
        archive_evidence_path: str | None = None,
        *,
        _following_imports: tuple[str, ...] = (),
    ) -> dict:
        self._require_write_authorized()
        if type(expected_plan_sha256) is not str or not _SHA256_RE.fullmatch(expected_plan_sha256):
            raise BridgeError("invalid-plan-sha256")

        plan_bytes = self._read_confined_input(plan_path, ".xml", 64 * 1024 * 1024)
        plan_root = xml(plan_bytes, 64 * 1024 * 1024)
        if plan_root.tag != "writePlan":
            raise BridgeError("invalid-write-plan")
        cmd_nodes = plan_root.findall("command")
        if len(cmd_nodes) != 1 or cmd_nodes[0].get("operation", "") not in ALLOWED_PLAN_OPERATIONS:
            raise BridgeError("operation-not-allowed-in-write-plan")
        if (
            plan_root.get("projectKey") != self.config.project_key
            or not self.config.same_project(plan_root.get("projectPath", ""))
        ):
            raise BridgeError("plan-binding-mismatch")

        plan_sdk_save = _parse_tri_bool(plan_root.get("sdkSaveDuringApply"), default_when_absent=None)
        plan_native_req_id = (cmd_nodes[0].get("requestId") or "").strip()

        actual_sha = hash_dotnet_outer_xml(plan_bytes)
        if actual_sha != expected_plan_sha256:
            raise BridgeError("plan-hash-mismatch")
        # Preserve wire character references (e.g. &#xD;) so .NET LoadXml reconstructs the exact DOM!
        plan_wire_fragment = strip_xml_prolog(plan_bytes)

        fragments: list[bytes] = [plan_wire_fragment]
        if archive_evidence_path:
            ev_bytes = self._read_confined_input(archive_evidence_path, ".xml", 1024 * 1024)
            ev_outer = validate_archive_evidence(ev_bytes, self.config, now=self._now())
            fragments.append(ev_outer)
        if _following_imports:
            # The bridge window shows these imports together with this plan and asks once. Each still gets its own plan,
            # and the bridge asks again unless that plan does exactly what was shown here.
            fragments.append(b"<importBatch>" + b"".join(strip_xml_prolog(p.encode("utf-8")) for p in _following_imports) + b"</importBatch>")

        apply_timeout = self._estimate_apply_timeout(cmd_nodes[0], plan_sdk_save)

        try:
            result, context = self._execute_write_op(
                "apply-write-plan",
                {"planSha256": expected_plan_sha256},
                tuple(fragments),
                timeout_override=apply_timeout,
                decision_seconds=DECISION_SECONDS,
                plan_operation=cmd_nodes[0].get("operation"),
                plan_sdk_save=plan_sdk_save,
            )
        except BridgeError as exc:
            # Preserve internal SDK upload-save & unknown verification status on aborted/failed apply!
            exc.details.setdefault("sdk_save_during_apply", plan_sdk_save)
            if plan_sdk_save is True or plan_sdk_save is None:
                exc.details.setdefault("sdk_upload_save_count", None)
                exc.details.setdefault("upload_outcome", "unknown-after-plan-attempt")
            else:
                exc.details.setdefault("sdk_upload_save_count", 0)
                exc.details.setdefault("upload_outcome", "none")
            if exc.outcome == "failed-or-unknown":
                exc.details["save_status"] = "unknown"
                exc.details["project_may_contain_changes"] = True
            exc.details.setdefault("requires_final_save", None)
            exc.details.setdefault("diff_verified", None)
            exc.details.setdefault("highlight_diff_verified", None)
            exc.details.setdefault("verification_scope", "unknown")
            if plan_native_req_id:
                exc.details.setdefault("native_request_id", plan_native_req_id)
            raise

        raw_upload_count = result.get("sdkUploadSaveCount")
        if raw_upload_count is not None and raw_upload_count != "":
            sdk_upload_save_count = _parse_non_negative_int(raw_upload_count)
        elif plan_sdk_save is False:
            sdk_upload_save_count = 0
        else:
            sdk_upload_save_count = None

        raw_upload_outcome = (result.get("uploadOutcome") or "").strip()
        if raw_upload_outcome:
            upload_outcome = raw_upload_outcome
        elif plan_sdk_save is False:
            upload_outcome = "none"
        else:
            upload_outcome = "unknown"

        requires_final_save = _parse_tri_bool(result.get("saveRequired"), default_when_absent=True)
        if requires_final_save is None:
            requires_final_save = True
        bridge_state = (result.get("state") or "").strip()
        native_request_id = (result.get("nativeRequestId") or "").strip() or plan_native_req_id
        verification = _build_apply_verification(result)

        # Apply the same value allowlists to ok="true" replies as error replies: unrecognized
        # bridge-supplied strings stay in data and never enter control.
        control_extra: dict = {
            "applied": True,
            "sdk_save_during_apply": plan_sdk_save,
            "sdk_upload_save_count": sdk_upload_save_count,
            "requires_separate_save": requires_final_save,
            "requires_final_save": requires_final_save,
            "checkbox_auto_reset": False,
            **verification,
        }
        untrusted_meta: dict = {}
        for k, v in (
            ("bridge_state", bridge_state),
            ("upload_outcome", upload_outcome),
            ("native_request_id", native_request_id),
        ):
            if v == "":
                continue
            if _validate_control_error_value(k, v):
                control_extra[k] = v
            else:
                untrusted_meta[k] = v
        if result.get("confirmation") in ("user", "batch"):
            control_extra["confirmation"] = result.get("confirmation")
        if "upload_outcome" not in control_extra:
            control_extra["upload_outcome"] = "unknown"

        created_ref_ids = [
            rid.strip()
            for rid in (result.get("createdReferenceIds") or "").split(",")
            if rid.strip()
        ]
        apply_data: dict = {
            "plan_sha256": result.get("planSha256", expected_plan_sha256),
            "plan_journal": result.get("planJournal", ""),
            "native_request_id": native_request_id,
            "checkpoint_file": result.get("checkpointFile", ""),
            "created_reference_ids": created_ref_ids,
            "sdk_save_during_apply": plan_sdk_save,
            "sdk_upload_save_count": sdk_upload_save_count,
            "upload_outcome": upload_outcome,
            "requires_final_save": requires_final_save,
            **verification,
            **untrusted_meta,
        }
        if (bridge_state == "plan-target-verified-save-required" and requires_final_save
                and verification["verification_scope"] == "full"):
            apply_data["apply_outcome"] = "target-verified-save-required"
            apply_data["next_action"] = "save_project"
            apply_data["saved"] = False
        if result.get("createdPeriodicalIds"):
            apply_data["created_periodical_ids"] = result.get("createdPeriodicalIds").split(",")
        if result.get("createdPeriodicalId"):
            apply_data["created_periodical_id"] = result.get("createdPeriodicalId")
        if result.get("createdPersonId"):
            apply_data["created_person_id"] = result.get("createdPersonId")
        attachment = _attachment_details(result)
        if attachment is not None:
            apply_data["attachment"] = attachment
            if attachment["size_warning"]:
                apply_data["verification_warnings"].append(attachment["size_warning"])
        apply_data.update(_series_details(result))
        apply_data.update(_remaining_import_details(result))
        undo = undo_call(cmd_nodes[0].get("operation"), native_request_id, self.config.session)
        if undo:
            apply_data["undo"] = undo
        return {
            "control": self._control(context, **control_extra),
            "data": apply_data,
        }

    def save_project(self, plan_sha256: str, archive_evidence_path: str | None = None) -> dict:
        self._require_write_authorized()
        if type(plan_sha256) is not str or not _SHA256_RE.fullmatch(plan_sha256):
            raise BridgeError("invalid-plan-sha256")
        fragments: list[bytes] = []
        if archive_evidence_path:
            ev_bytes = self._read_confined_input(archive_evidence_path, ".xml", 1024 * 1024)
            ev_outer = validate_archive_evidence(ev_bytes, self.config, now=self._now())
            fragments.append(ev_outer)

        try:
            result, context = self._execute_write_op(
                "save",
                {"planSha256": plan_sha256},
                tuple(fragments),
                timeout_override=180.0,
            )
        except BridgeError as exc:
            err_text = str(exc.details.get("bridge_error") or "")
            if exc.outcome == "rejected-before-mutation" and "Archivbeleg" in err_text:
                exc.details["next_step"] = (
                    "Erstelle zuerst einen frischen Archivbeleg: create_archive, dann "
                    "verify_archive_evidence und anschliessend save_project mit archive_evidence_path ausführen."
                )
            raise
        raw_verification = (result.get("verification") or "").strip()
        allowed_verifications = frozenset({"cloud-sdk", "local-sqlite", ""})
        ctrl_verification = raw_verification if raw_verification in allowed_verifications else "unknown"
        saved_ok = result.get("saved") == "true"
        save_data: dict = {
            "plan_sha256": plan_sha256,
            "saved": saved_ok,
        }
        if result.get("alreadyPersistedByCitavi") == "true":
            save_data["already_persisted_by_citavi"] = True
        if raw_verification not in allowed_verifications:
            save_data["verification"] = raw_verification
        cb_reset = result.get("checkboxAutoReset", "true") == "true"
        ctrl = self._control(
            context,
            saved=saved_ok,
            verification=ctrl_verification,
            checkbox_auto_reset=cb_reset,
        )
        if not saved_ok:
            ctrl["outcome"] = "failed-or-unknown"
            ctrl["code"] = "save-not-confirmed"
            ctrl["project_mutated"] = True
            ctrl["safe_to_retry_after_fix"] = False
        return {
            "control": ctrl,
            "data": save_data,
        }

    def compare_write_state(self) -> dict:
        self._require_write_authorized()
        result, context = self._execute_write_op("compare-write-state", {}, ())
        state = result.get("state", "")
        comp_req = result.get("comparisonRequired")
        perm_blk = result.get("permanentSaveBlocked")
        comp_kind = result.get("comparisonKind", "")
        safety_plan_id = result.get("safetyPlanId", "")
        snap_file = result.get("file", "")
        allowed_kinds = frozenset({
            "exact",
            "cloud-revision-only",
            "cloud-save-commit-only",
            "exact-after-failed-attempt",
            "local-cache-only",
        })
        cloud_ok = (
            self.config.project_type != "DesktopCloud"
            or (result.get("readScope") == "cloud-sdk-cache" and result.get("remoteVerified") == "false")
        )
        if (
            not cloud_ok
            or (self.config.project_type == "DesktopSQLite" and comp_kind in ("cloud-save-commit-only", "cloud-revision-only", "local-cache-only"))
            or state != "stored-plan-checkpoint-matched"
            or comp_req != "false"
            or perm_blk not in ("true", "false")
            or comp_kind not in allowed_kinds
            or not re.fullmatch(r"[a-f0-9]{32}\Z", safety_plan_id)
            or not isinstance(snap_file, str)
            or not snap_file
            or snap_file != snap_file.strip()
        ):
            raise BridgeError("invalid-compare-write-state-reply", "failed-or-unknown", **context)
        try:
            expected_snap = exact_canonical_child(
                self.session_dir, f"{context['request_id']}.snapshot.xml", must_exist=True
            )
        except (OSError, BridgeError) as exc:
            raise BridgeError("invalid-compare-write-state-reply", "failed-or-unknown", **context) from exc
        # Compare reply-supplied path lexically against the validated expected path BEFORE any filesystem call on it.
        if (
            not Path(snap_file).is_absolute()
            or ".." in Path(snap_file).parts
            or os.path.normcase(snap_file) != os.path.normcase(str(expected_snap))
            or not expected_snap.is_file()
        ):
            raise BridgeError("invalid-compare-write-state-reply", "failed-or-unknown", **context)
        return {
            "control": self._control(
                context,
                project_mutated=False,
                comparison_required=False,
                permanent_save_blocked=perm_blk == "true",
                safety_plan_id=safety_plan_id,
                comparison_kind=comp_kind,
            ),
            "data": {
                "state": state,
                "comparison_kind": comp_kind,
                "safety_plan_id": safety_plan_id,
                "snapshot_file": str(expected_snap),
            },
        }

    def _list_auto_bridge_archives(
        self,
        directory: Path,
        *,
        expected_prefix: str | None = None,
        strictly_older_than: float | None = None,
        exclude_norm: str = "",
    ) -> list[Path]:
        """Return matching bridge-auto-generated archives of this project sorted newest-first by mtime."""
        import zipfile as _zipfile

        if not directory.is_dir() or directory.is_symlink():
            return []
        bridge_archive_re = re.compile(r"^(.+)-(\d{8}-\d{6})-([0-9a-f]{8})\.ctv6archive$", re.IGNORECASE)
        matches: list[tuple[float, Path]] = []
        for entry in directory.iterdir():
            if not entry.is_file() or entry.is_symlink():
                continue
            m = bridge_archive_re.fullmatch(entry.name)
            if not m:
                continue
            if expected_prefix is not None and m.group(1).casefold() != expected_prefix.casefold():
                continue
            try:
                if exclude_norm and os.path.normcase(str(entry.resolve())) == exclude_norm:
                    continue
                mtime = entry.stat(follow_symlinks=False).st_mtime
                if strictly_older_than is not None and mtime >= strictly_older_than:
                    continue
                with _zipfile.ZipFile(entry, "r") as zf:
                    info_members = [n for n in zf.namelist() if n == "ArchiveInfo.json"]
                    if len(info_members) != 1:
                        continue
                    info_bytes = zf.read("ArchiveInfo.json")
                if len(info_bytes) > 65536:
                    continue
                info_obj = strict_json(info_bytes)
                if not isinstance(info_obj, dict) or info_obj.get("OriginalProjectName") != self.config.project_name:
                    continue
                matches.append((mtime, entry))
            except Exception:
                continue
        matches.sort(key=lambda item: (item[0], item[1].name), reverse=True)
        return [item[1] for item in matches]

    def preview_archives_to_prune(self, *, keep_previous: int = 1) -> list[str]:
        """Read-only preview of automatic archive filenames that would be permanently deleted on successful rebaseline."""
        if not self.config.input_roots:
            return []
        try:
            existing = self._list_auto_bridge_archives(self.config.input_roots[0])
            keep_n = max(0, int(keep_previous))
            return [p.name for p in existing[keep_n:]]
        except Exception:
            return []

    def _prune_old_bridge_archives(self, keep_archive_path: str, *, keep_previous: int = 0) -> list[str]:
        """Permanently remove older bridge-auto-generated archives of the SAME project beyond keep_previous.

        Safety invariants:
        - Only called after auto_archived=True rebaseline succeeds.
        - Candidate filename must match the exact same project prefix + YYYYMMDD-HHMMSS-<8hex>.ctv6archive.
        - Candidate mtime must be strictly older than the retained archive's mtime.
        - Candidate's embedded ArchiveInfo.json OriginalProjectName must exactly match self.config.project_name.
        - Never touches manually named backups, newer backups, symlinks, or foreign-project archives.
        """
        if not keep_archive_path:
            return []
        removed: list[str] = []
        try:
            keep = Path(keep_archive_path)
            if not keep.is_file() or keep.is_symlink():
                return []
            bridge_archive_re = re.compile(r"^(.+)-(\d{8}-\d{6})-([0-9a-f]{8})\.ctv6archive$", re.IGNORECASE)
            keep_match = bridge_archive_re.fullmatch(keep.name)
            if not keep_match:
                return []
            keep_prefix = keep_match.group(1)
            keep_mtime = keep.stat(follow_symlinks=False).st_mtime
            keep_norm = os.path.normcase(str(keep.resolve()))
            older = self._list_auto_bridge_archives(
                keep.parent,
                expected_prefix=keep_prefix,
                strictly_older_than=keep_mtime,
                exclude_norm=keep_norm,
            )
            keep_n = max(0, int(keep_previous))
            for entry in older[keep_n:]:
                try:
                    entry.unlink()
                    removed.append(str(entry))
                except Exception:
                    continue
        except Exception:
            pass
        return removed

    def create_archive(self) -> dict:
        self._require_write_authorized()
        attrs: dict[str, str] = {}
        if self.config.input_roots:
            attrs["targetDirectory"] = str(self.config.input_roots[0])
        try:
            result, context = self._execute_write_op(
                "create-archive", attrs, (), timeout_override=archive_wait.ARCHIVE_WAIT_SECONDS,
                on_publish=lambda request, attempt: archive_wait.remember(self.config, request, attempt))
        except BridgeError as exc:
            # After a timeout Citavi may still finish. Every other end is final.
            if exc.code not in ("request-timeout", "archive-still-running"):
                archive_wait.forget(self.config)
            raise
        archive_wait.forget(self.config)
        arch_file = (result.get("file") or "").strip()
        arch_sha = (result.get("sha256") or "").strip().lower()
        snap_file = (result.get("snapshotFile") or "").strip()
        if not arch_file or not _SHA256_RE.fullmatch(arch_sha) or not snap_file:
            raise BridgeError("invalid-create-archive-reply", "rejected-before-mutation", **context)
        return {
            "control": self._control(
                context,
                project_mutated=False,
                checkbox_auto_reset=False,
            ),
            "data": {
                "archive_path": arch_file,
                "archive_sha256": arch_sha,
                "snapshot_file": snap_file,
                "state": result.get("state", "archive-created-no-project-mutation"),
            },
        }

    def _adopt_pending_archive(self, progress):
        """A backup whose reply came too late. It is used only if the project still stands where it was saved."""
        record = archive_wait.pending(self.config)
        if record and record["state"] == "running":
            progress("waiting-for-running-archive")
            while record and record["state"] == "running":
                time.sleep(0.2)
                record = archive_wait.pending(self.config)
        if not record:
            return None
        info = None
        if record["state"] == "ready":
            progress("checking-late-archive")
            try:
                reply = self._reply(self.session_dir / (record["request_id"] + ".response.xml"),
                                    record["request_id"], record["attempt_id"])
                if reply.get("ok") == "true":
                    checked = self.verify_archive_evidence(
                        reply.get("file", ""), snapshot_or_plan_path=reply.get("snapshotFile", ""))["data"]
                    if checked["archive_sha256"] == (reply.get("sha256") or "").lower():
                        info = self._resume_archive(checked, max_age=24 * 3600)
            except BridgeError as exc:
                if exc.code in ("pdf-read-disabled", "write-checkbox-disabled", "archive-still-running"):
                    raise
        archive_wait.forget(self.config)
        return info

    def _resume_archive(self, candidate, max_age: int = 300):
        """A progress file is never evidence. Recheck both SDK consent and the full archive."""
        from .client import FileClient

        if not isinstance(candidate, dict) or self.check_manifest().get("bridgeVersion") != BRIDGE_RELEASE:
            return None
        try:
            raw = self._read_confined_input(candidate["evidence_path"], ".xml", 1024 * 1024)
            proof = xml(validate_archive_evidence(raw, self.config, now=self._now()))
            age = (self._now() - _parse_utc_timestamp(proof.attrib["archiveCreatedUtc"])).total_seconds()
            if not 0 <= age <= max_age or proof.get("archiveSha256") != candidate["archive_sha256"]:
                return None
        except (KeyError, ValueError, TypeError, OSError, BridgeError):
            return None
        client = FileClient(self.config, pre_publish_check=self.pre_publish_check,
                            activation_lock_path=self.activation_lock_path)
        state, _ = client.status()
        if state.get("pdfReadAllowed") != "true":
            raise BridgeError("pdf-read-disabled", "rejected-before-mutation")
        if state.get("writeSelected", state.get("writes")) != "true":
            raise BridgeError("write-checkbox-disabled", "rejected-before-mutation")
        snapshot, _ = client.snapshot()
        if hash_dotnet_outer_xml(snapshot) != proof.get("snapshotSha256"):
            return None
        path = confined(self.config.output_root / f"resume-{uuid.uuid4().hex}.xml",
                        (self.config.output_root,), exists=False)
        publish_new(path, snapshot)
        info = self.verify_archive_evidence(proof.attrib["archivePath"], snapshot_or_plan_path=str(path))["data"]
        if (info["archive_sha256"] != proof.get("archiveSha256")
                or info["snapshot_sha256"] != proof.get("snapshotSha256")
                or not 0 <= (self._now() - _parse_utc_timestamp(info["archive_created_utc"])).total_seconds() <= max_age):
            raise BridgeError("archive-evidence-stale", "rejected-before-mutation")
        return info

    def rebaseline_write_state(
        self,
        archive_evidence_path: str | None = None,
        *,
        clear_permanent_save_block: bool = False,
        keep_previous_archives: int = 1,
        _progress=None,
        _candidate=None,
    ) -> dict:
        self._require_write_authorized()
        if type(clear_permanent_save_block) is not bool:
            raise BridgeError("invalid-boolean-flag")
        if type(keep_previous_archives) is not int or not (0 <= keep_previous_archives <= 10):
            raise BridgeError("invalid-keep-previous-archives")
        auto_archived = False
        created_archive_path = ""
        resolved_evidence_path = (archive_evidence_path or "").strip()
        progress = _progress or (lambda *args: None)
        resumed = None
        if not resolved_evidence_path and _candidate:
            progress("checking-previous-archive")
            resumed = self._resume_archive(_candidate)
        if not resolved_evidence_path and not resumed:
            resumed = self._adopt_pending_archive(progress)
        if resumed:
            created_archive_path = resumed["archive_path"]
            resolved_evidence_path = resumed["evidence_path"]
            auto_archived = True
        elif not resolved_evidence_path:
            progress("creating-archive")
            try:
                arch_res = self.create_archive()
            except BridgeError as exc:
                # create-archive is strictly non-mutating on Citavi project data.
                raise BridgeError(exc.code, "rejected-before-mutation", **exc.details) from exc
            created_archive_path = arch_res["data"]["archive_path"]
            fresh_snap = arch_res["data"]["snapshot_file"]
            if not fresh_snap:
                raise BridgeError("invalid-create-archive-reply", "rejected-before-mutation")
            progress("verifying-archive")
            ver_res = self.verify_archive_evidence(
                created_archive_path,
                snapshot_or_plan_path=fresh_snap,
            )
            resolved_evidence_path = ver_res["data"]["evidence_path"]
            auto_archived = True
        else:
            # If caller passed a .ctv6archive file or folder directly, verify it against a fresh live snapshot
            # from Citavi (never a stale snapshot/plan left in Outputs/ from an earlier session).
            cand = Path(resolved_evidence_path)
            if resolved_evidence_path.lower().endswith(".ctv6archive") or cand.is_dir():
                ver_res = self.verify_archive_evidence(
                    resolved_evidence_path,
                    force_fresh_snapshot=True,
                )
                created_archive_path = ver_res["data"].get("archive_path", "")
                resolved_evidence_path = ver_res["data"]["evidence_path"]
        try:
            ev_bytes = self._read_confined_input(resolved_evidence_path, ".xml", 1024 * 1024)
            ev_outer = validate_archive_evidence(ev_bytes, self.config, now=self._now())
        except BridgeError as exc:
            raise BridgeError(exc.code, "rejected-before-mutation", **exc.details) from exc
        except Exception as exc:
            raise BridgeError("local-processing-error", "rejected-before-mutation") from exc
        # Reset publication tracking before publishing the actual rebaseline-write-state request so
        # prior read-only preparation (create-archive / snapshot) never misclassifies pre-rebaseline
        # rejections (e.g. manifest mismatch) as failed-or-unknown.
        cur_exec = current_execution.get()
        if cur_exec is not None:
            cur_exec.published = False
        if _progress is not None:
            info = resumed or ver_res["data"]
            progress("rebaselining", {"evidence_path": resolved_evidence_path,
                                      "archive_sha256": info["archive_sha256"]})
        attrs = {"clearPermanentSaveBlock": "true"} if clear_permanent_save_block else {}
        result, context = self._execute_write_op("rebaseline-write-state", attrs, (ev_outer,), timeout_override=180.0,
                                                 decision_seconds=DECISION_SECONDS)
        pruned = (
            self._prune_old_bridge_archives(created_archive_path, keep_previous=keep_previous_archives)
            if (auto_archived and created_archive_path and not resumed)
            else []
        )
        pruned_names = [Path(p).name for p in pruned]
        cb_reset = result.get("checkboxAutoReset", "true") == "true"
        archive_wait.forget(self.config)  # A late backup from before has no use any more.
        return {
            "control": self._control(
                context,
                rebaselined=True,
                auto_archived=auto_archived,
                permanent_block_cleared=result.get("permanentBlockCleared") == "true",
                checkbox_auto_reset=cb_reset,
            ),
            "data": {
                "state": result.get("state", "rebaselined"),
                "snapshot_file": result.get("file", ""),
                "auto_archived": auto_archived,
                "archive_reused": resumed is not None,
                "archive_path": created_archive_path,
                "evidence_path": resolved_evidence_path,
                "keep_previous_archives": keep_previous_archives,
                "pruned_old_archives": pruned_names,
                "pruned_old_archives_count": len(pruned_names),
                "retired_legacy_exports": int(result.get("retiredLegacyExports", "0")),
                "retired_session_artifacts": int(result.get("retiredSessionArtifacts", "0")),
                "retired_session_skipped": result.get("retiredSessionSkipped", ""),
                "permanent_block_cleared": result.get("permanentBlockCleared") == "true",
                "imported_reference_status": result.get("importedReferenceStatus", ""),
            },
        }

    def verify_archive_evidence(
        self,
        archive_path: str | None = None,
        *,
        snapshot_or_plan_path: str | None = None,
        output_path: str | None = None,
        force_fresh_snapshot: bool = False,
    ) -> dict:
        self._require_write_authorized()
        from .archive_evidence import verify_and_write_archive_evidence
        from .client import FileClient

        def _auto_export_snapshot() -> str:
            client = FileClient(
                self.config,
                pre_publish_check=self.pre_publish_check,
                activation_lock_path=self.activation_lock_path,
            )
            snap_bytes, _ = client.snapshot()
            if not isinstance(snap_bytes, (bytes, bytearray)) or not snap_bytes:
                raise BridgeError("no-snapshot-or-plan-found")
            out_snap = confined(
                self.config.output_root / f"archive-snapshot-{uuid.uuid4().hex}.xml",
                (self.config.output_root,),
                exists=False,
            )
            publish_new(out_snap, bytes(snap_bytes))
            return str(out_snap)

        try:
            effective_snapshot_path = snapshot_or_plan_path
            if force_fresh_snapshot and not effective_snapshot_path:
                effective_snapshot_path = _auto_export_snapshot()

            info = verify_and_write_archive_evidence(
                self.config,
                archive_path,
                snapshot_or_plan_path=effective_snapshot_path,
                output_path=output_path,
                now=self._now(),
                snapshot_fallback_fn=_auto_export_snapshot,
            )
        except BridgeError as exc:
            # Archive verification and snapshot export are strictly read-only and never mutate Citavi.
            raise BridgeError(exc.code, "rejected-before-mutation", **exc.details) from exc
        except Exception as exc:
            raise BridgeError("local-processing-error", "rejected-before-mutation") from exc
        return {
            "control": {
                "outcome": "success",
                "session": self.config.session,
                "adapter_read_only": False,
                "write_mode": self.write_mode,
                "project_mutated": False,
                "remoteVerified": False,
            },
            "data": info,
        }


ALLOWED_WRITE_TOOLS = frozenset({
    "prepare_write_plan",
    "apply_write_plan",
    "save_project",
    "compare_write_state",
    "rebaseline_write_state",
    "verify_archive_evidence",
    "create_archive",
})


def invoke_write(transport: PlanWriteTransport, tool_name: str, /, **arguments) -> dict:
    """Explicit allowlist dispatch for double-gated planned write tools."""
    if tool_name not in ALLOWED_WRITE_TOOLS:
        raise BridgeError("unknown-tool")
    execution = Execution()
    token = current_execution.set(execution)
    try:
        return getattr(transport, tool_name)(**arguments)
    except BridgeError as exc:
        if exc.outcome == "rejected-before-mutation":
            outcome = "rejected-before-mutation"
        elif tool_name == "verify_archive_evidence" and exc.outcome == "rejected-before-publication":
            outcome = "rejected-before-mutation"
        else:
            outcome = "failed-or-unknown" if execution.published and exc.outcome == "rejected-before-publication" else exc.outcome
        read_only = transport.write_mode not in ALLOWED_WRITE_MODES
        return format_error_envelope(
            exc,
            outcome=outcome,
            session=transport.config.session,
            adapter_read_only=read_only,
            write_mode=transport.write_mode if not read_only else None,
            extra_context=execution.context,
            hint_resolver=hint_for_code,
        )
    except Exception:
        return {
            "control": {
                "outcome": "rejected-before-mutation" if tool_name == "verify_archive_evidence" else ("failed-or-unknown" if execution.published else "rejected-before-publication"),
                "code": "local-processing-error",
                "adapter_read_only": transport.write_mode not in ALLOWED_WRITE_MODES,
                "write_mode": transport.write_mode,
                "remoteVerified": False,
                **execution.context,
            },
            "data": {},
        }
    finally:
        current_execution.reset(token)
