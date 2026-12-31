"""Structured read-only tools; project text is always returned as untrusted data."""
from __future__ import annotations

import base64
from bisect import bisect_left, bisect_right
import hashlib
import json
from pathlib import Path
import re
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
import io

from .client import FileClient, _require_uuid
from .execution import Execution, current_execution
from .hints import hint_for_code
from .index import build_index_from_snapshot, missing_index
from .write_proposals import (build_assign_categories_batch_proposal, build_create_categories_proposal,
                              build_undo_proposal)
from .safety import BridgeError, confined, format_error_envelope, publish_new, read_bytes, strict_json, xml


MAX_ATTACHMENT_TITLES = 50
ATTACHMENT_SECONDS = 60  # Clients give up on an answer after a few minutes.
# How the bridge answers for a title the open project does not have. It has no code of its own for that.
UNKNOWN_TITLE = "Titel-ID nicht im gebundenen Projekt: "


def write_guidance(control, read_only, missing=False):
    ready = False
    if control.get("outcome", "success") != "success":
        step = "Öffne das richtige Projekt und wähle Extras → Citavi Bridge verbinden… erneut."
    elif control.get("permanent_save_blocked"):
        step = "Speichern ist gesperrt, prüfe den letzten Auftrag und die Sicherung vor einem Neuabgleich."
    elif control.get("comparison_required") and not control.get("initial_plan_binding"):
        step = "Rufe compare_write_state auf, prüfe die Unterschiede und verfolge einen freigegebenen Neuabgleich mit bridge_status."
    elif control.get("save_pending"):
        if control.get("bridge_release") != control.get("adapter_release"):
            # Archives need matching releases, and an older bridge does not say whether it still accepts the save.
            step = (f"Eine angewendete Änderung ist noch nicht gespeichert, und Brücke {control.get('bridge_release')} und Erweiterung "
                    f"{control.get('adapter_release')} passen nicht zusammen. Bitte die Person, die Änderung in Citavi zu prüfen und dort "
                    "selbst zu speichern. Danach das passende Add-on installieren, Citavi neu starten, neu verbinden und compare_write_state aufrufen.")
        elif not control.get("pending_plan_sha256"):
            step = ("Das Speichern ist gescheitert, und save_project nimmt diesen Plan nicht mehr an. Die Änderung steht nur in Citavi. "
                    "Bitte die Person, sie dort zu prüfen, selbst zu speichern, Citavi neu zu starten und neu zu verbinden. "
                    "Danach compare_write_state aufrufen.")
        elif control.get("archive_anchor_valid") is False:
            step = (
                "Für den ausstehenden Plan fehlt ein gültiger Archivnachweis: "
                "create_archive, dann verify_archive_evidence und anschliessend "
                "save_project mit archive_evidence_path ausführen."
            )
        else:
            step = "Ein angewendeter Plan ist noch nicht gespeichert. Sage es der Person und speichere ihn mit save_project und pending_plan_sha256."
    elif control.get("bridge_release") != control.get("adapter_release"):
        step = (f"Brücke {control.get('bridge_release')} und Erweiterung {control.get('adapter_release')} passen nicht zusammen, "
                "installiere das passende Add-on und starte Citavi neu.")
    elif read_only:
        step = "Die Verbindung liest nur, für Änderungen richte einen Schreibmodus und die Werkzeuggruppe write ein."
    elif missing:
        step = "Prüfe die Sicherheitsdaten und verbinde das Projekt erneut."
    elif not control.get("write_selected"):
        step = "Die Person erlaubt das Schreiben im Brückenfenster, mit Ganze Sitzung für mehrere Änderungen oder mit Bis zum Speichern für eine. Danach genügt make_change."
    elif control.get("initial_plan_binding"):
        step = ("Der erste Plan braucht eine Sicherung: prepare_change, create_archive, verify_archive_evidence mit "
                "snapshot_or_plan_path=plan_path, dann apply_write_plan mit archive_evidence_path und save_project. Für die Sicherung "
                "gibt die Person im Brückenfenster PDF-Inhalte frei. Danach genügt make_change.")
    elif not control.get("bridge_writes_enabled") or control.get("sdk_dirty") or control.get("write_block_reason"):
        step = "Prüfe den Projektstand und offene Änderungen in Citavi vor dem nächsten Schreibauftrag."
    elif control.get("archive_anchor_valid") is False:
        step = ("Es fehlt eine Sicherung, die höchstens 24 Stunden alt ist. rebaseline_write_state ohne archive_evidence_path erstellt sie. "
                "Dafür gibt die Person im Brückenfenster PDF-Inhalte frei.")
    else:
        ready = True
        step = "Änderungen mit make_change ausführen. prepare_change nur, wenn die Person den Plan zuerst sehen will."
    return {"write_ready": ready, "next_step": step}


