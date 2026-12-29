"""Protocol-6/attempt-1 file client, strictly restricted to read-only operations."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import time
import uuid
import xml.etree.ElementTree as ET

from .archive_wait import require_idle
from .config import BRIDGE_RELEASE, Config
from .execution import record
from .safety import (
    BridgeError,
    ClientLock,
    cancel_before_claim,
    confined,
    exact_canonical_child,
    publish_new,
    read_bytes,
    xml,
)

READ_OPERATIONS = frozenset({"status", "list", "get-field", "snapshot"})
EXTENDED_READ_OPERATIONS = frozenset({
    "list-categories-tree",
    "list-knowledge-items",
    "list-organizer",
    "list-project-entities",
    "get-citation-style",
    "render-bibliography",
    "find-citavi-duplicates",
    "lookup-identifier",
    "export-ris",
    "list-attachments",
    "export-attachment",
    "pdf-index-catalog",
    "pdf-extract-text",
    "pdf-search-text",
})
ALL_READ_OPERATIONS = READ_OPERATIONS | EXTENDED_READ_OPERATIONS

READ_FIELDS = frozenset({"Title", "Subtitle", "Year", "Edition", "PlaceOfPublication", "PageRange",
                         "PageCount", "SpecificField1", "CustomField2", "ReferenceType", "ParentReference",
                         "Doi", "Isbn", "Volume", "Number", "Notes", "OnlineAddress", "LanguageCode",
                         "Authors", "Editors", "Publishers", "Periodical", "Categories"})

PROJECT_ENTITY_KINDS = frozenset({
    "persons", "periodicals", "publishers", "seriesTitles", "groups",
    "keywords", "tasks", "savedSearches", "referenceLinks",
})
IDENTIFIER_TYPES = frozenset({"Doi", "Isbn", "PubMedId", "ArXivId"})
MAX_PDF_EXTRACT_PAGES = 25
MAX_PDF_SEARCH_MATCHES = 50
MAX_ATTACHMENT_BYTES = 200 * 1024 * 1024


def _valid_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _require_uuid(value: object, code: str = "invalid-uuid") -> str:
    if not _valid_uuid(value):
        raise BridgeError(code)
    return value  # type: ignore[return-value]


def _require_int_range(value: object, low: int, high: int, code: str) -> int:
    if type(value) is not int or value < low or value > high:
        raise BridgeError(code)
    return value


def _require_bool(value: object, code: str) -> bool:
    if type(value) is not bool:
        raise BridgeError(code)
    return value


def _require_nonempty_str(value: object, max_len: int, code: str) -> str:
    if type(value) is not str:
        raise BridgeError(code)
    trimmed = value.strip()
    if not trimmed or len(trimmed) > max_len or "\x00" in trimmed or "\ufffd" in trimmed:
        raise BridgeError(code)
    return trimmed


# The bridge stops these reads itself after 30, 45 and 60 seconds. Waiting longer yields its answer, not an unknown outcome.
_READ_LIMIT_SECONDS = {"lookup-identifier": 40, "export-attachment": 60, "export-ris": 75}

# The bridge renames a finished reply into place. A reader that hits that moment sees a locked or unreadable file.
REPLY_REREAD_SECONDS = 3.0


def read_reply_xml(path: Path, folder: Path):
    """Read one published reply. Only the reading is repeated, never the order that produced it."""
    deadline = None
    while True:
        try:
            return xml(read_bytes(confined(path, (folder,)), 8 * 1024 * 1024))
        except (OSError, ValueError, BridgeError) as exc:
            if isinstance(exc, BridgeError) and exc.code != "invalid-utf8-xml":
                raise
            if deadline is None:
                deadline = time.monotonic() + REPLY_REREAD_SECONDS
            elif time.monotonic() >= deadline:
                raise
            time.sleep(0.05)



class FileClient:
    def __init__(
        self,
        config: Config,
        *,
        lock_wait_seconds: float | None = None,
        pre_publish_check=None,
        activation_lock_path: Path | None = None,
    ):
        self.config = config
        self.lock_wait_seconds = min(float(config.timeout_seconds), 10.0) if lock_wait_seconds is None else float(lock_wait_seconds)
        self.pre_publish_check = pre_publish_check
        self.activation_lock_path = activation_lock_path

    @property
    def session_dir(self):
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
        expected = {"version": "6", "attemptProtocol": "1", "implementationVersion": c.implementation_version,
                    "state": "open", "session": c.session, "projectKey": c.project_key,
                    "projectName": c.project_name, "projectType": c.project_type,
                    "processId": str(c.process_id), "startedUtc": c.started_utc}
        if (m.tag != "bridge" or any(m.get(k) != v for k, v in expected.items())
                or not c.same_project(m.get("projectPath", ""))
                or not Path(m.get("directory", "")).is_absolute()
                or os.path.normcase(m.get("directory", "")) != os.path.normcase(str(folder))):
            raise BridgeError("manifest-binding-mismatch")
        return m

    def _reply(self, path: Path, request_id: str, attempt_id: str, parsed=None):
        result = parsed if parsed is not None else read_reply_xml(path, self.session_dir)
        c = self.config
        if (result.tag != "result" or result.get("requestId") != request_id
                or result.get("attemptId") != attempt_id or result.get("session") != c.session
                or result.get("projectKey") != c.project_key
                or not c.same_project(result.get("projectPath", ""))):
            raise BridgeError("response-binding-mismatch", "failed-or-unknown")
        return result

    def _execute_read(self, operation: str, extra_attrs: dict[str, str]):
        if operation not in ALL_READ_OPERATIONS:
            raise BridgeError("operation-not-readonly")
        self.check_manifest()
        folder = self.session_dir
        lock_path = confined(folder / "client.lock", (folder,), exists=False)
        require_idle(self.config)
        with ClientLock(lock_path, wait_seconds=self.lock_wait_seconds):
            manifest = self.check_manifest()  # Recheck under the interoperable lock.
            # Older builds share the same protocol version but have no local PDF switch.
            if (operation in {"export-attachment", "pdf-index-catalog", "pdf-extract-text", "pdf-search-text"}
                    and manifest.get("bridgeVersion") != BRIDGE_RELEASE):
                raise BridgeError("pdf-gate-version-mismatch", "rejected-before-mutation")
            if self.pre_publish_check is not None:
                self.pre_publish_check()
            request_id, attempt_id = uuid.uuid4().hex, uuid.uuid4().hex
            for suffix in (".request.xml", ".claimed.xml", ".response.xml", ".journal.xml",
                           ".import.xml", ".categories.xml", ".snapshot.xml",
                           ".request.xml.cancelled", ".export.ris"):
                if (folder / (request_id + suffix)).exists():
                    raise BridgeError("request-id-collision")
            if any(folder.glob(request_id + ".attachment*")):
                raise BridgeError("request-id-collision")
            receipt = folder / (attempt_id + ".duplicate-result.xml")
            if receipt.exists():
                raise BridgeError("attempt-id-collision")
            limit = max(self.config.timeout_seconds, _READ_LIMIT_SECONDS.get(operation, 0))
            expires = datetime.now(timezone.utc) + timedelta(seconds=limit)
            attrs = {"operation": operation, "session": self.config.session,
                     "projectKey": self.config.project_key, "projectName": self.config.project_name,
                     "projectType": self.config.project_type, "projectPath": self.config.project_path,
                     "requestId": request_id, "attemptId": attempt_id,
                     "expiresUtc": expires.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                     **extra_attrs}
            # Attribute CR/LF are entitized by ElementTree; no field mutations are representable.
            request_path = folder / (request_id + ".request.xml")
            context = {"request_id": request_id, "attempt_id": attempt_id, "session": self.config.session}
            record(context, published=False)

            @contextlib.contextmanager
            def _publish_guard():
                lock_cm = (
                    ClientLock(self.activation_lock_path, wait_seconds=self.lock_wait_seconds)
                    if self.activation_lock_path is not None
                    else contextlib.nullcontext()
                )
                with lock_cm:
                    self.check_manifest()
                    if self.pre_publish_check is not None:
                        self.pre_publish_check()
                    yield

            try:
                payload = ET.tostring(ET.Element("command", attrs), encoding="utf-8", xml_declaration=True)
                if self.activation_lock_path is not None or self.pre_publish_check is not None:
                    publish_new(request_path, payload, publish_guard=_publish_guard)
                else:
                    publish_new(request_path, payload)
            except OSError as exc:
                published = getattr(exc, "publication_completed", None)
                record(context, published=published is not False)
                raise BridgeError("request-publication-failed", "rejected-before-publication" if published is False
                                  else "failed-or-unknown", **context) from exc
            record(context, published=True)
            deadline = time.monotonic() + limit
            response_path = folder / (request_id + ".response.xml")
            try:
                while True:
                    if receipt.exists():
                        duplicate = self._reply(receipt, request_id, attempt_id)
                        if duplicate.get("ok") != "false" or duplicate.get("outcome") != "not-executed-duplicate":
                            raise BridgeError("invalid-duplicate-receipt", "failed-or-unknown")
                        raise BridgeError("duplicate-not-executed", "not-executed-duplicate", **context)
                    if response_path.exists():
                        # A stale response is never accepted as this attempt's success.
                        candidate = read_reply_xml(response_path, folder)
                        if candidate.get("attemptId") == attempt_id:
                            result = self._reply(response_path, request_id, attempt_id, candidate)
                            # Validate and use this same parsed immutable input buffer.
                            if result.get("ok") != "true":
                                errors = list(result)
                                if (result.get("ok") != "false" or "error" in result.attrib
                                        or len(errors) != 1 or errors[0].tag != "error" or len(errors[0])
                                        or errors[0].attrib or (result.text or "").strip()
                                        or (errors[0].tail or "").strip()):
                                    raise BridgeError("invalid-bridge-error-format", "failed-or-unknown", **context)
                                if (result.get("errorCode") == "pdf-read-disabled"
                                        and result.get("mutationAttempted") == "false"
                                        and result.get("failurePhase") == "before-mutation"):
                                    raise BridgeError("pdf-read-disabled", "rejected-before-mutation", **context)
                                raise BridgeError("bridge-reported-failure", "failed-or-unknown",
                                                  bridge_error=errors[0].text or "", **context)
                            if self.config.project_type == "DesktopCloud" and (
                                    result.get("readScope") != "cloud-sdk-cache" or result.get("remoteVerified") != "false"):
                                raise BridgeError("cloud-evidence-missing", "failed-or-unknown")
                            self.check_manifest()  # Reject a closed/rebound session even with an old reply.
                            return result, context
                    if time.monotonic() >= deadline:
                        target = request_path.with_name(request_path.name + ".cancelled")
                        cancelled = cancel_before_claim(request_path, target)
                        raise BridgeError("request-timeout", "cancelled-before-claim" if cancelled else "failed-or-unknown",
                                          cancelled_before_claim=cancelled, **context)
                    time.sleep(0.05)
            except BridgeError as exc:
                if exc.outcome == "rejected-before-publication":
                    exc.outcome = "failed-or-unknown"
                exc.details = {**context, **exc.details}
                raise
            except (OSError, ValueError) as exc:
                raise BridgeError("response-io-or-format-error", "failed-or-unknown", **context) from exc

    def request(self, operation: str, *, offset: int = 0, limit: int = 50,
                reference_id: str = "", field: str = ""):
        if operation not in READ_OPERATIONS:
            raise BridgeError("operation-not-readonly")
        if type(offset) is not int or offset < 0 or offset > 2147483647:
            raise BridgeError("invalid-offset")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise BridgeError("invalid-limit")
        if operation == "get-field":
            if not _valid_uuid(reference_id) or field not in READ_FIELDS:
                raise BridgeError("invalid-reference-or-field")
        elif reference_id or field:
            raise BridgeError("unexpected-field-arguments")
        return self._execute_read(
            operation,
            {"id": reference_id, "field": field, "offset": str(offset), "limit": str(limit)},
        )

    def host_status(self):
        # UI progress only. No permission is derived from this marker.
        m = self.check_manifest()
        node, context = self._execute_read("status", {"probeOrigin": "host"})
        return node, dict(context, bridge_release=m.get("bridgeVersion", ""))

    def status(self):
        return self.request("status")

    def list_references(self, offset: int = 0, limit: int = 50):
        return self.request("list", offset=offset, limit=limit)

    def get_field(self, reference_id: str, field: str):
        return self.request("get-field", reference_id=reference_id, field=field)

    def snapshot(self):
        result, context = self.request("snapshot")
        try:
            expected_name = context["request_id"] + ".snapshot.xml"
            expected = exact_canonical_child(self.session_dir, expected_name, must_exist=False)
            supplied = result.get("file", "")
            if (
                not supplied
                or not Path(supplied).is_absolute()
                or ".." in Path(supplied).parts
                or os.path.normcase(supplied) != os.path.normcase(str(expected))
            ):
                raise BridgeError("unexpected-snapshot-path", "failed-or-unknown", **context)
            expected = exact_canonical_child(self.session_dir, expected_name, must_exist=True)
            data = read_bytes(expected, 64 * 1024 * 1024)
            root = xml(data, 64 * 1024 * 1024)
            if (root.tag != "CitaviExchangeData" or root.find("References") is None
                    or not self.config.same_snapshot_project(root.get("ConnectionIdentifier", ""))):
                raise BridgeError("snapshot-project-mismatch", "failed-or-unknown", **context)
            return data, context
        except BridgeError as exc:
            exc.outcome = "failed-or-unknown"
            exc.details = {**context, **exc.details}
            raise
        except Exception as exc:
            raise BridgeError("snapshot-processing-error", "failed-or-unknown", **context) from exc

    # --- bruecke-10.1 extended read-only operations ---

    def list_categories_tree(self):
        return self._execute_read("list-categories-tree", {})

    def list_knowledge_items(self, *, reference_id: str | None = None, thoughts: bool = False,
                             offset: int = 0, limit: int = 50):
        _require_bool(thoughts, "invalid-knowledge-item-scope")
        _require_int_range(offset, 0, 2147483647, "invalid-offset")
        _require_int_range(limit, 1, 200, "invalid-limit")
        attrs = {"offset": str(offset), "limit": str(limit)}
        if thoughts:
            if reference_id is not None and reference_id != "":
                raise BridgeError("invalid-knowledge-item-scope")
            attrs["kind"] = "thoughts"
        else:
            attrs["id"] = _require_uuid(reference_id, "invalid-knowledge-item-scope")
        return self._execute_read("list-knowledge-items", attrs)

    def list_organizer(self, category_id: str):
        cid = _require_uuid(category_id, "invalid-category-id")
        return self._execute_read("list-organizer", {"id": cid})

    def list_project_entities(self, kind: str, *, query: str = "", offset: int = 0, limit: int = 50):
        if type(kind) is not str or kind not in PROJECT_ENTITY_KINDS:
            raise BridgeError("invalid-entity-kind")
        if type(query) is not str or len(query) > 200 or "\x00" in query:
            raise BridgeError("invalid-query")
        _require_int_range(offset, 0, 2147483647, "invalid-offset")
        _require_int_range(limit, 1, 200, "invalid-limit")
        attrs = {"kind": kind, "offset": str(offset), "limit": str(limit)}
        q = query.strip()
        if q:
            attrs["query"] = q
        return self._execute_read("list-project-entities", attrs)

    def render_bibliography(self, reference_ids: list[str], style_id: str):
        if type(reference_ids) is not list or not 1 <= len(reference_ids) <= 50:
            raise BridgeError("invalid-reference-ids")
        ids = [_require_uuid(r, "invalid-reference-id") for r in reference_ids]
        if len(set(ids)) != len(ids):
            raise BridgeError("duplicate-reference-id")
        return self._execute_read("render-bibliography", {
            "referenceIds": ",".join(ids), "styleId": _require_uuid(style_id, "invalid-style-id"),
        })

    def get_citation_style(self, *, limit: int = 100):
        _require_int_range(limit, 1, 200, "invalid-limit")
        return self._execute_read("get-citation-style", {"limit": str(limit)})

    def find_citavi_duplicates(self, *, reference_id: str | None = None, limit: int = 100):
        _require_int_range(limit, 1, 200, "invalid-limit")
        attrs = {"limit": str(limit)}
        if reference_id is not None and reference_id != "":
            attrs["id"] = _require_uuid(reference_id, "invalid-reference-id")
        return self._execute_read("find-citavi-duplicates", attrs)

    def lookup_identifier(self, identifier: str, *, identifier_type: str | None = None):
        ident = _require_nonempty_str(identifier, 512, "invalid-identifier")
        attrs = {"identifier": ident}
        if identifier_type is not None and identifier_type != "":
            if type(identifier_type) is not str or identifier_type not in IDENTIFIER_TYPES:
                raise BridgeError("invalid-identifier-type")
            attrs["identifierType"] = identifier_type
        return self._execute_read("lookup-identifier", attrs)

    def export_ris(self, *, reference_ids: list[str] | tuple[str, ...] | None = None):
        attrs: dict[str, str] = {}
        if reference_ids is not None:
            if not isinstance(reference_ids, (list, tuple)) or not reference_ids or len(reference_ids) > 5000:
                raise BridgeError("invalid-reference-ids")
            validated = [_require_uuid(rid, "invalid-reference-ids") for rid in reference_ids]
            attrs["id"] = ",".join(validated)
        result, context = self._execute_read("export-ris", attrs)
        try:
            expected_name = context["request_id"] + ".export.ris"
            expected = exact_canonical_child(self.session_dir, expected_name, must_exist=False)
            supplied = result.get("file", "")
            if (
                not supplied
                or not Path(supplied).is_absolute()
                or ".." in Path(supplied).parts
                or os.path.normcase(supplied) != os.path.normcase(str(expected))
            ):
                raise BridgeError("unexpected-ris-path", "failed-or-unknown", **context)
            expected = exact_canonical_child(self.session_dir, expected_name, must_exist=True)
            data = read_bytes(expected, 64 * 1024 * 1024)
            expected_sha = (result.get("sha256") or "").lower()
            expected_len = int(result.attrib["byteLength"])
            if len(data) != expected_len or hashlib.sha256(data).hexdigest() != expected_sha:
                raise BridgeError("ris-integrity-mismatch", "failed-or-unknown", **context)
            return data, result, context
        except BridgeError as exc:
            exc.outcome = "failed-or-unknown"
            exc.details = {**context, **exc.details}
            raise
        except Exception as exc:
            raise BridgeError("ris-processing-error", "failed-or-unknown", **context) from exc

    def list_attachments(self, reference_id: str, *, allow_linked: bool = False):
        rid = _require_uuid(reference_id, "invalid-reference-id")
        _require_bool(allow_linked, "invalid-boolean-flag")
        return self._execute_read("list-attachments", {
            "id": rid,
            "allowLinked": "true" if allow_linked else "false",
        })

    def export_attachment(self, reference_id: str, location_id: str, *,
                          trigger_cache: bool = True, allow_linked: bool = False):
        rid = _require_uuid(reference_id, "invalid-reference-id")
        lid = _require_uuid(location_id, "invalid-location-id")
        _require_bool(trigger_cache, "invalid-boolean-flag")
        _require_bool(allow_linked, "invalid-boolean-flag")
        result, context = self._execute_read("export-attachment", {
            "id": rid,
            "locationId": lid,
            "triggerCache": "true" if trigger_cache else "false",
            "allowLinked": "true" if allow_linked else "false",
        })
        try:
            supplied = result.get("file", "")
            prefix = context["request_id"] + ".attachment."
            if (
                not isinstance(supplied, str)
                or not supplied
                or (os.name == "nt" and "/" in supplied)
            ):
                raise BridgeError("unexpected-attachment-path", "failed-or-unknown", **context)
            parent_str, sep, att_name = supplied.rpartition(os.sep)
            expected_dir_str = str(self.session_dir)
            if (
                not sep
                or os.path.normcase(parent_str) != os.path.normcase(expected_dir_str)
                or not att_name.startswith(prefix)
            ):
                raise BridgeError("unexpected-attachment-path", "failed-or-unknown", **context)
            att_suffix = att_name[len(prefix):]
            if not att_suffix or "/" in att_suffix or "\\" in att_suffix or ":" in att_suffix or att_name in (".", ".."):
                raise BridgeError("unexpected-attachment-path", "failed-or-unknown", **context)
            try:
                resolved = exact_canonical_child(self.session_dir, att_name, must_exist=True)
            except (FileNotFoundError, BridgeError, OSError) as exc:
                raise BridgeError("unexpected-attachment-path", "failed-or-unknown", **context) from exc
            data = read_bytes(resolved, MAX_ATTACHMENT_BYTES)
            expected_sha = (result.get("sha256") or "").lower()
            expected_len = int(result.attrib["byteLength"])
            if len(data) != expected_len or hashlib.sha256(data).hexdigest() != expected_sha:
                raise BridgeError("attachment-integrity-mismatch", "failed-or-unknown", **context)
            return data, result, context
        except BridgeError as exc:
            exc.outcome = "failed-or-unknown"
            exc.details = {**context, **exc.details}
            raise
        except Exception as exc:
            raise BridgeError("attachment-processing-error", "failed-or-unknown", **context) from exc

    def pdf_extract_text(self, reference_id: str, location_id: str, *,
                         start_page: int = 1, end_page: int | None = None,
                         allow_linked: bool = False, include_lines: bool = False):
        rid = _require_uuid(reference_id, "invalid-reference-id")
        lid = _require_uuid(location_id, "invalid-location-id")
        _require_int_range(start_page, 1, 100000, "invalid-page-range")
        effective_end = start_page + MAX_PDF_EXTRACT_PAGES - 1 if end_page is None else end_page
        _require_int_range(effective_end, start_page, 100000, "invalid-page-range")
        if effective_end - start_page + 1 > MAX_PDF_EXTRACT_PAGES:
            raise BridgeError("page-range-too-large")
        _require_bool(allow_linked, "invalid-boolean-flag")
        _require_bool(include_lines, "invalid-boolean-flag")
        attrs = {
            "id": rid,
            "locationId": lid,
            "startPage": str(start_page),
            "endPage": str(effective_end),
            "allowLinked": "true" if allow_linked else "false",
        }
        if include_lines:
            attrs["includeLines"] = "true"
        return self._execute_read("pdf-extract-text", attrs)

    def pdf_search_text(self, reference_id: str, location_id: str, query: str, *,
                        start_page: int = 0, end_page: int = 0,
                        limit: int = 20, allow_linked: bool = False):
        rid = _require_uuid(reference_id, "invalid-reference-id")
        lid = _require_uuid(location_id, "invalid-location-id")
        q = _require_nonempty_str(query, 512, "invalid-search-query")
        _require_int_range(start_page, 0, 100000, "invalid-page-range")
        _require_int_range(end_page, 0, 100000, "invalid-page-range")
        if start_page > 0 and end_page > 0 and end_page < start_page:
            raise BridgeError("invalid-page-range")
        _require_int_range(limit, 1, MAX_PDF_SEARCH_MATCHES, "invalid-limit")
        _require_bool(allow_linked, "invalid-boolean-flag")
        attrs = {
            "id": rid,
            "locationId": lid,
            "query": q,
            "limit": str(limit),
            "allowLinked": "true" if allow_linked else "false",
        }
        if start_page > 0:
            attrs["startPage"] = str(start_page)
        if end_page > 0:
            attrs["endPage"] = str(end_page)
        return self._execute_read("pdf-search-text", attrs)