class Tools:
    def __init__(self, client: FileClient, *, adapter_read_only: bool = True, index=None):
        self.client, self.config = client, client.config
        self.adapter_read_only = bool(adapter_read_only)
        self.index = index

    def _control(self, context=None, **extra):
        return {"outcome": "success", "adapter_read_only": self.adapter_read_only, "remoteVerified": False,
                "readScope": "cloud-sdk-cache" if self.config.project_type == "DesktopCloud" else "local-sdk-state",
                **(context or {}), **extra}

    def _artifact(self, stem: str, suffix: str, data: bytes):
        if not isinstance(stem, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", stem):
            raise BridgeError("invalid-artifact-name")
        target = confined(self.config.output_root / (stem + "-" + uuid.uuid4().hex + suffix),
                          (self.config.output_root,), exists=False)
        publish_new(target, data)
        return {"path": str(target), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}

    def _input(self, value: str, suffix: str, limit: int):
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise BridgeError("absolute-input-path-required")
        if suffix == ".docx":
            # Only an explicitly named local Word file. Never extend the roots for
            # profiles, archives, attachments, write proposals or other operations.
            from .safety import exact_confined
            candidate = Path(value)
            if (value.startswith(("\\", "//")) or ":" in value[len(candidate.anchor):]
                    or candidate.suffix.lower() != ".docx" or candidate.is_reserved()):
                raise BridgeError("invalid-input-file")
            path = exact_confined(candidate, (Path(candidate.anchor),), exists=True)
        else:
            path = confined(Path(value), self.config.input_roots + (self.config.output_root,))
        if path.suffix.lower() != suffix or not path.is_file() or path.is_relative_to(self.config.bridge_root):
            raise BridgeError("invalid-input-file")
        return read_bytes(path, limit)

    def bridge_status(self):
        result, context = self.client.host_status() if isinstance(self.client, FileClient) else self.client.status()
        if result.get("name") != self.config.project_name or result.get("type") != self.config.project_type:
            raise BridgeError("status-project-mismatch", "failed-or-unknown", **context)
        try:
            total = int(result.attrib["total"])
            if total < 0:
                raise ValueError()
            writes, dirty = result.attrib["writes"].lower(), result.attrib["dirty"].lower()
            if writes not in ("true", "false") or dirty not in ("true", "false"):
                raise ValueError()
        except (KeyError, ValueError) as exc:
            raise BridgeError("invalid-status-data", "failed-or-unknown", **context) from exc
        extra_control: dict = {
            "bridge_writes_enabled": writes == "true",
            "pdf_read_allowed": result.get("pdfReadAllowed") == "true",
            "pdf_read_gate_available": result.get("pdfReadAllowed") in {"true", "false"},
            "sdk_dirty": dirty == "true",
        }
        for xml_attr, ctrl_key in (
            ("permanentSaveBlocked", "permanent_save_blocked"),
            ("comparisonRequired", "comparison_required"),
            ("initialPlanBinding", "initial_plan_binding"),
            ("archiveAnchorValid", "archive_anchor_valid"),
        ):
            if xml_attr in result.attrib:
                raw_bool = result.attrib[xml_attr].lower()
                if raw_bool not in ("true", "false"):
                    raise BridgeError("invalid-status-data", "failed-or-unknown", **context)
                extra_control[ctrl_key] = raw_bool == "true"
        for xml_attr, ctrl_key in (
            ("safetyPlanId", "safety_plan_id"),
            ("activePlanId", "active_plan_id"),
        ):
            if xml_attr in result.attrib:
                plan_id = result.attrib[xml_attr]
                if plan_id != "" and not re.fullmatch(r"[a-f0-9]{32}", plan_id):
                    raise BridgeError("invalid-status-data", "failed-or-unknown", **context)
                extra_control[ctrl_key] = plan_id
        for xml_attr, ctrl_key in (
            ("lastCheckboxResetReason", "last_checkbox_reset_reason"),
            ("safetyReason", "safety_reason"),
            ("lastSafetyReason", "last_safety_reason"),
        ):
            raw_val = (result.attrib.get(xml_attr) or "").strip()
            if raw_val and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", raw_val):
                extra_control[ctrl_key] = raw_val
        readiness = result.find("cloudReadiness")
        if readiness is not None:
            if "writeBlockReason" in readiness.attrib:
                reason = readiness.attrib["writeBlockReason"]
                if reason:
                    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", reason):
                        raise BridgeError("invalid-status-data", "failed-or-unknown", **context)
                    extra_control["write_block_reason"] = reason
            if "writeCheckbox" in readiness.attrib:
                wcb = readiness.attrib["writeCheckbox"].lower()
                if wcb not in ("true", "false"):
                    raise BridgeError("invalid-status-data", "failed-or-unknown", **context)
                extra_control["write_checkbox"] = wcb == "true"
        # IsDirty is an SDK observation. It cannot establish persistence or cloud synchronization.
        requires_review = (
            extra_control.get("comparison_required") is True
            or extra_control.get("permanent_save_blocked") is True
            or extra_control.get("last_checkbox_reset_reason") == "mutation-failure"
        )
        extra_control.update(
            save_status="unknown" if requires_review else "unverified",
            sdk_dirty_is_save_confirmation=False,
            project_may_contain_changes=requires_review or dirty == "true",
        )
        idx_st = self.index.index_status() if self.index is not None else missing_index()
        for k in ("index_present", "index_indexed_utc", "index_age_seconds", "index_stale", "index_stale_warning",
                  "index_schema_version", "index_expected_schema_version", "index_schema_current"):
            if k in idx_st:
                extra_control[k] = idx_st[k]
        if (
            extra_control.get("comparison_required") is True
            and extra_control.get("safety_plan_id")
            and extra_control.get("permanent_save_blocked") is False
        ):
            extra_control["hint"] = (
                "Vor dem naechsten Schreiben ist ein Abgleich gegen den letzten Planstand erforderlich. "
                "Bitte zuerst 'compare_write_state' (ohne Projektmutation und ohne Schreibfreigabe) aufrufen."
            )
        from .config import BRIDGE_RELEASE
        native = result.get("bridgeRelease", "") or context.get("bridge_release", "")
        if not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", native):
            native = "unbekannt"
        selected = result.get("writeSelected") == "true"
        extra_control.update(safety_missing=result.get("safetyMissing") != "false", bridge_release=native, adapter_release=BRIDGE_RELEASE,
                             save_pending=result.get("savePending") == "true", write_selected=selected)
        pending = result.get("savePendingPlan", "")
        if extra_control["save_pending"] and re.fullmatch(r"[a-f0-9]{64}", pending):
            extra_control["pending_plan_sha256"] = pending
        extra_control.update(write_guidance(extra_control, self.adapter_read_only,
                                            result.get("safetyMissing") != "false"))
        if result.get("confirmation") in {"each-plan", "off"}:
            extra_control["confirmation"] = result.get("confirmation")
        data: dict = {"project_name": result.get("name"), "project_type": result.get("type"), "total": total}
        version = result.get("citaviVersion", "")
        if re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){1,3}", version):
            data["citavi_version"] = version
        if result.get("citaviVersionTested") in {"true", "false"}:
            tested = result.get("citaviVersionTested") == "true"
            extra_control["citavi_version_tested"] = tested
            if not tested and result.get("untestedVersionConfirmed") != "true":
                extra_control.setdefault("hint", (
                    "Das Schreiben ist mit dieser Citavi-Version nicht geprueft und bleibt gesperrt, bis die Person es "
                    "im Brueckenfenster bei der Schreibfreigabe bestaetigt. Lesen ist moeglich."
                ))
        if self.config.project_type == "DesktopCloud" and self.config.project_path.startswith("cloud:"):
            data["cloud_id"] = self.config.project_path[6:]
        return {"control": self._control(context, **extra_control), "data": data}

    def list_references(self, offset: int = 0, limit: int = 50):
        result, context = self.client.list_references(offset, limit)
        refs = []
        try:
            total = int(result.attrib["total"])
            if total < 0 or len(result) > limit:
                raise ValueError()
            ids = set()
            for item in result:
                rid = item.attrib["id"]
                if (item.tag != "reference" or len(item) or str(uuid.UUID(rid)) != rid or rid in ids):
                    raise ValueError()
                ids.add(rid)
                scalar = scalar_data(item, context)
                refs.append({"id": rid, **({"title": scalar["value"]} if scalar["encoding"] == "text" else
                             {"title_encoding": scalar["encoding"], "title_base64": scalar["value_base64"]})})
        except (ValueError, KeyError) as exc:
            raise BridgeError("invalid-reference-list", "failed-or-unknown", **context) from exc
        return {"control": self._control(context, offset=offset, limit=limit, total=total), "data": {"references": refs}}

    def get_field(self, reference_id: str, field: str):
        result, context = self.client.get_field(reference_id, field)
        data = {"reference_id": reference_id, "field": field, **scalar_data(result, context)}
        return {"control": self._control(context), "data": data}

    def export_snapshot(self, name: str = "snapshot"):
        # Reject an invalid name before sending any bridge request.
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name):
            raise BridgeError("invalid-artifact-name")
        data, context = self.client.snapshot()
        try:
            artifact = self._artifact(name, ".xml", data)
        except OSError as exc:
            raise BridgeError("snapshot-export-failed", "failed-or-unknown", **context) from exc
        return {"control": self._control(context, local_artifact_created=True), "data": artifact}

    def _require_word_project(self, props) -> None:
        """docProps/custom.xml must name this project exactly once."""
        bindings = ["".join(n.itertext()) for n in props if n.get("name") == "CitaviDocumentProperty_8"]
        found = self.config.word_project(bindings[0]) if len(bindings) == 1 else ""
        if len(bindings) != 1 or not self.config.same_snapshot_project(found):
            expected = self.config.project_path
            if self.config.project_type == "DesktopCloud":
                expected = expected.removeprefix("cloud:")
            # Both values come from the person's own file and configuration. A foreign file's value is only shown.
            raise BridgeError("word-project-binding-mismatch", found_project=found[:200], expected_project=expected,
                              found_bindings=len(bindings))

    def plan_word_chapters(self, word_path: str, profile_path: str, snapshot_path: str | None = None):
        from .vendor.plan_word_chapters import plan_chapters_bytes

        word = self._input(word_path, ".docx", 128 * 1024 * 1024)
        profile = strict_json(self._input(profile_path, ".json", 64 * 1024))
        if not isinstance(profile, dict) or "heading_styles" not in profile:
            raise BridgeError("invalid-planner-profile")
        # Bound archive expansion before invoking the existing, reviewed planner.
        try:
            with zipfile.ZipFile(io.BytesIO(word)) as archive:
                entries = archive.infolist()
                if (len(entries) > 2000 or len({e.filename for e in entries}) != len(entries)
                        or sum(e.file_size for e in entries) > 512 * 1024 * 1024
                        or any(e.file_size > 64 * 1024 * 1024 for e in entries if e.filename.endswith(".xml"))):
                    raise BridgeError("word-archive-limits")
                # Fully decompress and CRC-check every XML part read by the planner BEFORE
                # any bridge request. Parse the same byte representation as the planner.
                parts = {entry.filename: xml(archive.read(entry), 64 * 1024 * 1024) for entry in entries
                         if entry.filename == "docProps/custom.xml" or
                         (entry.filename.startswith("word/") and entry.filename.endswith(".xml"))}
                props = parts["docProps/custom.xml"]
                if "word/document.xml" not in parts or "word/styles.xml" not in parts:
                    raise BridgeError("invalid-word-archive")
                self._require_word_project(props)
        except BridgeError:
            raise
        except Exception as exc:
            raise BridgeError("invalid-word-archive") from exc
        context = {}
        if snapshot_path is None:
            snapshot, context = self.client.snapshot()
            basis = "fresh-bridge-snapshot"
        else:
            snapshot = self._input(snapshot_path, ".xml", 64 * 1024 * 1024)
            basis = "provided-snapshot-not-current-database"
        root = xml(snapshot, 64 * 1024 * 1024)
        if (root.tag != "CitaviExchangeData" or root.find("References") is None
                or not self.config.same_snapshot_project(root.get("ConnectionIdentifier", ""))):
            raise BridgeError("planner-snapshot-project-mismatch")
        # The vendor's path entrypoint delegates to this identical byte entrypoint.
        # No full Word/snapshot temporary copies can remain after a host crash.
        try:
            plan = plan_chapters_bytes(word, snapshot, profile)
        except Exception as exc:
            raise BridgeError("planner-input-requires-review", "failed-or-unknown" if context else "rejected-before-publication",
                              planner_error=str(exc).encode("utf-8", "backslashreplace").decode("utf-8"), **context) from exc
        plan["comparison_basis"] = basis
        plan["provenance"] = {"comparison_basis": basis, **context,
                              "snapshot_source": snapshot_path if snapshot_path is not None else
                              str(self.client.session_dir / (context["request_id"] + ".snapshot.xml"))}
        payload = json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        artifact = self._artifact("word-chapters", ".json", payload)
        summary = {key: plan[key] for key in ("citations", "matched_sources", "links", "ready_for_review", "issues")}
        summary.update(artifact)
        return {"control": self._control(context, comparison_basis=basis, local_artifact_created=True), "data": summary}

    # --- Extended read-only live bridge tools (Stufe 2b / 2c) ---

    def sync_index(
        self,
        index_path: Path,
        allowed_roots: tuple[Path, ...],
        snapshot_path: str | None = None,
        publish_lock_path: Path | None = None,
        recheck_project=None,
    ):
        context = {}
        if snapshot_path is None:
            data, context = self.client.snapshot()
            source = "bridge-snapshot"
        else:
            data = self._input(snapshot_path, ".xml", 64 * 1024 * 1024)
            source = "provided-snapshot"
        meta = build_index_from_snapshot(
            index_path,
            data,
            allowed_roots=allowed_roots,
            same_project=self.config.same_snapshot_project,
            project_name=self.config.project_name,
            snapshot_source=source,
            publish_lock_path=publish_lock_path,
            recheck_project=recheck_project,
        )
        return {
            "control": self._control(
                context,
                local_artifact_created=True,
                snapshot_source=source,
                index_snapshot_sha256=meta["snapshot_sha256"],
                index_indexed_utc=meta["indexed_utc"],
                index_present=True,
                index_stale=False,
                index_schema_version=meta["index_schema_version"],
                index_expected_schema_version=meta["index_expected_schema_version"],
                index_schema_current=meta["index_schema_current"],
            ),
            "data": meta,
        }

    def list_categories_tree_live(self):
        result, context = self.client.list_categories_tree()

        def _walk(node):
            return {
                "id": node.get("id", ""),
                "name": node.get("name", ""),
                "classification": node.get("classification", ""),
                "reference_count": int(node.get("referenceCount", "0") or "0"),
                "knowledge_item_count": int(node.get("knowledgeItemCount", "0") or "0"),
                "children": [_walk(child) for child in node if child.tag == "category"],
            }

        categories = [_walk(child) for child in result if child.tag == "category"]
        total = int(result.get("totalCategories", str(len(categories))) or "0")
        return {
            "control": self._control(context, total_categories=total),
            "data": {"categories": categories},
        }

    def list_knowledge_items(self, reference_id: str | None = None, thoughts: bool = False,
                             offset: int = 0, limit: int = 50):
        result, context = self.client.list_knowledge_items(
            reference_id=reference_id, thoughts=thoughts, offset=offset, limit=limit,
        )
        items = []
        for node in result:
            if node.tag != "knowledgeItem":
                continue
            cs_node = node.find("coreStatement")
            txt_node = node.find("text")
            entry = {
                "id": node.get("id", ""),
                "item_type": node.get("knowledgeItemType", ""),
                "quotation_type": node.get("quotationType", ""),
                "core_statement_update_type": node.get("coreStatementUpdateType", ""),
                "page_range": node.get("pageRange", ""),
                "reference_id": node.get("referenceId", ""),
                "category_ids": [x for x in (node.get("categoryIds") or "").split(",") if x],
                "keyword_ids": [x for x in (node.get("keywordIds") or "").split(",") if x],
                "group_ids": [x for x in (node.get("groupIds") or "").split(",") if x],
                "highlight_annotation_ids": [x for x in (node.get("highlightAnnotationIds") or "").split(",") if x],
            }
            if cs_node is not None:
                entry.update(_named_scalar("core_statement", cs_node, context))
            if txt_node is not None:
                entry.update(_named_scalar("text", txt_node, context))
            items.append(entry)
        total = int(result.get("total", str(len(items))) or "0")
        return {
            "control": self._control(context, scope=result.get("scope", ""), offset=offset, limit=limit, total=total),
            "data": {"knowledge_items": items},
        }

    def list_organizer(self, category_id: str):
        result, context = self.client.list_organizer(category_id)
        items = []
        for node in result:
            if node.tag != "item":
                continue
            cs_node = node.find("coreStatement")
            entry = {
                "position": int(node.get("position", "0") or "0"),
                "id": node.get("id", ""),
                "item_type": node.get("knowledgeItemType", ""),
                "quotation_type": node.get("quotationType", ""),
                "reference_id": node.get("referenceId", ""),
                "page_range": node.get("pageRange", ""),
            }
            if cs_node is not None:
                entry.update(_named_scalar("core_statement", cs_node, context))
            items.append(entry)
        total = int(result.get("total", str(len(items))) or "0")
        return {
            "control": self._control(context, total=total, auto_sort=result.get("autoSort", "") == "true"),
            "data": {
                "category_id": result.get("categoryId", category_id),
                "category_name": result.get("categoryName", ""),
                "items": items,
            },
        }

    def list_project_entities_live(self, kind: str, query: str = "", offset: int = 0, limit: int = 50):
        result, context = self.client.list_project_entities(kind, query=query, offset=offset, limit=limit)
        entities = []
        for node in result:
            item = dict(node.attrib)
            for child in node:
                item.update(_named_scalar(child.tag, child, context))
            entities.append(item)
        total = int(result.get("total", str(len(entities))) or "0")
        return {
            "control": self._control(context, kind=kind, offset=offset, limit=limit, total=total),
            "data": {"query": query, "entities": entities},
        }

    def render_bibliography(self, reference_ids: list[str], style_id: str):
        result, context = self.client.render_bibliography(reference_ids, style_id)
        state = result.get("state")
        expected = reference_ids if state == "rendered" else []
        entries = result.findall("entry")
        if (result.get("styleId") != style_id or state not in ("rendered", "compilation-errors", "custom-code-disabled")
                or [e.get("referenceId") for e in entries] != expected
                or result.get("hasCompilationErrors") != ("true" if state == "compilation-errors" else "false")):
            raise BridgeError("invalid-bibliography-response", "failed-or-unknown", **context)
        rendered = []
        for entry in entries:
            runs = []
            for run in entry:
                if run.tag != "run":
                    raise BridgeError("invalid-bibliography-response", "failed-or-unknown", **context)
                flags = [x.strip() for x in run.get("format", "").split(",")]
                runs.append({**_named_scalar("text", run, context), "formats": flags,
                             "italic": "Italic" in flags, "small_caps": "SmallCaps" in flags})
            rendered.append({"reference_id": entry.get("referenceId"), "runs": runs})
        return {
            "control": self._control(context, state=state),
            "data": {"style_id": style_id, "style_name": result.get("styleName", ""), "entries": rendered,
                     "state": state, "compilation_errors": state == "compilation-errors",
                     "issues": [{"kind": i.get("kind"), "name": i.get("name")} for i in result.findall("issue")],
                     "next_action": {"compilation-errors": "Stil im Citavi-Stileditor prüfen.",
                                     "custom-code-disabled": "Stil mit eigenen Makros direkt in Citavi testen."}.get(state)},
        }

    def get_citation_style(self, limit: int = 100):
        result, context = self.client.get_citation_style(limit=limit)
        styles = [{"id": s.get("id", ""), "name": s.get("name", "")} for s in result if s.tag == "style"]
        return {
            "control": self._control(context, known_count=int(result.get("knownCount", str(len(styles))) or "0")),
            "data": {
                "active_style_id": result.get("activeStyleId", ""),
                "active_style_name": result.get("activeStyleName", ""),
                "custom_styles_dir7_exists": result.get("customStylesDir7Exists", "") == "true",
                "styles": styles,
                "loaded_styles": [dict(s.attrib) for s in result.findall("loadedStyle")],
            },
        }

    def find_citavi_duplicates_live(self, reference_id: str | None = None, limit: int = 100):
        result, context = self.client.find_citavi_duplicates(reference_id=reference_id, limit=limit)
        groups = []
        for node in result:
            if node.tag != "duplicateGroup":
                continue
            groups.append({
                "reference_id": node.get("referenceId", ""),
                "duplicate_ids": [x for x in (node.get("duplicateIds") or "").split(",") if x],
            })
        return {
            "control": self._control(context, group_count=int(result.get("groupCount", str(len(groups))) or "0")),
            "data": {"duplicate_groups": groups},
        }

    def lookup_identifier(self, identifier: str, identifier_type: str | None = None):
        result, context = self.client.lookup_identifier(identifier, identifier_type=identifier_type)
        found = result.get("found") == "true"
        candidate = None
        cand_node = result.find("candidate")
        if cand_node is not None:
            fields = {}
            authors = []
            for child in cand_node:
                if child.tag == "author":
                    authors.append({"last_name": child.get("lastName", ""), "first_name": child.get("firstName", "")})
                else:
                    sc = scalar_data(child, context)
                    fields[child.tag] = sc["value"] if sc["encoding"] == "text" else sc
            candidate = {
                "reference_type": cand_node.get("referenceType", ""),
                "fields": fields,
                "authors": authors,
            }
        return {
            "control": self._control(
                context,
                found=found,
                project_mutated=result.get("projectMutated") == "true",
            ),
            "data": {
                "identifier": result.get("identifier", identifier),
                "identifier_type": result.get("identifierType", ""),
                "duplicate_match_ids": [x for x in (result.get("duplicateMatchIds") or "").split(",") if x],
                "candidate": candidate,
            },
        }

    def export_ris(self, name: str = "export", reference_ids: list[str] | None = None):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name):
            raise BridgeError("invalid-artifact-name")
        data, result, context = self.client.export_ris(reference_ids=reference_ids)
        try:
            artifact = self._artifact(name, ".ris", data)
        except OSError as exc:
            raise BridgeError("ris-export-failed", "failed-or-unknown", **context) from exc
        artifact["reference_count"] = int(result.get("referenceCount", "0") or "0")
        return {
            "control": self._control(context, local_artifact_created=True),
            "data": artifact,
        }

    def list_attachments(self, reference_id: str | None = None, allow_linked: bool = False, reference_ids: list[str] | None = None):
        if reference_ids is None:
            if reference_id is None:
                raise BridgeError("missing-tool-arguments")
            return self._attachments_of(reference_id, allow_linked)
        if reference_id is not None or not 1 <= len(reference_ids) <= MAX_ATTACHMENT_TITLES:
            raise BridgeError("invalid-reference-ids")
        # Every ID is checked before the first request, so a typing error does not cost the whole list.
        wanted = [_require_uuid(value, "invalid-reference-ids") for value in reference_ids]
        if len(set(wanted)) != len(wanted):
            raise BridgeError("duplicate-reference-id")
        titles, failed, started = [], [], time.monotonic()
        for done, value in enumerate(wanted):
            if done and time.monotonic() - started > ATTACHMENT_SECONDS:
                wanted = wanted[done:]
                break
            try:
                reply = self._attachments_of(value, allow_linked)
            except BridgeError as exc:
                # Only a missing title concerns this title alone. A closed project or a lost permission ends the whole call.
                error = exc.details.get("bridge_error", "")
                if exc.code != "bridge-reported-failure" or not error.startswith(UNKNOWN_TITLE):
                    exc.details["reference_id"] = value
                    raise
                failed.append({"reference_id": value, "bridge_error": error})
                continue
            titles.append(reply["data"])
        else:
            wanted = []
        data: dict = {"titles": titles}
        if failed:
            data["failed"] = failed
        if wanted:
            data["not_checked"] = wanted
        return {"control": self._control({}, session=self.config.session, count=sum(len(item["attachments"]) for item in titles)),
                "data": data}

    def _attachments_of(self, reference_id: str, allow_linked: bool):
        result, context = self.client.list_attachments(reference_id, allow_linked=allow_linked)

        def _parse_att(node):
            notes_node = node.find("notes")
            entry = {
                "location_id": node.get("locationId", ""),
                "location_type": node.get("locationType", ""),
                "linked_resource_type": node.get("linkedResourceType", ""),
                "storage": node.get("storage", ""),
                "original_name": node.get("originalName", ""),
                "uri": node.get("uri", ""),
                "cached": node.get("cached") == "true",
            }
            if node.get("fileSize"):
                try:
                    entry["file_size"] = int(node.attrib["fileSize"])
                except ValueError:
                    pass
            if notes_node is not None:
                entry.update(_named_scalar("notes", notes_node, context))
            return entry

        attachments = [_parse_att(node) for node in result if node.tag == "attachment"]
        parent_attachments = [_parse_att(node) for node in result if node.tag == "parentAttachment"]
        data: dict = {"reference_id": result.get("referenceId", reference_id), "attachments": attachments}
        ctrl_extra: dict = {"count": len(attachments)}
        if result.get("parentReferenceId"):
            data["parent_reference_id"] = result.get("parentReferenceId", "")
            data["parent_title"] = result.get("parentTitle", "")
            data["parent_attachments"] = parent_attachments
            ctrl_extra["parent_count"] = len(parent_attachments)
        return {
            "control": self._control(context, **ctrl_extra),
            "data": data,
        }

    def export_attachment(self, reference_id: str, location_id: str, name: str = "attachment",
                          trigger_cache: bool = True, allow_linked: bool = False):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name):
            raise BridgeError("invalid-artifact-name")
        data, result, context = self.client.export_attachment(
            reference_id, location_id, trigger_cache=trigger_cache, allow_linked=allow_linked,
        )
        raw_file = result.get("file", "")
        ext = Path(raw_file).suffix.lower() if raw_file else ".bin"
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
            ext = ".bin"
        try:
            artifact = self._artifact(name, ext, data)
        except OSError as exc:
            raise BridgeError("attachment-export-failed", "failed-or-unknown", **context) from exc
        artifact.update({
            "reference_id": result.get("referenceId", reference_id),
            "location_id": result.get("locationId", location_id),
            "storage": result.get("storage", ""),
            "original_name": result.get("originalName", ""),
            "cache_triggered": result.get("cacheTriggered") == "true",
        })
        return {
            "control": self._control(context, local_artifact_created=True, cache_triggered=artifact["cache_triggered"]),
            "data": artifact,
        }

    @staticmethod
    def _line_text(ln: dict) -> str:
        if "text" in ln and isinstance(ln["text"], str):
            return ln["text"]
        if "text_base64" in ln and isinstance(ln["text_base64"], str):
            import base64 as _b64
            try:
                return _b64.b64decode(ln["text_base64"]).decode("utf-16-le", errors="replace")
            except Exception:
                return ""
        return ""

    @staticmethod
    def _reading_order(lines: list[dict]) -> list[dict]:
        """Sort lines top to bottom. Text columns are read one after the other, not row by row.

        A gutter counts only if at least two rows have long lines on both sides and most long lines keep clear of it.
        Lines across the gutter, such as titles, divide the page into bands. Further columns are found by recursion.
        """
        def middle(ln: dict) -> float:
            return (ln["y1"] + ln["y2"]) / 2.0

        ordered = sorted(lines, key=lambda ln: (-round(middle(ln), 1), ln["x1"]))
        long_lines = [ln for ln in ordered if len(Tools._line_text(ln).strip()) >= 12]
        starts, ends = sorted(ln["x1"] for ln in long_lines), sorted(ln["x2"] for ln in long_lines)
        best, gutter = 1, 0.0
        for end in dict.fromkeys(ends):
            on_left, on_right = bisect_right(ends, end), len(starts) - bisect_left(starts, end)
            if min(on_left, on_right) > best and 2 * (on_left + on_right) >= len(long_lines):
                best, gutter = min(on_left, on_right), (end + starts[len(starts) - on_right]) / 2.0
        if best < 2:
            return ordered
        left, right, across = [], [], []
        for ln in ordered:
            (left if ln["x2"] <= gutter else right if ln["x1"] >= gutter else across).append(ln)
        long_right = [ln for ln in right if len(Tools._line_text(ln).strip()) >= 12]
        rows = sum(
            any(min(a["y2"], b["y2"]) > max(a["y1"], b["y1"]) for b in long_right)
            for a in left if len(Tools._line_text(a).strip()) >= 12
        )
        if rows < 2:
            return ordered
        columns = left + right
        dividers = []
        for ln in across:
            # A line that shares its row with a column line, such as a number in the gutter, belongs to a column.
            if any(2 * abs(middle(ln) - middle(c)) < min(ln["y2"] - ln["y1"], c["y2"] - c["y1"]) for c in columns):
                (left if ln["x1"] + ln["x2"] < 2 * gutter else right).append(ln)
            else:
                dividers.append(ln)
        dividers.sort(key=middle, reverse=True)
        result: list[dict] = []
        top = float("inf")
        for divider in [*dividers, None]:
            bottom = middle(divider) if divider else float("-inf")
            for column in (left, right):
                result += Tools._reading_order([ln for ln in column if bottom < middle(ln) <= top])
            if divider:
                result.append(divider)
            top = bottom
        return result

    @staticmethod
    def _attach_margin_numbers(lines: list[dict], *, page_rotation: int = 0) -> tuple[list[dict], str]:
        """Attach standalone margin-column numbers (e.g. Randnummern '946', '12a') to nearest same-side body lines by y-overlap.

        Skips geometric margin matching on rotated pages (where PDFTron GetBBox returns unrotated coordinates).
        """
        if not lines:
            return lines, ""
        if page_rotation != 0:
            return lines, "\n".join(Tools._line_text(ln) for ln in lines)
        margin_re = re.compile(r"^\d{1,5}[a-z]?\Z")
        long_lines = [ln for ln in lines if len(Tools._line_text(ln).strip()) >= 12]
        if not long_lines:
            return lines, "\n".join(Tools._line_text(ln) for ln in lines)
        body_x1 = sorted(ln["x1"] for ln in long_lines)[len(long_lines) // 4]
        body_x2 = sorted(ln["x2"] for ln in long_lines)[(3 * len(long_lines)) // 4]
        margin_tokens: list[tuple[dict, str]] = []
        body_lines: list[dict] = []
        for ln in lines:
            txt = Tools._line_text(ln).strip()
            in_left_margin = ln["x2"] <= body_x1 + 8.0
            in_right_margin = ln["x1"] >= body_x2 - 8.0
            if margin_re.fullmatch(txt) and (in_left_margin or in_right_margin):
                side = "left" if in_left_margin and not in_right_margin else "right"
                margin_tokens.append((ln, side))
            else:
                body_lines.append(dict(ln))
        body_lines.sort(key=lambda ln: (-round((ln["y1"] + ln["y2"]) / 2.0, 1), ln["x1"]))
        unmatched_tokens: list[dict] = []
        for tok, side in margin_tokens:
            ty = (tok["y1"] + tok["y2"]) / 2.0
            best_idx = None
            best_score: tuple[int, int, float, float] | None = None
            for idx, bl in enumerate(body_lines):
                by = (bl["y1"] + bl["y2"]) / 2.0
                y_dist = abs(ty - by)
                y_overlap = min(tok["y2"], bl["y2"]) - max(tok["y1"], bl["y1"])
                if y_overlap <= 0.0 and y_dist > 6.0:
                    continue
                x_dist = abs(bl["x1"] - tok["x2"]) if side == "left" else abs(tok["x1"] - bl["x2"])
                # Prioritize explicit vertical overlap first, then same-column horizontal proximity (near <= 120pt vs far column), then exact y & x distance.
                score = (0 if y_overlap > 0.0 else 1, 0 if x_dist <= 120.0 else 1, y_dist, x_dist)
                if best_score is None or score < best_score:
                    best_score = score
                    best_idx = idx
            if best_idx is not None:
                existing_rn = body_lines[best_idx].get("margin_number")
                tok_txt = Tools._line_text(tok).strip()
                body_lines[best_idx]["margin_number"] = f"{existing_rn}, {tok_txt}" if existing_rn else tok_txt
            else:
                unmatched_tokens.append(dict(tok))
        combined = Tools._reading_order(body_lines + unmatched_tokens)
        rendered = []
        for bl in combined:
            rn = bl.get("margin_number")
            txt = Tools._line_text(bl)
            rendered.append(f"[Rn. {rn}] {txt}" if rn else txt)
        return combined, "\n".join(rendered)

    def pdf_extract_text(self, reference_id: str, location_id: str,
                         start_page: int = 1, end_page: int | None = None,
                         allow_linked: bool = False, include_lines: bool = False,
                         merge_margin_numbers: bool = False):
        want_lines = bool(include_lines or merge_margin_numbers)
        result, context = self.client.pdf_extract_text(
            reference_id, location_id, start_page=start_page, end_page=end_page,
            allow_linked=allow_linked, include_lines=want_lines,
        )
        pages = []
        for node in result:
            if node.tag != "page":
                continue
            text_child = node.find("text")
            if text_child is not None:
                text_fields = _named_scalar("text", text_child, context)
            else:
                text_fields = _named_scalar("text", node, context)
            page_rot = int(node.get("rotation", "0") or "0")
            entry: dict = {
                "number": int(node.get("number", "0") or "0"),
                "label": node.get("label", ""),
                **text_fields,
            }
            if page_rot != 0:
                entry["rotation"] = page_rot
            if want_lines:
                parsed_lines = []
                for ln_node in node.findall("line"):
                    ln_scalar = _named_scalar("text", ln_node, context)
                    parsed_lines.append({
                        "x1": float(ln_node.get("x1", "0") or "0"),
                        "y1": float(ln_node.get("y1", "0") or "0"),
                        "x2": float(ln_node.get("x2", "0") or "0"),
                        "y2": float(ln_node.get("y2", "0") or "0"),
                        **ln_scalar,
                    })
                if page_rot == 0:
                    parsed_lines = self._reading_order(parsed_lines)
                else:
                    parsed_lines.sort(key=lambda ln: (-round((ln["y1"] + ln["y2"]) / 2.0, 1), ln["x1"]))
                if merge_margin_numbers:
                    merged_lines, rendered_text = self._attach_margin_numbers(parsed_lines, page_rotation=page_rot)
                    entry["lines"] = merged_lines
                    entry["text_with_margin_numbers"] = rendered_text
                else:
                    entry["lines"] = parsed_lines
            pages.append(entry)
        return {
            "control": self._control(
                context,
                total_pages=int(result.get("totalPages", "0") or "0"),
                start_page=int(result.get("startPage", str(start_page)) or "0"),
                end_page=int(result.get("endPage", "0") or "0"),
                truncated=result.get("truncated") == "true",
                include_lines=want_lines,
                merge_margin_numbers=bool(merge_margin_numbers),
            ),
            "data": {
                "reference_id": result.get("referenceId", reference_id),
                "location_id": result.get("locationId", location_id),
                "pages": pages,
            },
        }

    def pdf_search_text(self, reference_id: str, location_id: str, query: str,
                        start_page: int = 0, end_page: int = 0,
                        limit: int = 20, allow_linked: bool = False):
        result, context = self.client.pdf_search_text(
            reference_id, location_id, query,
            start_page=start_page, end_page=end_page, limit=limit, allow_linked=allow_linked,
        )
        matches = []
        for node in result:
            if node.tag != "match":
                continue
            entry = {
                "index": int(node.get("index", "0") or "0"),
                "page": int(node.get("page", "0") or "0"),
                "quads": node.get("quads", ""),
            }
            txt_node = node.find("text")
            amb_node = node.find("ambient")
            if txt_node is not None:
                entry.update(_named_scalar("text", txt_node, context))
            if amb_node is not None:
                entry.update(_named_scalar("ambient", amb_node, context))
            matches.append(entry)
        return {
            "control": self._control(context, match_count=int(result.get("matchCount", str(len(matches))) or "0")),
            "data": {
                "reference_id": result.get("referenceId", reference_id),
                "location_id": result.get("locationId", location_id),
                "matches": matches,
            },
        }

    def list_word_placeholders(
        self,
        word_path: str,
        *,
        max_level: int = 3,
        only_with_suffix_or_prefix: bool = False,
        reference_id: str = "", footnote_id: str = "", footnote_number: int | None = None,
        footnotes_only: bool = False, limit: int = 100, offset: int = 0,
    ):
        from .word_placeholders import extract_word_placeholders_bytes

        if not 1 <= limit <= 500 or offset < 0 or (footnote_number is not None and footnote_number < 0):
            raise BridgeError("invalid-placeholder-range")
        word_bytes = self._input(word_path, ".docx", 128 * 1024 * 1024)
        extracted = extract_word_placeholders_bytes(
            word_bytes,
            max_level=max_level,
            only_with_suffix_or_prefix=only_with_suffix_or_prefix,
        )
        del extracted["titles_by_path"], extracted["headings_without_contents_line"]
        filtered = [p for p in extracted["placeholders"]
                    if (not reference_id or p["reference_id"].casefold() == reference_id.casefold())
                    and (not (footnotes_only or footnote_id or footnote_number is not None)
                         or p["location"] == "footnote")
                    and (not footnote_id or p["note_id"] == footnote_id)
                    and (footnote_number is None or p["footnote_number"] == footnote_number)]
        page = filtered[offset:offset + limit]
        extracted.update(placeholders=page, total=len(filtered), returned=len(page), offset=offset,
                         limit=limit, has_more=offset + len(page) < len(filtered))
        return {
            "control": self._control(local_artifact_created=False),
            "data": extracted,
        }

    def chapter_store(self):
        from .chapter_sync import Store

        if self.index is None:
            raise BridgeError("index-not-built")
        # Bound to the project: after setup_rebind the notes of the old one are not used.
        bound = hashlib.sha256(self.config.project_path.encode("utf-8")).hexdigest()[:16]
        return Store(self.index.db_path.parent / "chapter-sync" / bound)

    def chapter_inputs(self) -> tuple[dict, list, dict]:
        """Titles from the index and the live category tree, the two things the chapter sync compares with."""
        # Without the index every title would look unassigned.
        if self.index is None:
            raise BridgeError("index-not-built")
        with self.index._connect() as conn:
            meta = self.index._read_meta(conn)  # Enforce project binding (fail closed!)
            rows = conn.execute("SELECT id, title, parent_id, relations_json FROM references_tbl").fetchall()
        references = {
            r["id"]: {"title": r["title"], "parent_id": (r["parent_id"] or "").strip(), "category_ids": [
                str(c) for c in (json.loads(r["relations_json"]) if r["relations_json"] else {}).get("category_ids") or []]}
            for r in rows
        }
        answer = self.list_categories_tree_live()
        if answer.get("control", {}).get("outcome", "success") != "success":
            raise BridgeError(answer["control"].get("code", "category-tree-unavailable"))
        return references, answer.get("data", {}).get("categories") or [], meta

    def plan_chapter_category_diff(self, word_path: str, *, max_level: int = 3, numbered: bool = False,
                                   uncited_category: str | None = None):
        from .chapter_sync import build_plan, examples
        from .word_placeholders import extract_word_placeholders_bytes

        if uncited_category is not None:
            uncited_category = uncited_category.strip()
            if not uncited_category or len(uncited_category) > 250 or not uncited_category.isprintable():
                raise BridgeError("invalid-category-name")
        word_bytes = self._input(word_path, ".docx", 128 * 1024 * 1024)
        try:
            with zipfile.ZipFile(io.BytesIO(word_bytes)) as archive:
                entries = [e for e in archive.infolist() if e.filename == "docProps/custom.xml"]
                if len(entries) > 1 or any(e.file_size > 64 * 1024 * 1024 for e in entries):
                    raise BridgeError("word-archive-limits")
                properties = xml(archive.read(entries[0]), 64 * 1024 * 1024) if entries else ()
        except BridgeError:
            raise
        except Exception as exc:
            raise BridgeError("invalid-word-archive") from exc
        self._require_word_project(properties)
        extracted = extract_word_placeholders_bytes(word_bytes, max_level=max_level, numbered=numbered)

        store = self.chapter_store()
        references, tree, meta = self.chapter_inputs()
        plan = build_plan(extracted, tree, references, store.state(), uncited_category)
        plan.update(max_level=max_level, numbered=numbered, uncited_category=uncited_category,
                    word_sha256=hashlib.sha256(word_bytes).hexdigest())
        plan_id = store.save_plan(plan)
        index_age = {k: v for k, v in self.index.freshness_control(meta).items() if k.startswith("index_")}
        return {
            "control": self._control(local_artifact_created=True, **index_age),
            "data": {
                "plan_id": plan_id,
                "summary": plan["summary"],
                "examples": examples(plan, references),
                "removals_withheld": plan["removals_withheld"],
                "uncovered_citations": plan["uncovered_citations"][:20],
                "unresolved_references": plan["unresolved_references"][:20],
                "apply": {"operation": "apply_chapter_plan", "arguments": {"plan_id": plan_id}},
            },
        }

    def chapter_next_step(self, plan_id: str, direction: str = "apply"):
        """The next write plan of a chapter sync, computed from the live state so that an interrupted run continues."""
        from . import chapter_sync as sync

        store = self.chapter_store()
        plan = store.plan(plan_id)
        progress = store.progress(plan_id)
        if direction == "undo" and not progress:
            raise BridgeError("chapter-plan-not-applied")
        if progress is None:
            progress = {"state_before": store.state(), "steps": [], "pending": None, "undone": False}
            state = store.state() or sync.empty_state()
            adopted = plan["adopted"]
            for cid, title in adopted["categories"].items():
                state["categories"].setdefault(cid, {"title": title})
            for rid, ids in adopted["assignments"].items():
                state["assignments"][rid] = sorted({*state["assignments"].get(rid, []), *ids})
            store.save_state(state)
            store.save_progress(plan_id, progress)
        if progress["undone"]:
            raise BridgeError("chapter-plan-undone")

        references, tree, _ = self.chapter_inputs()
        categories = sync.flatten(tree)
        current = {rid: row["category_ids"] for rid, row in references.items()}
        self._chapter_settle(store, plan, progress, categories, current)

        if direction == "undo":
            if not progress["steps"]:
                store.save_state(progress["state_before"])
                progress["undone"] = True
                store.save_progress(plan_id, progress)
                return self._chapter_answer({"done": True})
            step = progress["steps"][-1]
            if step["kind"] == "rename":
                xml_text = self._rename_proposal([{"id": r["id"], "expected_name": r["new_name"],
                                                   "new_name": r["expected_name"]} for r in step["rows"]])
            elif step["kind"] == "assign":
                xml_text = self._assign_proposal([{"reference_id": r["reference_id"], "expected_ids": r["target_ids"],
                                                   "target_ids": r["expected_ids"]} for r in step["rows"]])
            elif step.get("undo"):
                xml_text = build_undo_proposal(step["undo"]["undo_operation"], step["undo"]["undo_request_id"],
                                               original_session_token=step["undo"].get("original_session_token", ""))
            else:
                raise BridgeError("chapter-undo-incomplete", categories=step["ids"][:20])
            progress.update(pending=step, direction="undo")
            store.save_progress(plan_id, progress)
            return self._chapter_answer({"done": False, "kind": step["kind"], "proposal_xml": xml_text,
                                         "remaining_steps": len(progress["steps"])})

        renames = []
        for row in plan["renames"]:
            name = categories.get(row["id"], {}).get("name")
            if name == row["expected_name"]:
                renames.append(row)
            elif name != row["new_name"]:
                raise BridgeError("chapter-plan-outdated")
        batches = [] if renames else sync.create_batches(plan["creates"], categories)
        rows = [] if renames or batches else sync.pending_assignments(plan, categories, current)
        if renames:
            step = {"kind": "rename", "rows": sync.rename_batches(renames, categories)[0]}
            xml_text = self._rename_proposal(step["rows"])
        elif batches:
            step = {"kind": "create", "paths": batches[0], "before_ids": sorted(categories)}
            xml_text = build_create_categories_proposal(batches[0])
        elif rows:
            step = {"kind": "assign", "rows": rows[:sync.TITLES_PER_PLAN]}
            xml_text = self._assign_proposal(step["rows"])
        else:
            return self._chapter_answer({"done": True, "steps": len(progress["steps"])})
        progress.update(pending=step, direction="apply")
        store.save_progress(plan_id, progress)
        return self._chapter_answer({"done": False, "kind": step["kind"], "proposal_xml": xml_text,
                                     "titles_left": len(rows), "renames_left": len(renames),
                                     "create_packages_left": len(batches)})

    def chapter_step_done(self, plan_id: str, direction: str = "apply", undo: dict | None = None):
        """Citavi carried the pending step out."""
        from . import chapter_sync as sync

        store = self.chapter_store()
        plan = store.plan(plan_id)
        progress = store.progress(plan_id)
        step = progress and progress.get("pending")
        if step:
            tree = self.list_categories_tree_live()["data"]["categories"] if step["kind"] == "create" else []
            self._chapter_record(store, plan, progress, sync.flatten(tree), direction, undo)
        return self._chapter_answer({"recorded": bool(step), "steps": len(progress["steps"]) if progress else 0})

    def chapter_step_unsaved(self, plan_id: str, undo: dict | None = None):
        """Applied but not saved: nothing is noted as done yet, only how to take it back."""
        store = self.chapter_store()
        progress = store.progress(plan_id)
        if progress and progress.get("pending") and progress.get("direction") == "apply" and undo:
            progress["pending"]["undo_facts"] = undo
            store.save_progress(plan_id, progress)
        return self._chapter_answer({})

    def chapter_save_pending(self):
        return self._chapter_answer({"pending": bool(self.bridge_status()["control"].get("save_pending"))})

    def _chapter_settle(self, store, plan, progress, categories, current) -> None:
        """A step whose answer was lost: recorded if Citavi shows it, otherwise forgotten and computed again."""
        step = progress.get("pending")
        if not step:
            return
        from .chapter_sync import find_path

        reverse = progress.get("direction") == "undo"
        if step["kind"] == "rename":
            name = "expected_name" if reverse else "new_name"
            done = all(categories.get(r["id"], {}).get("name") == r[name] for r in step["rows"])
        elif step["kind"] == "assign":
            ids = "expected_ids" if reverse else "target_ids"
            done = all(sorted(current.get(r["reference_id"], [])) == sorted(r[ids]) for r in step["rows"])
        elif reverse:
            done = not any(cid in categories for cid in step["ids"])
        else:
            done = all(find_path(categories, path) for path in step["paths"])
        if done:
            self._chapter_record(store, plan, progress, categories, "undo" if reverse else "apply", None)
        else:
            progress["pending"] = None

    def _chapter_record(self, store, plan, progress, categories, direction, undo) -> None:
        from . import chapter_sync as sync

        step, progress["pending"] = progress["pending"], None
        state = store.state() or sync.empty_state()
        reverse = direction == "undo"
        if step["kind"] == "create":
            if reverse:
                for cid in step["ids"]:
                    state["categories"].pop(cid, None)
            else:
                step["ids"] = sorted(set(categories) - set(step.pop("before_ids")))
                kept = step.pop("undo_facts", None)
                step["undo"] = (undo or kept or {}).get("arguments")
                for cid in step["ids"]:
                    path = json.dumps(sync.path_of(categories, cid), ensure_ascii=False)
                    state["categories"][cid] = {"title": plan["headings"].get(path, categories[cid]["name"])}
        elif step["kind"] == "assign":
            for row in step["rows"]:
                before, after = set(row["expected_ids"]), set(row["target_ids"])
                added, removed = after - before, before - after
                if reverse:
                    added, removed = removed, added
                owned = (set(state["assignments"].get(row["reference_id"], [])) | added) - removed
                if owned:
                    state["assignments"][row["reference_id"]] = sorted(owned)
                else:
                    state["assignments"].pop(row["reference_id"], None)
        if reverse:
            progress["steps"].pop()
        else:
            progress["steps"].append(step)
        store.save_state(state)
        store.save_progress(plan["plan_id"], progress)

    def _chapter_answer(self, data: dict) -> dict:
        return {"control": self._control(), "data": data}

    @staticmethod
    def _rename_proposal(rows: list[dict]) -> str:
        proposal = ET.Element("proposal", operation="rename-categories")
        for row in rows:
            ET.SubElement(proposal, "rename", id=row["id"], expectedName=row["expected_name"], newName=row["new_name"], anywhere="true")
        return ET.tostring(proposal, encoding="unicode")

    @staticmethod
    def _assign_proposal(rows: list[dict]) -> str:
        proposal = ET.fromstring(build_assign_categories_batch_proposal(rows))
        for assignment in proposal.findall("assignment"):
            # The bridge empties a title only when the order says so.
            if not assignment.get("targetIds"):
                assignment.set("allowClear", "true")
        return ET.tostring(proposal, encoding="unicode")


def _named_scalar(field_name: str, node, context) -> dict:
    scalar = scalar_data(node, context)
    if scalar["encoding"] == "text":
        return {field_name: scalar["value"]}
    return {
        f"{field_name}_encoding": scalar["encoding"],
        f"{field_name}_base64": scalar["value_base64"],
    }


def scalar_data(node, context):
    if len(node):
        raise BridgeError("non-scalar-response", "failed-or-unknown", **context)
    value, encoding = node.text or "", node.get("encoding", "")
    if not encoding:
        return {"encoding": "text", "value": value}
    try:
        if encoding != "base64-utf16le":
            raise ValueError()
        raw = base64.b64decode(value, validate=True)
        if len(raw) % 2 or base64.b64encode(raw).decode() != value:
            raise ValueError()
    except ValueError as exc:
        raise BridgeError("invalid-scalar-encoding", "failed-or-unknown", **context) from exc
    return {"encoding": encoding, "value_base64": value}


ALLOWED_LIVE_TOOLS = frozenset({
    "bridge_status",
    "list_references",
    "get_field",
    "export_snapshot",
    "plan_word_chapters",
    "list_word_placeholders",
    "plan_chapter_category_diff",
    "chapter_next_step",
    "chapter_step_done", "chapter_step_unsaved", "chapter_save_pending",
    "sync_index",
    "list_categories_tree_live",
    "list_knowledge_items",
    "list_organizer",
    "list_project_entities_live",
    "get_citation_style",
    "render_bibliography",
    "find_citavi_duplicates_live",
    "lookup_identifier",
    "export_ris",
    "list_attachments",
    "export_attachment",
    "pdf_extract_text",
    "pdf_search_text",
})


def invoke(tools: Tools, tool_name: str, /, **arguments):
    """Explicit allowlist dispatch for read-only live bridge tools."""
    if tool_name not in ALLOWED_LIVE_TOOLS:
        raise BridgeError("unknown-tool")
    execution = Execution()
    token = current_execution.set(execution)
    try:
        return getattr(tools, tool_name)(**arguments)
    except BridgeError as exc:
        outcome = "failed-or-unknown" if execution.published and exc.outcome == "rejected-before-publication" else exc.outcome
        payload = format_error_envelope(
            exc,
            outcome=outcome,
            session=tools.config.session,
            adapter_read_only=tools.adapter_read_only,
            extra_context=execution.context,
            hint_resolver=hint_for_code,
        )
        payload["control"]["readScope"] = (
            "cloud-sdk-cache" if tools.config.project_type == "DesktopCloud" else "local-sdk-state"
        )
        return payload
    except Exception:
        # Do not expose arbitrary filesystem exception text as operational instructions.
        return {"control": tools._control(outcome="failed-or-unknown" if execution.published else "rejected-before-publication",
                                          code="local-processing-error", **execution.context), "data": {}}
    finally:
        current_execution.reset(token)


def invoke_offline(fn, *, session: str | None = None, adapter_read_only: bool = True):
    """Execute a local offline/index tool with the same strict control/data contract."""
    try:
        ctrl, data = fn()
        return {
            "control": {
                "outcome": "success",
                "adapter_read_only": adapter_read_only,
                "remoteVerified": False,
                "session": session,
                **ctrl,
            },
            "data": data,
        }
    except BridgeError as exc:
        return format_error_envelope(
            exc,
            session=session,
            adapter_read_only=adapter_read_only,
            hint_resolver=hint_for_code,
        )
    except Exception:
        return {
            "control": {
                "outcome": "rejected-before-publication",
                "code": "local-processing-error",
                "session": session,
                "adapter_read_only": adapter_read_only,
                "remoteVerified": False,
            },
            "data": {},
        }
