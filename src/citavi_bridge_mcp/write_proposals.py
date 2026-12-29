"""Typed XML proposal builders for bruecke-10.1 planned writes (B1).

Every builder validates arguments strictly BEFORE constructing XML via
xml.etree.ElementTree (preventing XML injection) and targets an exact
non-delete schema accepted by bruecke-10.1 (WritePlans.cs, KnowledgeAndPdfEdits.cs,
OrganizeAndStyleEdits.cs). Every builder feeds into PlanWriteTransport.prepare_write_plan
and never mutates a Citavi project directly.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from datetime import date

from .safety import BridgeError

# Editable Citavi fields matching bridge/CitaviBridge.cs.in Editable / IsEditable 1:1 (bruecke-10.1).
# Keep this scalar whitelist identical to CitaviMacro.Editable.
# The SDK models the Publisher input as a link, verified by its own relation plan.
FIELD_LINKS = {"Publisher": "set-publishers"}
EDITABLE_FIELDS = frozenset({
    "Title",
    "Subtitle",
    "ShortTitle",
    "PlaceOfPublication",
    "Year",
    "Date",
    "Edition",
    "SpecificField1",
    "CustomField2",
    "PageRange",
    "Volume",
    "Number",
    "OnlineAddress",
    "CitationKey",
    "TitleSupplement",
    "Doi",
    "Isbn",
    "AccessDate",
})

QUOTATION_TYPES = frozenset({
    "None", "DirectQuotation", "IndirectQuotation", "Summary", "Comment", "Highlight", "QuickReference",
})
HIGHLIGHT_COLORS = frozenset({"Yellow", "Red", "Green", "Blue", "Orange"})
TASK_IMPORTANCES = frozenset({"Low", "Middle", "High"})
TASK_STATES = frozenset({"NotStarted", "Started", "Advanced", "Done"})
UNDO_OPERATIONS = frozenset({"undo", "undo-persons", "undo-relations", "undo-knowledge", "undo-organize", "undo-composite"})

_HEX32_RE = re.compile(r"^[0-9a-f]{32}\Z")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}\Z")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}\Z")


def _require_uuid(value: object, code: str = "invalid-uuid") -> str:
    if type(value) is not str:
        raise BridgeError(code)
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError) as exc:
        raise BridgeError(code) from exc
    return value


def _require_safe_text(value: object, *, max_len: int = 200_000, allow_empty: bool = False, code: str = "invalid-text-value") -> str:
    if type(value) is not str or "\x00" in value or "\ufffd" in value or len(value) > max_len:
        raise BridgeError(code)
    if not allow_empty and not value.strip():
        raise BridgeError(code)
    return value


def _require_uuid_list(values: object, *, max_items: int = 50, code: str = "invalid-id-list") -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > max_items:
        raise BridgeError(code)
    seen: list[str] = []
    for v in values:
        uid = _require_uuid(v, code)
        if uid not in seen:
            seen.append(uid)
    return seen


def _serialize_proposal(root: ET.Element) -> str:
    # A raw CR in element text would be read back as LF, and the bridge compares old values exactly.
    return ET.tostring(root, encoding="unicode").replace("\r", "&#xD;")


def build_apply_batch_proposal(reference_id: str, field: str, value: str) -> str:
    return build_field_edits_proposal([{"reference_id": reference_id, "field": field, "value": value}])


def build_field_edits_proposal(edits: list[dict]) -> str:
    if not isinstance(edits, list) or not (1 <= len(edits) <= 50):
        raise BridgeError("invalid-field-edits-list", max_field_changes=50)
    prop = ET.Element("proposal", operation="apply-batch")
    publishers = ET.Element("relations", operation=FIELD_LINKS["Publisher"])
    seen: set[tuple[str, str]] = set()
    for item in edits:
        if not isinstance(item, dict) or set(item.keys()) != {"reference_id", "field", "value"}:
            raise BridgeError("invalid-field-edits-list")
        rid = _require_uuid(item.get("reference_id"), "invalid-reference-id")
        field = item.get("field")
        if type(field) is not str or (field not in EDITABLE_FIELDS and field not in FIELD_LINKS):
            raise BridgeError("invalid-editable-field")
        value = item.get("value")
        if field == "ShortTitle" and isinstance(value, str):
            # Citavi uses .NET String.Length, including both units of each surrogate pair.
            try:
                units = len(value.encode("utf-16-le")) // 2
            except UnicodeEncodeError as exc:
                raise BridgeError("invalid-field-value") from exc
            if units > 100:
                raise BridgeError(
                    "short-title-too-long", max_length=100, actual_length=units,
                    detail="Citavi erlaubt hoechstens 100 UTF-16-Codeeinheiten im Feld ShortTitle.",
                )
        val = _require_safe_text(value, allow_empty=True, code="invalid-field-value")
        key = (rid, field)
        if key in seen:
            raise BridgeError("duplicate-field-edit")
        seen.add(key)
        if field == "Publisher":
            if val != val.strip() or len(val) > 512 or any(ord(c) < 32 for c in val):
                raise BridgeError("invalid-publisher-name")
            ET.SubElement(publishers, "item", id=rid, value=val)
            continue
        change = ET.SubElement(prop, "change", id=rid, field=field)
        ET.SubElement(change, "value").text = val
    if len(publishers):
        if not len(prop):
            prop.set("operation", "set-publishers")
            prop.append(publishers)
        else:
            combined = ET.Element("proposal", operation="composite-plan")
            prop.tag = "step"
            combined.append(prop)
            ET.SubElement(combined, "step", operation="set-publishers").append(publishers)
            prop = combined
    return _serialize_proposal(prop)


def build_create_knowledge_item_proposal(
    *,
    kind: str = "quotation",
    reference_id: str | None = None,
    core_statement: str = "",
    text: str = "",
    quotation_type: str = "IndirectQuotation",
    page_range: str = "",
    category_ids: list[str] | None = None,
    keyword_ids: list[str] | None = None,
    group_ids: list[str] | None = None,
    allow_duplicate: bool = False,
) -> str:
    if kind not in ("quotation", "thought"):
        raise BridgeError("invalid-knowledge-item-kind")
    if type(allow_duplicate) is not bool:
        raise BridgeError("invalid-boolean-flag")
    cs = _require_safe_text(core_statement, max_len=20_000, allow_empty=True, code="invalid-core-statement")
    body = _require_safe_text(text, max_len=200_000, allow_empty=True, code="invalid-knowledge-text")
    if not cs.strip() and not body.strip():
        raise BridgeError("empty-knowledge-item-content")
    pr = _require_safe_text(page_range, max_len=128, allow_empty=True, code="invalid-page-range")
    cids = _require_uuid_list(category_ids, code="invalid-category-ids")
    kids = _require_uuid_list(keyword_ids, code="invalid-keyword-ids")
    gids = _require_uuid_list(group_ids, code="invalid-group-ids")

    attrs: dict[str, str] = {"kind": kind}
    if kind == "quotation":
        attrs["referenceId"] = _require_uuid(reference_id, "invalid-reference-id")
        if type(quotation_type) is not str or quotation_type not in QUOTATION_TYPES:
            raise BridgeError("invalid-quotation-type")
        attrs["quotationType"] = quotation_type
    else:
        if reference_id is not None and reference_id != "":
            raise BridgeError("thought-cannot-have-reference-id")
        if pr.strip():
            raise BridgeError("thought-cannot-have-page-range")
    if pr.strip():
        attrs["pageRange"] = pr.strip()
    if cids:
        attrs["categoryIds"] = ",".join(cids)
    if kids:
        attrs["keywordIds"] = ",".join(kids)
    if gids:
        attrs["groupIds"] = ",".join(gids)
    if allow_duplicate:
        attrs["allowDuplicate"] = "true"

    prop = ET.Element("proposal", operation="create-knowledge-item")
    item = ET.SubElement(prop, "item", attrs)
    if cs:
        ET.SubElement(item, "coreStatement").text = cs
    if body:
        ET.SubElement(item, "text").text = body
    return _serialize_proposal(prop)


def build_update_knowledge_item_proposal(
    knowledge_item_id: str,
    *,
    expected_text: str | None = None,
    text: str | None = None,
    expected_core_statement: str | None = None,
    core_statement: str | None = None,
    expected_page_range: str | None = None,
    page_range: str | None = None,
) -> str:
    kid = _require_uuid(knowledge_item_id, "invalid-knowledge-item-id")
    prop = ET.Element("proposal", operation="update-knowledge-item")
    upd = ET.SubElement(prop, "update", id=kid)

    changed = False
    pairs = (
        ("expectedText", expected_text, "text", text),
        ("expectedCoreStatement", expected_core_statement, "coreStatement", core_statement),
        ("expectedPageRange", expected_page_range, "pageRange", page_range),
    )
    for exp_tag, exp_val, new_tag, new_val in pairs:
        if (exp_val is None) != (new_val is None):
            raise BridgeError("expected-and-target-pair-required")
        if exp_val is not None and new_val is not None:
            ET.SubElement(upd, exp_tag).text = _require_safe_text(exp_val, allow_empty=True)
            ET.SubElement(upd, new_tag).text = _require_safe_text(new_val, allow_empty=True)
            changed = True
    if not changed:
        raise BridgeError("no-update-fields-specified")
    return _serialize_proposal(prop)


def build_add_pdf_highlight_proposal(
    knowledge_item_id: str,
    location_id: str,
    *,
    page: int = 0,
    color: str = "Yellow",
    quads: str = "",
    search_text: str = "",
    match_index: int | None = None,
    allow_multiple: bool = False,
    allow_linked: bool = False,
    expected_pdf_sha256: str = "",
) -> str:
    kid = _require_uuid(knowledge_item_id, "invalid-knowledge-item-id")
    lid = _require_uuid(location_id, "invalid-location-id")
    if type(page) is not int or page < 0 or page > 100000:
        raise BridgeError("invalid-page-number")
    if match_index is not None and (type(match_index) is not int or match_index < 0 or match_index > 1000):
        raise BridgeError("invalid-match-index")
    if type(color) is not str or (color not in HIGHLIGHT_COLORS and not _HEX_COLOR_RE.fullmatch(color)):
        raise BridgeError("invalid-highlight-color")
    if type(allow_multiple) is not bool or type(allow_linked) is not bool:
        raise BridgeError("invalid-boolean-flag")
    q_str = _require_safe_text(quads, max_len=32_000, allow_empty=True, code="invalid-quads")
    s_str = _require_safe_text(search_text, max_len=2_000, allow_empty=True, code="invalid-search-text")
    if not q_str.strip() and not s_str.strip():
        raise BridgeError("highlight-requires-quads-or-search-text")
    if match_index is not None and not s_str.strip():
        raise BridgeError("match-index-requires-search-text")
    if expected_pdf_sha256 and (type(expected_pdf_sha256) is not str or not _SHA256_RE.fullmatch(expected_pdf_sha256)):
        raise BridgeError("invalid-pdf-sha256")

    attrs: dict[str, str] = {
        "knowledgeItemId": kid,
        "locationId": lid,
        "color": color,
    }
    if page > 0:
        attrs["page"] = str(page)
    if q_str.strip():
        attrs["quads"] = q_str.strip()
    if s_str.strip():
        attrs["searchText"] = s_str.strip()
        if match_index is not None:
            attrs["matchIndex"] = str(match_index)
    if allow_multiple:
        attrs["allowMultiple"] = "true"
    if allow_linked:
        attrs["allowLinked"] = "true"
    if expected_pdf_sha256:
        attrs["expectedPdfSha256"] = expected_pdf_sha256.lower()

    prop = ET.Element("proposal", operation="add-pdf-highlight")
    ET.SubElement(prop, "highlight", attrs)
    return _serialize_proposal(prop)


def build_assign_tags_proposal(
    operation: str,
    reference_id: str,
    expected_ids: list[str],
    target_ids: list[str],
    *,
    allow_clear: bool = False,
) -> str:
    if operation not in ("assign-keywords", "assign-groups"):
        raise BridgeError("invalid-tag-operation")
    rid = _require_uuid(reference_id, "invalid-reference-id")
    exp = _require_uuid_list(expected_ids, code="invalid-expected-ids")
    tgt = _require_uuid_list(target_ids, code="invalid-target-ids")
    if type(allow_clear) is not bool:
        raise BridgeError("invalid-boolean-flag")
    if not tgt and not allow_clear:
        raise BridgeError("clearing-tags-requires-allow-clear")

    prop = ET.Element("proposal", operation=operation)
    ET.SubElement(
        prop,
        "assignment",
        referenceId=rid,
        expectedIds=",".join(exp),
        targetIds=",".join(tgt),
        allowClear="true" if allow_clear else "false",
    )
    return _serialize_proposal(prop)


def build_add_task_proposal(
    name: str,
    *,
    reference_id: str | None = None,
    notes: str = "",
    due_date: str = "",
    importance: str = "Middle",
    state: str = "NotStarted",
    assigned_to: str = "",
) -> str:
    task_name = _require_safe_text(name, max_len=500, allow_empty=False, code="invalid-task-name").strip()
    if type(importance) is not str or importance not in TASK_IMPORTANCES:
        raise BridgeError("invalid-task-importance")
    if type(state) is not str or state not in TASK_STATES:
        raise BridgeError("invalid-task-state")
    notes_txt = _require_safe_text(notes, max_len=20_000, allow_empty=True, code="invalid-task-notes")
    due_txt = _require_safe_text(due_date, max_len=64, allow_empty=True, code="invalid-due-date").strip()
    if due_txt:
        # Other notations are ambiguous: 03.04.2026 would become the 4th of March.
        try:
            valid = date.fromisoformat(due_txt).isoformat() == due_txt
        except ValueError:
            valid = False
        if not valid:
            raise BridgeError("invalid-due-date")
    assigned_txt = _require_safe_text(assigned_to, max_len=200, allow_empty=True, code="invalid-assigned-to").strip()

    attrs: dict[str, str] = {"name": task_name, "importance": importance, "state": state}
    if reference_id is not None and reference_id != "":
        attrs["referenceId"] = _require_uuid(reference_id, "invalid-reference-id")
    if due_txt:
        attrs["dueDate"] = due_txt
    if assigned_txt:
        attrs["assignedTo"] = assigned_txt

    prop = ET.Element("proposal", operation="add-task")
    task_el = ET.SubElement(prop, "task", attrs)
    if notes_txt:
        ET.SubElement(task_el, "notes").text = notes_txt
    return _serialize_proposal(prop)


def build_update_task_proposal(
    task_id: str,
    *,
    expected_name: str | None = None,
    name: str | None = None,
    expected_state: str | None = None,
    state: str | None = None,
    expected_importance: str | None = None,
    importance: str | None = None,
    expected_notes: str | None = None,
    notes: str | None = None,
) -> str:
    tid = _require_uuid(task_id, "invalid-task-id")
    attrs: dict[str, str] = {"id": tid}
    changed = False

    if (expected_name is None) != (name is None):
        raise BridgeError("expected-and-target-pair-required")
    if expected_name is not None and name is not None:
        attrs["expectedName"] = _require_safe_text(expected_name, max_len=500, allow_empty=True, code="invalid-task-name")
        attrs["name"] = _require_safe_text(name, max_len=500, allow_empty=False, code="invalid-task-name").strip()
        changed = True

    if (expected_state is None) != (state is None):
        raise BridgeError("expected-and-target-pair-required")
    if expected_state is not None and state is not None:
        if expected_state not in TASK_STATES or state not in TASK_STATES:
            raise BridgeError("invalid-task-state")
        attrs["expectedState"] = expected_state
        attrs["state"] = state
        changed = True

    if (expected_importance is None) != (importance is None):
        raise BridgeError("expected-and-target-pair-required")
    if expected_importance is not None and importance is not None:
        if expected_importance not in TASK_IMPORTANCES or importance not in TASK_IMPORTANCES:
            raise BridgeError("invalid-task-importance")
        attrs["expectedImportance"] = expected_importance
        attrs["importance"] = importance
        changed = True

    if (expected_notes is None) != (notes is None):
        raise BridgeError("expected-and-target-pair-required")

    prop = ET.Element("proposal", operation="update-task")
    task_el = ET.SubElement(prop, "task", attrs)
    if expected_notes is not None and notes is not None:
        ET.SubElement(task_el, "expectedNotes").text = _require_safe_text(expected_notes, max_len=20_000, allow_empty=True)
        ET.SubElement(task_el, "notes").text = _require_safe_text(notes, max_len=20_000, allow_empty=True)
        changed = True

    if not changed:
        raise BridgeError("no-update-fields-specified")
    return _serialize_proposal(prop)


def build_add_reference_link_proposal(
    source_reference_id: str,
    target_reference_id: str,
    *,
    notes: str = "",
    relation_type: str = "",
    allow_duplicate: bool = False,
) -> str:
    src = _require_uuid(source_reference_id, "invalid-reference-id")
    tgt = _require_uuid(target_reference_id, "invalid-reference-id")
    if src == tgt:
        raise BridgeError("self-reference-link-not-allowed")
    if type(allow_duplicate) is not bool:
        raise BridgeError("invalid-boolean-flag")
    notes_txt = _require_safe_text(notes, max_len=20_000, allow_empty=True, code="invalid-link-notes")
    rel_txt = _require_safe_text(relation_type, max_len=128, allow_empty=True, code="invalid-relation-type").strip()

    attrs: dict[str, str] = {"sourceReferenceId": src, "targetReferenceId": tgt}
    if rel_txt:
        attrs["relationType"] = rel_txt
    if allow_duplicate:
        attrs["allowDuplicate"] = "true"

    prop = ET.Element("proposal", operation="add-reference-link")
    link_el = ET.SubElement(prop, "link", attrs)
    if notes_txt:
        ET.SubElement(link_el, "notes").text = notes_txt
    return _serialize_proposal(prop)


def build_set_citation_style_proposal(expected_style_id: str, target_style_id: str) -> str:
    tgt = _require_uuid(target_style_id, "invalid-style-id")
    exp = ""
    if expected_style_id:
        exp = _require_uuid(expected_style_id, "invalid-style-id")
    prop = ET.Element("proposal", operation="set-citation-style")
    ET.SubElement(prop, "citationStyle", expectedStyleId=exp, targetStyleId=tgt)
    return _serialize_proposal(prop)


PERIODICAL_FIELDS = {
    "name": "Name", "standard_abbreviation": "StandardAbbreviation",
    "user_abbreviation_1": "UserAbbreviation1", "user_abbreviation_2": "UserAbbreviation2",
    "issn": "Issn", "eissn": "Eissn", "pagination": "Pagination",
}
PAGINATIONS = ("Unknown", "InFascicles", "Annually")
SEX_VALUES = ("Unknown", "Female", "Male", "Neutral")
CATALOGUE_SCHEMAS = {
    "edit-periodicals": {"items": "1..25",
                         "required": ["periodical_id", "expected_name"], "changes": list(PERIODICAL_FIELDS),
                         "pagination": PAGINATIONS, "clear": "Leerer String, ausser name. Annually bedeutet jahrgangsweise."},
    "create-periodical": {"required": ["name"],
                          "optional": list(PERIODICAL_FIELDS)[1:], "pagination": PAGINATIONS,
                          "result": "created_periodical_id"},
    "set-person-sex": {"items": "1..25",
                       "required": ["person_id", "expected_name", "sex"], "sex": SEX_VALUES},
}


def build_catalogue_proposal(operation: str, items: list[dict], maximum_affected_references: int = 100) -> str:
    create = operation == "create-periodical"
    people = operation == "set-person-sex"
    if operation not in CATALOGUE_SCHEMAS or type(items) is not list or not 1 <= len(items) <= (1 if create else 25):
        raise BridgeError("invalid-catalogue-items")
    if type(maximum_affected_references) is not int or not 1 <= maximum_affected_references <= 100:
        raise BridgeError("invalid-max-affected-references")
    root = ET.Element("proposal", operation=operation)
    spec = ET.SubElement(root, "relations", operation=operation, maximumAffectedReferences=str(maximum_affected_references))
    key = "person_id" if people else "periodical_id"
    mapping = {"sex": "Sex"} if people else PERIODICAL_FIELDS
    valid = set(mapping) | (set() if create else {key, "expected_name"})
    seen = set()
    for index, row in enumerate(items):
        if (type(row) is not dict or row.keys() - valid or not row.keys() & mapping.keys()
                or (create and "name" not in row)):
            raise BridgeError("invalid-catalogue-item", failed_index=index, allowed_keys=sorted(valid))
        fields = {}
        if not create:
            identifier = _require_uuid(row.get(key))
            if identifier in seen:
                raise BridgeError("duplicate-catalogue-id", failed_index=index)
            seen.add(identifier)
            fields.update(id=identifier, expectedName=_require_safe_text(
                row.get("expected_name"), max_len=1000, allow_empty=False, code="invalid-expected-name"))
        for param, xml_key in mapping.items():
            if param in row:
                value = _require_safe_text(row[param], max_len=512, allow_empty=param != "name", code="invalid-catalogue-value")
                if param == "pagination" and value not in PAGINATIONS + ("",):
                    raise BridgeError("invalid-pagination", allowed=PAGINATIONS)
                if param == "sex" and value not in SEX_VALUES:
                    raise BridgeError("invalid-sex", allowed=SEX_VALUES)
                fields[xml_key] = value
        ET.SubElement(spec, "item", fields)
    return _serialize_proposal(root)


def build_relation_proposal(operation: str, first: str, second: str, maximum: int) -> str:
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise BridgeError("invalid-max-affected-references")
    if operation == "set-parent-reference":
        keys = ("referenceId", "parentReferenceId")
    elif operation == "merge-periodicals":
        keys = ("sourceId", "targetId")
    else:
        raise BridgeError("invalid-relation-operation")
    a = _require_uuid(first)
    b = _require_uuid(second)
    if a == b:
        raise BridgeError("identical-relation-ids")
    root = ET.Element("proposal", operation=operation)
    ET.SubElement(root, "relations", operation=operation, maximumAffectedReferences=str(maximum),
                  **{keys[0]: a, keys[1]: b})
    return _serialize_proposal(root)


def build_set_reference_series_proposal(
    reference_id: str,
    *,
    series_title_id: str | None = None,
    series_title_name: str | None = None,
) -> str:
    rid = _require_uuid(reference_id, "invalid-reference-id")
    has_id = series_title_id is not None
    has_name = series_title_name is not None
    if has_id == has_name:
        raise BridgeError("series-id-or-name-required")
    attrs: dict[str, str] = {"operation": "set-reference-series", "referenceId": rid}
    if has_id:
        if type(series_title_id) is not str:
            raise BridgeError("invalid-series-title-id")
        if series_title_id == "":
            attrs["seriesTitleId"] = ""
        else:
            attrs["seriesTitleId"] = _require_uuid(series_title_id, "invalid-series-title-id")
    else:
        name = _require_safe_text(series_title_name, max_len=500, allow_empty=False, code="invalid-series-title-name").strip()
        if not name:
            raise BridgeError("invalid-series-title-name")
        attrs["seriesTitleName"] = name
    prop = ET.Element("proposal", operation="set-reference-series")
    ET.SubElement(prop, "relations", attrs)
    return _serialize_proposal(prop)


REFERENCE_TYPE_PAIRS = {
    "Book": ("Thesis", "LegalCommentary", "BookEdited", "Contribution"),
    "JournalArticle": ("NewspaperArticle", "UnpublishedWork"),
    "UnpublishedWork": ("ContributionInLegalCommentary", "JournalArticle"),
    "LegalCommentary": ("Book",),
    "Contribution": ("JournalArticle",),
    "BookEdited": ("ContributionInLegalCommentary",),
    "NewspaperArticle": ("InternetDocument",),
    "Unknown": ("InternetDocument",),
}

TYPE_CHANGE_SCHEMA = {
    "operation": "change-reference-type",
    "batch": {"operation": "change_reference_type_batch", "parameter": "items", "minItems": 1, "maxItems": 25},
    "allowed_pairs": REFERENCE_TYPE_PAIRS,
    "parameters": {
        "reference_id": "UUID des vorhandenen Titels",
        "expected_type": "Aktueller SDK-Dokumenttyp",
        "target_type": "Freigegebener Zieltyp",
        "parent_reference_id": "UUID, weglassen zum Beibehalten, leer zum Loesen",
        **{role: "Geordnete Personen-UUIDs, weglassen zum Beibehalten, [] zum Leeren"
           for role in ("authors", "editors", "collaborators")},
    },
    "example": {
        "reference_id": "11111111-1111-1111-1111-111111111111",
        "expected_type": "BookEdited", "target_type": "ContributionInLegalCommentary",
        "parent_reference_id": "22222222-2222-2222-2222-222222222222",
        "authors": ["33333333-3333-3333-3333-333333333333"], "editors": [],
    },
    "preview": "type_changes[].hidden_fields nennt belegte Felder ausserhalb der SDK-Kernfelder des Zieltyps.",
    "undo": "undo-relations oder undo-composite fuer den Gesamtplan",
}


def build_change_reference_type_proposal(items: list[dict]) -> str:
    if type(items) is not list or not 1 <= len(items) <= 25:
        raise BridgeError("invalid-type-change-count")
    root = ET.Element("proposal", operation="change-reference-type")
    spec = ET.SubElement(root, "relations", operation="change-reference-type")
    seen = set()
    for index, item in enumerate(items):
        if type(item) is not dict or item.keys() - TYPE_CHANGE_SCHEMA["parameters"].keys():
            raise BridgeError("invalid-type-change-item", failed_index=index)
        rid = _require_uuid(item.get("reference_id"), "invalid-reference-id")
        if rid in seen:
            raise BridgeError("duplicate-type-change-reference", failed_index=index)
        seen.add(rid)
        old, new = item.get("expected_type"), item.get("target_type")
        if type(old) is not str or type(new) is not str or new not in REFERENCE_TYPE_PAIRS.get(old, ()):
            raise BridgeError("reference-type-pair-not-allowed", message="Typpaar nicht freigegeben", failed_index=index)
        change = ET.SubElement(spec, "typeChange", referenceId=rid, expectedType=old, targetType=new)
        parent = item.get("parent_reference_id")
        if parent is not None:
            if parent != "":
                _require_uuid(parent, "invalid-parent-reference-id")
            change.set("parentReferenceId", parent)
        for role in ("authors", "editors", "collaborators"):
            values = item.get(role)
            if values is not None:
                ids = _require_uuid_list(values, max_items=100, code="invalid-person-id-list")
                if len(ids) != len(values):
                    raise BridgeError("duplicate-person-id", role=role, failed_index=index)
                change.set(role.capitalize(), ",".join(ids))
    return _serialize_proposal(root)


def build_set_reference_periodical_proposal(reference_id: str, periodical_id: str) -> str:
    rid = _require_uuid(reference_id, "invalid-reference-id")
    if type(periodical_id) is not str:
        raise BridgeError("invalid-periodical-id")
    pid = "" if periodical_id == "" else _require_uuid(periodical_id, "invalid-periodical-id")
    prop = ET.Element("proposal", operation="set-reference-periodical")
    ET.SubElement(prop, "relations", operation="set-reference-periodical", referenceId=rid, periodicalId=pid)
    return _serialize_proposal(prop)


def build_create_person_proposal(first_name: str = "", last_name: str = "", *,
                                 is_organization: bool = False, abbreviation: str = "") -> str:
    """Plan an unlinked person or an organization. The SDK assigns the ID during Apply."""
    if type(is_organization) is not bool or (is_organization and first_name != ""):
        raise BridgeError("invalid-organization")
    names = {"IsOrganization": "true", "FirstName": ""} if is_organization else {}
    if abbreviation != "":
        names["Abbreviation"] = _require_safe_text(abbreviation, max_len=300, allow_empty=False, code="invalid-person-name")
    for field, value in (("FirstName", first_name), ("LastName", last_name)):
        if field == "FirstName" and is_organization:
            continue
        value = _require_safe_text(value, max_len=300, allow_empty=False, code="invalid-person-name")
        if not value.strip() or value != value.strip():
            raise BridgeError("invalid-person-name")
        names[field] = value
    prop = ET.Element("proposal", operation="create-person")
    ET.SubElement(prop, "people", operation="create-person", **names)
    return _serialize_proposal(prop)


def build_rename_person_proposal(
    person_id: str,
    first_name: str | None = None,
    last_name: str | None = None,
    *,
    sex: str | None = None,
    middle_name: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    abbreviation: str | None = None,
    is_organization: bool | None = None,
    maximum_affected_references: int = 20,
) -> str:
    pid = _require_uuid(person_id, "invalid-person-id")
    omit_name = first_name is None and last_name is None
    if sex is not None and (sex not in SEX_VALUES or is_organization is not None):
        raise BridgeError("invalid-sex", allowed=SEX_VALUES)
    if omit_name and sex is None:
        raise BridgeError("invalid-person-name")
    if not omit_name:
        fn = _require_safe_text(first_name, max_len=300, allow_empty=True, code="invalid-person-name")
        ln = _require_safe_text(last_name, max_len=300, allow_empty=False, code="invalid-person-name")
    if type(maximum_affected_references) is not int or not (1 <= maximum_affected_references <= 100):
        raise BridgeError("invalid-max-affected-references")
    attrs: dict[str, str] = {
        "operation": "rename-person",
        "personId": pid,
        **({} if omit_name else {"FirstName": fn, "LastName": ln}),
        **({"Sex": sex} if sex is not None else {}),
        "maximumAffectedReferences": str(maximum_affected_references),
    }
    for param_val, xml_attr, max_l, err_c in (
        (middle_name, "MiddleName", 300, "invalid-person-name"),
        (prefix, "Prefix", 300, "invalid-person-name"),
        (suffix, "Suffix", 300, "invalid-person-name"),
        (abbreviation, "Abbreviation", 128, "invalid-person-abbreviation"),
    ):
        if param_val is not None:
            attrs[xml_attr] = _require_safe_text(param_val, max_len=max_l, allow_empty=True, code=err_c)
    if is_organization is not None:
        if type(is_organization) is not bool:
            raise BridgeError("invalid-boolean-flag")
        if is_organization and fn.strip():
            raise BridgeError("organization-cannot-have-first-name")
        if not is_organization and not fn.strip():
            raise BridgeError("person-requires-first-name")
        attrs["IsOrganization"] = "true" if is_organization else "false"
    prop = ET.Element("proposal", operation="rename-person")
    ET.SubElement(prop, "people", attrs)
    return _serialize_proposal(prop)


def build_merge_persons_proposal(
    source_person_id: str,
    target_person_id: str,
    *,
    maximum_affected_references: int = 20,
    delete_empty_source: bool = False,
) -> str:
    src = _require_uuid(source_person_id, "invalid-person-id")
    tgt = _require_uuid(target_person_id, "invalid-person-id")
    if src == tgt:
        raise BridgeError("same-person-merge-not-allowed")
    if type(maximum_affected_references) is not int or not (1 <= maximum_affected_references <= 100):
        raise BridgeError("invalid-max-affected-references")
    if type(delete_empty_source) is not bool:
        raise BridgeError("invalid-boolean-flag")
    prop = ET.Element("proposal", operation="merge-persons")
    attrs = {
        "operation": "merge-persons",
        "sourceId": src,
        "targetId": tgt,
        "maximumAffectedReferences": str(maximum_affected_references),
    }
    if delete_empty_source:
        attrs["deleteEmptySource"] = "true"
    ET.SubElement(prop, "people", attrs)
    return _serialize_proposal(prop)


def build_replace_reference_persons_proposal(
    reference_id: str,
    role: str,
    person_ids: list[str],
    *,
    maximum_affected_references: int = 20,
) -> str:
    rid = _require_uuid(reference_id, "invalid-reference-id")
    if type(role) is not str or role not in ("Authors", "Editors", "Collaborators"):
        raise BridgeError("invalid-person-role")
    if not isinstance(person_ids, list) or len(person_ids) > 50:
        raise BridgeError("invalid-person-list")
    if type(maximum_affected_references) is not int or not (1 <= maximum_affected_references <= 100):
        raise BridgeError("invalid-max-affected-references")
    seen: set[str] = set()
    clean_ids: list[str] = []
    for pid in person_ids:
        uid = _require_uuid(pid, "invalid-person-id")
        if uid in seen:
            raise BridgeError("duplicate-person-id")
        seen.add(uid)
        clean_ids.append(uid)
    prop = ET.Element("proposal", operation="replace-reference-persons")
    people = ET.SubElement(
        prop,
        "people",
        operation="replace-reference-persons",
        referenceId=rid,
        role=role,
        maximumAffectedReferences=str(maximum_affected_references),
    )
    for uid in clean_ids:
        ET.SubElement(people, "person", id=uid)
    return _serialize_proposal(prop)


IMPORT_REFERENCE_TYPES = frozenset({
    "Thesis", "NewspaperArticle",
    "Book",
    "BookEdited",
    "LegalCommentary",
    "Contribution",
    "ContributionInLegalCommentary",
    "JournalArticle",
    "UnpublishedWork",
    "InternetDocument",
})

# Extra types are permitted only when attaching to an existing, type-matched reference.
ATTACHMENT_ONLY_TYPES = frozenset({
    "ArchiveMaterial", "AudioBook", "AudioOrVideoDocument", "Broadcast", "CollectedWorks",
    "ComputerProgram", "ConferenceProceedings", "CourtDecision", "File", "InterviewMaterial",
    "Lecture", "Manuscript", "Map", "Movie", "MusicAlbum", "MusicTrack", "NewsAgencyReport",
    "Patent", "PersonalCommunication", "PressRelease", "RadioPlay",
    "SpecialIssue", "Standard", "StatuteOrRegulation", "Unknown",
})

IMPORT_RECORD_FIELDS = frozenset({
    "Title", "Subtitle", "TitleSupplement", "Year", "Date", "Edition", "PageRange", "PageCount",
    "PlaceOfPublication", "Isbn", "Doi", "Volume", "Number", "Notes",
    "OnlineAddress", "AccessDate", "Date2", "LanguageCode",
})


def build_remove_attachment_proposal(
    reference_id: str,
    location_id: str,
    expected_uri: str,
    *,
    expected_sha256: str | None = None,
    confirm_delete: bool = False,
) -> str:
    if confirm_delete is not True:
        raise BridgeError("delete-confirmation-required")
    rid = _require_uuid(reference_id, "invalid-reference-id")
    lid = _require_uuid(location_id, "invalid-location-id")
    uri = _require_safe_text(expected_uri, max_len=512, allow_empty=False, code="invalid-expected-uri")
    attrs: dict[str, str] = {
        "referenceId": rid,
        "locationId": lid,
        "expectedUri": uri,
        "confirmDelete": "true",
    }
    if expected_sha256 is not None:
        if type(expected_sha256) is not str or not _SHA256_RE.fullmatch(expected_sha256):
            raise BridgeError("invalid-expected-sha256")
        attrs["expectedSha256"] = expected_sha256.lower()
    prop = ET.Element("proposal", operation="remove-attachment")
    ET.SubElement(prop, "attachment", attrs)
    return _serialize_proposal(prop)


def build_attach_epub_proposal(reference_type: str, existing_id: str, epub_path: str,
                               epub_sha256: str, notes: str = "") -> str:
    """Only the existing-title attachment path is permitted for EPUB."""
    _require_uuid(existing_id, "invalid-existing-id")
    if not isinstance(epub_path, str) or not epub_path.lower().endswith(".epub"):
        raise BridgeError("invalid-epub-path")
    if not isinstance(epub_sha256, str) or not _SHA256_RE.fullmatch(epub_sha256):
        raise BridgeError("invalid-epub-sha256")
    return build_import_record_proposal(reference_type, existing_id=existing_id, metadata_only=False,
                                        pdf_path=epub_path, pdf_sha256=epub_sha256, pdf_notes=notes)


def build_import_record_proposal(
    reference_type: str,
    fields: dict[str, str] | None = None,
    *,
    authors: list[dict[str, str]] | None = None,
    editors: list[dict[str, str]] | None = None,
    publisher: str | None = None,
    periodical: str | None = None,
    periodical_issn: str | None = None,
    series: str | None = None,
    parent_reference_id: str | None = None,
    parent_expected_title: str | None = None,
    parent_expected_isbn: str = "",
    pdf_path: str | None = None,
    pdf_sha256: str | None = None,
    pdf_notes: str = "",
    existing_id: str | None = None,
    metadata_only: bool = True,
    allow_new_despite: list[str] | None = None,
    allow_new_reason: str | None = None,
) -> str:
    if type(reference_type) is not str or (
        reference_type not in IMPORT_REFERENCE_TYPES
        and not (existing_id and reference_type in ATTACHMENT_ONLY_TYPES)
    ):
        raise BridgeError("invalid-reference-type")
    if type(metadata_only) is not bool:
        raise BridgeError("invalid-boolean-flag")
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        raise BridgeError("invalid-import-fields", detail="fields muss ein Dict[str, str] sein.")
    if not existing_id:
        if not fields:
            raise BridgeError("invalid-import-fields", missing_field="Title", detail="Fuer Neuanlagen ist fields mit nicht-leerem 'Title' erforderlich.")
        title_val = fields.get("Title")
        if type(title_val) is not str or not title_val.strip():
            raise BridgeError("import-missing-title", missing_field="Title", detail="Fuer Neuanlagen ist fields['Title'] erforderlich.")
    elif "Title" in fields:
        title_val = fields.get("Title")
        if type(title_val) is not str or not title_val.strip():
            raise BridgeError("import-missing-title", missing_field="Title", detail="Wenn fields['Title'] bei existing_id angegeben wird, darf es nicht leer sein.")
    if existing_id:
        if not pdf_path:
            raise BridgeError(
                "existing-id-requires-pdf",
                missing_field="pdf_path",
                detail="Bei existing_id (PDF an bestehenden Titel anhaengen) sind pdf_path und pdf_sha256 erforderlich.",
            )
        if not pdf_sha256 or type(pdf_sha256) is not str or not _SHA256_RE.fullmatch(pdf_sha256):
            raise BridgeError(
                "invalid-pdf-sha256",
                missing_field="pdf_sha256",
                detail="Fuer pdf_path ist ein gueltiger 64-stelliger Hex-SHA-256 (pdf_sha256) erforderlich.",
            )
    if not metadata_only and not pdf_path:
        raise BridgeError("pdf-required-when-not-metadata-only", missing_field="pdf_path")
    is_contrib = reference_type in ("Contribution", "ContributionInLegalCommentary")
    if is_contrib and not existing_id and not parent_reference_id:
        raise BridgeError("contribution-requires-parent", missing_field="parent_reference_id")
    if parent_reference_id and not is_contrib:
        raise BridgeError("parent-only-for-contribution")
    if existing_id and (allow_new_despite or allow_new_reason):
        raise BridgeError("duplicate-override-only-for-new-import")
    if allow_new_reason and not allow_new_despite:
        raise BridgeError("invalid-duplicate-ids")

    rec_attrs: dict[str, str] = {"type": reference_type}
    if existing_id:
        rec_attrs["existingId"] = _require_uuid(existing_id, "invalid-reference-id")
    if metadata_only and not pdf_path:
        rec_attrs["metadataOnly"] = "true"
    if allow_new_despite:
        uids = _require_uuid_list(allow_new_despite, code="invalid-duplicate-ids")
        rec_attrs["allowNewDespite"] = ",".join(uids)
        rec_attrs["allowNewReason"] = _require_safe_text(allow_new_reason, max_len=500, allow_empty=False, code="invalid-duplicate-reason")

    prop = ET.Element("proposal", operation="import-record")
    rec = ET.SubElement(prop, "record", rec_attrs)

    for k, v in fields.items():
        if type(k) is not str or k not in IMPORT_RECORD_FIELDS:
            raise BridgeError("invalid-import-field")
        f_el = ET.SubElement(rec, "field", name=k)
        f_el.text = _require_safe_text(v, allow_empty=True, code="invalid-field-value")

    for role_tag, people_list in (("author", authors), ("editor", editors)):
        if people_list is None:
            continue
        if not isinstance(people_list, list) or len(people_list) > 50:
            raise BridgeError("invalid-person-list")
        for person in people_list:
            if not isinstance(person, dict) or not (set(person.keys()) <= {"first", "last"}) or "last" not in person:
                raise BridgeError("invalid-person-list")
            ln = _require_safe_text(person.get("last"), max_len=300, allow_empty=False, code="invalid-person-name")
            fn = _require_safe_text(person.get("first", ""), max_len=300, allow_empty=True, code="invalid-person-name")
            ET.SubElement(rec, role_tag, last=ln, first=fn)

    if publisher is not None and publisher != "":
        ET.SubElement(rec, "publisher").text = _require_safe_text(publisher, max_len=500, allow_empty=False)
    if periodical is not None and periodical != "":
        p_attrs: dict[str, str] = {}
        if periodical_issn:
            p_attrs["issn"] = _require_safe_text(periodical_issn, max_len=64, allow_empty=False)
        ET.SubElement(rec, "periodical", p_attrs).text = _require_safe_text(periodical, max_len=500, allow_empty=False)
    if series is not None and series != "":
        ET.SubElement(rec, "series").text = _require_safe_text(series, max_len=500, allow_empty=False)
    if parent_reference_id:
        ET.SubElement(
            rec,
            "parent",
            id=_require_uuid(parent_reference_id, "invalid-reference-id"),
            expectedTitle=_require_safe_text(parent_expected_title, max_len=2000, allow_empty=False),
            expectedIsbn=_require_safe_text(parent_expected_isbn, max_len=128, allow_empty=True),
        )
    if not pdf_path and (pdf_sha256 or pdf_notes):
        raise BridgeError("pdf-metadata-requires-pdf-path")
    if pdf_path:
        if not pdf_sha256 or type(pdf_sha256) is not str or not _SHA256_RE.fullmatch(pdf_sha256):
            raise BridgeError(
                "invalid-pdf-sha256",
                missing_field="pdf_sha256",
                detail="Fuer pdf_path ist ein gueltiger 64-stelliger Hex-SHA-256 (pdf_sha256) erforderlich.",
            )
        ET.SubElement(
            rec,
            "file",
            source=_require_safe_text(pdf_path, max_len=1000, allow_empty=False),
            sha256=pdf_sha256.lower(),
            notes=_require_safe_text(pdf_notes, max_len=5000, allow_empty=True),
        )
    return _serialize_proposal(prop)


CATEGORY_PATHS_PER_PLAN = 500

WRITE_PROPOSAL_SCHEMAS: dict = {
    "editable_fields": sorted(EDITABLE_FIELDS.union(FIELD_LINKS)),
    "import_reference_types": sorted(IMPORT_REFERENCE_TYPES | ATTACHMENT_ONLY_TYPES),
    "new_reference_types": sorted(IMPORT_REFERENCE_TYPES),
    "attachment_only_reference_types": sorted(ATTACHMENT_ONLY_TYPES),
    "import_record_fields": sorted(IMPORT_RECORD_FIELDS),
    "typed_prepare_tools": [
        "prepare_attach_epub (EPUB mit SHA-256 und optionaler Notiz an einen vorhandenen Titel anhängen)",
        "prepare_edit_periodicals (1 bis 25 Zeitschriften)",
        "prepare_create_periodical (Anlage ohne Titel)",
        "prepare_set_person_sex (1 bis 25 Personen, erwarteter Name und Geschlecht)",
        "prepare_create_person (Person oder Körperschaft mit is_organization=true, last_name und optionaler abbreviation anlegen)",
        "prepare_change_reference_type / prepare_change_reference_type_batch (1-25 Titel, gleiche IDs)",
        "prepare_field_edit (1 Feld an 1 Titel)",
        "prepare_field_edits (Sammelplan: mehrere Felder an mehreren Titeln in 1 Plan + 1 Save + 1 Undo)",
        "prepare_import_record (Neuen Titel anlegen inkl. InternetDocument/Book/JournalArticle/SeriesTitle oder PDF an existing_id anhaengen)",
        "prepare_import_bibtex / prepare_import_csl_json (1-25 Titel aus BibTeX oder CSL-JSON mit Dubletten-Vorabpruefung als Sammelplan)",
        "prepare_set_reference_periodical (Zeitschrift an Titel setzen/entfernen)",
        "prepare_set_parent_reference (Beitrag mit einem Elternwerk verbinden)",
        "prepare_merge_periodicals (Zeitschriften zusammenfuehren, Titel-IDs beibehalten)",
        "prepare_set_reference_series (Schriftenreihe an Titel setzen/neu anlegen/entfernen)",
        "prepare_rename_person (FirstName/LastName/MiddleName/Prefix/Suffix/Abbreviation/IsOrganization einer Person oder Organisation aendern, mit Vorab-Eindeutigkeitspruefung)",
        "prepare_replace_reference_persons (Autoren/Herausgeber/Bearbeiter eines Titels gezielt ersetzen)",
        "prepare_merge_persons (Zwei Personen/Organisationen zusammenfuehren, optional mit delete_empty_source=true)",
        "prepare_remove_attachment (Einzelnen Anhang/Location gezielt entfernen mit expected_uri exakt wie uri oder original_name aus list_attachments, Gross-/Kleinschreibung beachten, optional expected_sha256 und confirm_delete=true)",
        "run_pdf_import_batch (1-10 import-record-Eintraege inkl. PDF-Uploads sequentiell als frische prepare->apply->save Durchlaeufe ausfuehren)",
        "prepare_create_categories (Kategorienbaum aus Gliederung bis Ebene 6 anlegen, wiederverwendet bestehende Kategorien)",
        "prepare_assign_categories_batch / prepare_assign_groups_batch / prepare_assign_keywords_batch (Sammelzuordnung vieler Titel in 1 Plan)",
        "prepare_composite_plan (Operationsuebergreifender Sammelplan: Felder + Zeitschrift + Personen + Importe + Kategorien in 1 Apply/Save/Undo)",
        "prepare_create_knowledge_item / prepare_update_knowledge_item / prepare_add_pdf_highlight",
        "prepare_assign_keywords / prepare_assign_groups / prepare_add_task / prepare_update_task / prepare_add_reference_link / prepare_set_citation_style",
        "prepare_undo (undo, undo-persons, undo-relations, undo-knowledge, undo-organize, undo-composite)",
    ],
    "xml_examples": {
        "set-publishers": build_apply_batch_proposal("11111111-1111-1111-1111-111111111111", "Publisher", "Beispielverlag"),
        "edit-periodicals": build_catalogue_proposal("edit-periodicals", [{"periodical_id": "11111111-1111-1111-1111-111111111111", "expected_name": "Review", "pagination": "Annually"}]),
        "create-periodical": build_catalogue_proposal("create-periodical", [{"name": "Example Review"}]),
        "set-person-sex": build_catalogue_proposal("set-person-sex", [{"person_id": "11111111-1111-1111-1111-111111111111", "expected_name": "Example, Ada", "sex": "Female"}]),
        "set-parent-reference": build_relation_proposal("set-parent-reference", "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", 3),
        "merge-periodicals": build_relation_proposal("merge-periodicals", "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", 20),
        "convert-commentary": (
            '<proposal operation="convert-commentary"><relations operation="convert-commentary" '
            'parentReferenceId="11111111-1111-1111-1111-111111111111" targetParentType="LegalCommentary" '
            'targetChildType="ContributionInLegalCommentary" maximumAffectedReferences="20"/></proposal>'
        ),
        "rename-categories": (
            '<proposal operation="rename-categories"><rename id="11111111-1111-1111-1111-111111111111" '
            'expectedName="Entwurf" newName="Grundlagen"/></proposal>'
        ),
        "apply-batch": (
            '<proposal operation="apply-batch">'
            '<change id="11111111-1111-1111-1111-111111111111" field="Title"><value>Neuer Titel</value></change>'
            '<change id="22222222-2222-2222-2222-222222222222" field="Date"><value>2026-12-09</value></change>'
            "</proposal>"
        ),
        "change-reference-type": build_change_reference_type_proposal([TYPE_CHANGE_SCHEMA["example"]]),
        "import-record": (
            '<proposal operation="import-record">'
            '<record type="InternetDocument" metadataOnly="true">'
            '<field name="Title">Beispielseite</field><field name="Year">2026</field>'
            '<field name="OnlineAddress">https://example.org</field><field name="AccessDate">2026-12-09</field>'
            '<author last="Muster" first="Max"/>'
            "</record></proposal>"
        ),
        "set-reference-periodical": (
            '<proposal operation="set-reference-periodical">'
            '<relations operation="set-reference-periodical" referenceId="11111111-1111-1111-1111-111111111111" periodicalId="22222222-2222-2222-2222-222222222222"/>'
            "</proposal>"
        ),
        "create-person": (
            '<proposal operation="create-person">'
            '<people operation="create-person" FirstName="Ada" LastName="Muster"/></proposal>'
        ),
        "rename-person": (
            '<proposal operation="rename-person">'
            '<people operation="rename-person" personId="11111111-1111-1111-1111-111111111111" FirstName="" LastName="Bundesgericht" MiddleName="" Prefix="" Suffix="" Abbreviation="BGer" IsOrganization="true" maximumAffectedReferences="20"/>'
            "</proposal>"
        ),
        "remove-attachment": (
            '<proposal operation="remove-attachment">'
            '<attachment referenceId="11111111-1111-1111-1111-111111111111" locationId="22222222-2222-2222-2222-222222222222" expectedUri="example.pdf" confirmDelete="true"/>'
            "</proposal>"
        ),
        "merge-persons": (
            '<proposal operation="merge-persons">'
            '<people operation="merge-persons" sourceId="11111111-1111-1111-1111-111111111111" targetId="22222222-2222-2222-2222-222222222222" maximumAffectedReferences="20"/>'
            "</proposal>"
        ),
    },
    "valid_operations": [
        "apply-batch",
        "change-reference-type",
        "composite-plan",
        "import-record",
        "merge-persons",
        "remove-attachment",
        "rename-person",
        "set-reference-periodical",
    ],
    "composite_plan_steps": {
        "apply-batch": {"operation": "apply-batch", "edits": [{"reference_id": "<uuid>", "field": "Title|ShortTitle|Year|Publisher|...", "value": "<str>"}]},
        "create-periodical": {"operation": "create-periodical", "name": "Review", "pagination": "Annually"},
        "edit-periodicals": {"operation": "edit-periodicals", "items": [{"periodical_id": "<uuid>", "expected_name": "Review", "name": "Forum"}]},
        "set-person-sex": {"operation": "set-person-sex", "items": [{"person_id": "<uuid>", "expected_name": "Muster, A", "sex": "Unknown"}]},
        "set-reference-periodical": {"operation": "set-reference-periodical", "reference_id": "<uuid>", "periodical_id": "<uuid or '' or replace this key with periodical_from_step, integer from 1 for an earlier create-periodical>"},

        "change-reference-type": {"operation": "change-reference-type", **TYPE_CHANGE_SCHEMA["example"]},
        "set-reference-series": {"operation": "set-reference-series", "reference_id": "<uuid>", "series_title_id": "<uuid or ''>"},
        "rename-person": {"operation": "rename-person", "person_id": "<uuid>", "first_name": "<str>", "last_name": "<str>", "middle_name": "<optional str>", "prefix": "<optional str>", "suffix": "<optional str>", "abbreviation": "<optional str>", "is_organization": "<optional bool>", "maximum_affected_references": 20},
        "replace-reference-persons": {"operation": "replace-reference-persons", "reference_id": "<uuid>", "role": "Authors|Editors|Collaborators", "person_ids": ["<uuid>"], "maximum_affected_references": 20},
        "merge-persons": {"operation": "merge-persons", "source_person_id": "<uuid>", "target_person_id": "<uuid>", "delete_empty_source": False, "maximum_affected_references": 20},
        "import-record": {"operation": "import-record", "reference_type": "Book|JournalArticle|InternetDocument|Contribution|...", "fields": {"Title": "<str>", "Year": "<optional>"}, "authors": [{"last": "<str>", "first": "<str>"}], "metadata_only": True},
        "create-categories": {"operation": "create-categories", "paths": [["Ebene 1", "Ebene 2"]]},
        "assign-categories-batch": {"operation": "assign-categories-batch", "assignments": [{"reference_id": "<uuid>", "expected_ids": ["<uuid>"], "target_ids": ["<uuid>"]}]},
        "assign-groups": {"operation": "assign-groups", "assignments": [{"reference_id": "<uuid>", "expected_ids": ["<uuid>"], "target_ids": ["<uuid>"]}]},
        "assign-keywords": {"operation": "assign-keywords", "assignments": [{"reference_id": "<uuid>", "expected_ids": ["<uuid>"], "target_ids": ["<uuid>"]}]},
    },
    "max_field_changes": 50,
    "limits": {
        "create-categories": {"new_categories_per_plan": 100, "paths_per_plan": CATEGORY_PATHS_PER_PLAN, "levels_per_path": 6},
        **{operation: {"references_per_plan": 100, "categories_per_reference" if "categories" in operation
                       else "ids_per_reference": 50}
           for operation in ("assign-categories-batch", "assign-groups", "assign-keywords")},
        "composite-plan": {"steps": 15, "field_values": 50, "new_categories_per_plan": 100},
    },
    "citation_key": "Eigener Feldplan nur bei aktiviertem CitationKey in Citavi. Die Bruecke aendert keine Einstellungen.",
    "workflow_notes": (
        "1) rebaseline_write_state ohne archive_evidence_path erstellt die .ctv6archive-Sicherung automatisch ueber Citavi, prueft sie und meldet job_id und running. Abschluss über bridge_status unter data.rebaseline_job prüfen. "
        "2) Nach erfolgreichem Neuabgleich gilt der 24h-Archiv-Anker fuer verkettete Plaene und Saves (auch ueber Makro-Neustarts hinweg nach exaktem compare_write_state); Ausnahme: remove-attachment erfordert stets einen frischen, exakten archive_evidence_path. "
        "3) plan_sha256 ist der SHA-256 des kanonischen <writePlan>-XML-Elements (ohne UTF-8-BOM/XML-Deklaration), NICHT der rohe Datei-SHA-256 auf Disk; immer exakt data.plan_sha256 des Plans uebergeben. "
        "4) Bei import_record mit existing_id (nur PDF anhaengen) ist fields optional ({} oder weglassen); uebergebene Felder dienen ausschliesslich als lesende Identitaetspruefung (Assertion) und ueberschreiben den Bestand NICHT. "
        "5) ShortTitle erlaubt maximal 100 UTF-16-Codeeinheiten. Automatischen ShortTitle nach einer Personen- oder Titelaenderung am selben Titel in einem separaten Plan bearbeiten. "
        "Bei automatischem ShortTitle nach Title und rename-person die Personenverknuepfungen am selben Titel separat aendern. "
        "Insgesamt hoechstens 50 Feldwerte auch ueber alle Schritte. CitationKey setzt Aktivierung in Citavi und einen eigenen Plan voraus. "
        "6) Nach clean-rollback-preserved-baseline ist der Plan zurueckgenommen. Nach Fehlerbehebung einen neuen Plan vorbereiten."
    ),
}


def build_create_categories_proposal(paths: list[list[str]]) -> str:
    if not isinstance(paths, list) or not (1 <= len(paths) <= CATEGORY_PATHS_PER_PLAN):
        raise BridgeError("invalid-category-paths", paths_per_plan=CATEGORY_PATHS_PER_PLAN)
    prop = ET.Element("proposal", operation="create-categories")
    for path in paths:
        if not isinstance(path, list) or not (1 <= len(path) <= 6):
            raise BridgeError("invalid-category-paths")
        p_el = ET.SubElement(prop, "path")
        for seg in path:
            txt = _require_safe_text(seg, max_len=250, allow_empty=False, code="invalid-category-name").strip()
            if not txt:
                raise BridgeError("invalid-category-name")
            ET.SubElement(p_el, "segment").text = txt
    # The limit on new categories needs the project tree, so the bridge checks it.
    return _serialize_proposal(prop)


def _build_tag_batch_proposal(operation: str, assignments: list[dict]) -> str:
    if not isinstance(assignments, list) or not (1 <= len(assignments) <= 100):
        raise BridgeError("invalid-assignments-batch")
    prop = ET.Element("proposal", operation=operation)
    seen_refs: set[str] = set()
    for item in assignments:
        if not isinstance(item, dict):
            raise BridgeError("invalid-assignments-batch")
        rid = _require_uuid(item.get("reference_id"), "invalid-reference-id")
        if rid in seen_refs:
            raise BridgeError("duplicate-reference-id")
        seen_refs.add(rid)
        exp_ids = _require_uuid_list(item.get("expected_ids", []), code="invalid-tag-ids")
        tgt_ids = _require_uuid_list(item.get("target_ids", []), code="invalid-tag-ids")
        ET.SubElement(
            prop,
            "assignment",
            referenceId=rid,
            expectedIds=",".join(exp_ids),
            targetIds=",".join(tgt_ids),
        )
    return _serialize_proposal(prop)


def build_assign_categories_batch_proposal(assignments: list[dict]) -> str:
    return _build_tag_batch_proposal("assign-categories-batch", assignments)


def build_assign_groups_batch_proposal(assignments: list[dict]) -> str:
    return _build_tag_batch_proposal("assign-groups", assignments)


def build_assign_keywords_batch_proposal(assignments: list[dict]) -> str:
    return _build_tag_batch_proposal("assign-keywords", assignments)


_COMPOSITE_STEP_OPS = frozenset({
    "create-periodical", "edit-periodicals", "set-person-sex",
    "apply-batch",
    "set-reference-periodical",
    "set-reference-series",
    "change-reference-type",
    "rename-person",
    "replace-reference-persons",
    "merge-persons",
    "import-record",
    "create-categories",
    "assign-categories-batch",
    "assign-groups",
    "assign-keywords",
})


def build_composite_plan_proposal(steps: list[dict]) -> str:
    """Build a <proposal operation="composite-plan"> combining 1..15 typed steps."""
    if not isinstance(steps, list) or not (1 <= len(steps) <= 15):
        raise BridgeError("invalid-composite-steps")
    prop = ET.Element("proposal", operation="composite-plan")
    # Field steps containing both scalar and publisher changes expand internally.
    positions: dict[int, int] = {}
    for ordinal, step in enumerate(steps, 1):
        positions[ordinal] = len(prop) + 1
        if not isinstance(step, dict):
            raise BridgeError("invalid-composite-steps")
        op = step.get("operation")
        if type(op) is not str or op not in _COMPOSITE_STEP_OPS:
            raise BridgeError("operation-not-allowed-in-composite-plan")
        params = {k: v for k, v in step.items() if k != "operation"}
        if op == "apply-batch":
            sub_xml = build_field_edits_proposal(params.get("edits"))
        elif op == "create-periodical":
            sub_xml = build_catalogue_proposal(op, [params])
        elif op in ("edit-periodicals", "set-person-sex"):
            if set(params) - {"items", "maximum_affected_references"}:
                raise BridgeError("invalid-catalogue-step")
            sub_xml = build_catalogue_proposal(op, params.get("items"), params.get("maximum_affected_references", 100))
        elif op == "set-reference-periodical":
            if "periodical_from_step" in params:
                n = params["periodical_from_step"]
                if (set(params) != {"reference_id", "periodical_from_step"} or type(n) is not int
                        or not 1 <= n < ordinal or steps[n-1].get("operation") != "create-periodical"):
                    raise BridgeError("invalid-periodical-from-step")
                sub = ET.Element("proposal", operation=op)
                ET.SubElement(sub, "relations", operation=op, periodicalFromStep=str(positions[n]),
                              referenceId=_require_uuid(params["reference_id"], "invalid-reference-id"))
                sub_xml = _serialize_proposal(sub)
            else:
                sub_xml = build_set_reference_periodical_proposal(**params)
        elif op == "change-reference-type":
            sub_xml = build_change_reference_type_proposal(params["items"] if set(params) == {"items"} else [params])
        elif op == "set-reference-series":
            sub_xml = build_set_reference_series_proposal(**params)
        elif op == "rename-person":
            sub_xml = build_rename_person_proposal(**params)
        elif op == "replace-reference-persons":
            sub_xml = build_replace_reference_persons_proposal(**params)
        elif op == "merge-persons":
            sub_xml = build_merge_persons_proposal(**params)
        elif op == "import-record":
            if params.get("pdf_path") or params.get("existing_id"):
                raise BridgeError("composite-import-must-be-new-metadata-only")
            sub_xml = build_import_record_proposal(**params)
        elif op == "create-categories":
            sub_xml = build_create_categories_proposal(params.get("paths"))
        elif op == "assign-categories-batch":
            sub_xml = build_assign_categories_batch_proposal(params.get("assignments"))
        elif op == "assign-groups":
            sub_xml = build_assign_groups_batch_proposal(params.get("assignments"))
        elif op == "assign-keywords":
            sub_xml = build_assign_keywords_batch_proposal(params.get("assignments"))
        else:
            raise BridgeError("operation-not-allowed-in-composite-plan")
        sub_root = ET.fromstring(sub_xml)
        if sub_root.get("operation") == "composite-plan":
            prop.extend(sub_root)
            continue
        step_el = ET.SubElement(prop, "step", operation=sub_root.attrib["operation"])
        for child in list(sub_root):
            step_el.append(child)
    if len(prop) > 15:
        raise BridgeError("invalid-composite-steps", detail="Ein gemischter Verlagsschritt benötigt zwei der 15 Schritte.")
    if len(prop.findall("step/change")) + len(prop.findall("step[@operation='set-publishers']/relations/item")) > 50:
        raise BridgeError("too-many-field-changes", max_field_changes=50)
    return _serialize_proposal(prop)


_BIBTEX_TYPE_MAP = {
    "book": "Book",
    "article": "JournalArticle",
    "incollection": "Contribution",
    "inproceedings": "Contribution",
    "inbook": "Contribution",
    "misc": "InternetDocument",
    "online": "InternetDocument",
    "electronic": "InternetDocument",
    "phdthesis": "Thesis",
    "thesis": "Thesis",
    "mastersthesis": "Thesis",
    "unpublished": "UnpublishedWork",
    "techreport": "Book",
    "legislation": "Book",
}

_CSL_TYPE_MAP = {
    "book": "Book",
    "article-journal": "JournalArticle",
    "article": "JournalArticle",
    "article-newspaper": "JournalArticle",
    "chapter": "Contribution",
    "paper-conference": "Contribution",
    "webpage": "InternetDocument",
    "post-weblog": "InternetDocument",
    "thesis": "Thesis",
    "legislation": "Book",
    "legal_case": "Book",
    "entry-encyclopedia": "Contribution",
    "manuscript": "UnpublishedWork",
}


_LATEX_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
    "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328", "r": "\u030a", "d": "\u0323", "b": "\u0331",
}
_LATEX_SYMBOLS = {
    "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "aa": "å", "AA": "Å", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł",
    "dh": "ð", "DH": "Ð", "th": "þ", "TH": "Þ", "i": "ı", "j": "ȷ", "S": "§", "P": "¶", "ldots": "…", "dots": "…",
    "textbackslash": "\\", "textasciitilde": "~", "textasciicircum": "^", "textendash": "–", "textemdash": "—",
    "textquoteleft": "‘", "textquoteright": "’", "textquotedblleft": "“", "textquotedblright": "”",
    "guillemotleft": "«", "guillemotright": "»", "flqq": "«", "frqq": "»", "glqq": "„", "grqq": "“", "euro": "€",
    "textbraceleft": "{", "textbraceright": "}",
}
_LATEX_FORMATTING = frozenset({
    "emph", "textit", "textbf", "textsc", "textrm", "textsf", "texttt", "textsl", "textup", "textnormal", "mbox",
    "it", "bf", "em", "sc", "rm", "sf", "tt", "sl",
})
_LATEX_WORD_RE = re.compile(r"[A-Za-z]+")
_QUOTE_BEFORE_FIELD_RE = re.compile(r'"\s*,\s*[A-Za-z0-9_-]+\s*=')


def _brace_group_end(text: str, start: int) -> int:
    """Index after the group opening at start, or len(text) if it never closes."""
    depth = 0
    pos = start
    while pos < len(text):
        if text[pos] == "\\":
            pos += 1
        elif text[pos] == "{":
            depth += 1
        elif text[pos] == "}":
            depth -= 1
            if depth == 0:
                return pos + 1
        pos += 1
    return len(text)


def _closing(text: str, start: int, mark: str) -> int:
    """Index of the "}", ")" or quote that ends the value beginning at start, or len(text).

    A backslash protects the next character, unless the value then never ends (Windows path "C:\\dir\\").
    A protected quote right before the next field also ends the value, or that field would be swallowed.
    """
    opening, closing = ("(", ")") if mark == ")" else ("{", "}")
    for escapes in (True, False):
        depth, pos = 0, start
        while pos < len(text):
            char = text[pos]
            if escapes and char == "\\":
                pos += 1
                if mark == '"' and depth == 0 and _QUOTE_BEFORE_FIELD_RE.match(text, pos):
                    return pos
            elif depth == 0 and char == mark:
                return pos
            elif char == opening:
                depth += 1
            elif char == closing:
                depth = max(depth - 1, 0)
            pos += 1
    return len(text)


def _latex_text(source: str, unknown: set[str]) -> str:
    """Decode the LaTeX used in bibliographies. Unknown commands stay visible and are collected."""
    out: list[str] = []
    i, n = 0, len(source)
    while i < n:
        char = source[i]
        if char == "\\" and i + 1 < n:
            word = _LATEX_WORD_RE.match(source, i + 1)
            name = word.group() if word else source[i + 1]
            i = word.end() if word else i + 2
            if name in _LATEX_ACCENTS:
                while i < n and source[i].isspace():
                    i += 1
                start = i
                if i < n and source[i] == "{":
                    i = _brace_group_end(source, i)
                elif i < n and source[i] == "\\":
                    inner = _LATEX_WORD_RE.match(source, i + 1)
                    i = inner.end() if inner else min(i + 2, n)
                else:
                    i = min(i + 1, n)
                base = _latex_text(source[start:i], unknown)
                if base:
                    letter = {"ı": "i", "ȷ": "j"}.get(base[0], base[0])
                    out.append(unicodedata.normalize("NFC", letter + _LATEX_ACCENTS[name]) + base[1:])
                elif not word:
                    out.append(name)
            elif name in _LATEX_SYMBOLS:
                out.append(_LATEX_SYMBOLS[name])
                i = re.compile(r"\s*(?:\{\})?").match(source, i).end()
            elif name in _LATEX_FORMATTING:
                i = re.compile(r"\s*").match(source, i).end()
            elif word or name not in "&%$#_{}-/!,;: \\\r\n\t":
                unknown.add("\\" + name)
                out.append("\\" + name)
            elif name in "&%$#_{}":
                out.append(name)
            elif name not in "-/!":
                out.append(" ")
            continue
        if source.startswith("---", i):
            out.append("—")
            i += 3
            continue
        if source.startswith("--", i):
            out.append("–")
            i += 2
            continue
        if char not in "{}":
            out.append(" " if char == "~" else char)
        i += 1
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _top_level_matches(pattern: str, text: str) -> list[re.Match]:
    """Matches outside all braces. BibTeX splits names only there."""
    groups: list[tuple[int, int]] = []
    pos = 0
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
        elif text[pos] == "{":
            end = _brace_group_end(text, pos)
            groups.append((pos, end))
            pos = end
        else:
            pos += 1
    return [m for m in re.finditer(pattern, text, flags=re.IGNORECASE)
            if not any(start < m.start() < end for start, end in groups)]


def _parse_bibtex_persons(raw: str, unknown: set[str]) -> tuple[list[dict[str, str]], bool]:
    """Return the persons and whether the list ended with "and others"."""
    people: list[dict[str, str]] = []
    shortened = False
    text = raw.strip()
    starts = _top_level_matches(r"\s+and\s+", text)
    bounds = zip([0] + [m.end() for m in starts], [m.start() for m in starts] + [len(text)])
    for begin, end in bounds:
        part = text[begin:end].strip()
        if part.casefold() == "others":
            shortened = True
            continue
        commas, spaces = _top_level_matches(",", part), _top_level_matches(r"\s+", part)
        if part.startswith("{") and _brace_group_end(part, 0) == len(part):
            first, last = "", part  # a fully braced name is one corporate name
        elif commas:
            last, first = part[:commas[0].start()], part[commas[0].end():]
        elif spaces:
            first, last = part[:spaces[-1].start()], part[spaces[-1].end():]
        else:
            first, last = "", part
        last, first = _latex_text(last, unknown), _latex_text(first, unknown)
        if last:
            people.append({"last": last, "first": first})
    return people, shortened


def _parse_bibtex_fields(text: str, macros: dict[str, str], undefined: set[str]) -> tuple[dict[str, str], str]:
    """Read "name = value" pairs with @string macros and "#". Values stay raw; the unread rest is returned."""
    raw_fields: dict[str, str] = {}
    pos, end = 0, len(text)
    while pos < end:
        head = re.compile(r"\s*,?\s*([A-Za-z0-9_-]+)\s*=\s*").match(text, pos)
        if not head or head.end() >= end:
            break
        pos = head.end()
        pieces: list[str] = []
        while pos < end:
            if text[pos] in '{"':
                start = pos + 1
                pos = _closing(text, start, "}" if text[pos] == "{" else '"')
                pieces.append(text[start:pos])
                pos = min(pos + 1, end)
            else:
                start = pos
                while pos < end and text[pos] not in ",#\r\n":
                    pos += 1
                word = text[start:pos].strip()
                if word.casefold() not in macros and re.fullmatch(r"[A-Za-z][\w:.-]*", word):
                    undefined.add(word)
                pieces.append(macros.get(word.casefold(), word))
            joined = re.compile(r"\s*#\s*").match(text, pos)
            if not joined:
                break
            pos = joined.end()
        raw_fields[head.group(1).lower()] = "".join(pieces)
    return raw_fields, text[pos:].strip(" \t\r\n,")


_BIBTEX_FIELD_MAP = (
    ("title", "Title"),
    ("subtitle", "Subtitle"),
    ("titlesupplement", "TitleSupplement"),
    ("title_supplement", "TitleSupplement"),
    ("year", "Year"),
    ("date", "Date"),
    ("edition", "Edition"),
    ("pages", "PageRange"),
    ("address", "PlaceOfPublication"),
    ("location", "PlaceOfPublication"),
    ("isbn", "Isbn"),
    ("doi", "Doi"),
    ("volume", "Volume"),
    ("number", "Number"),
    ("issue", "Number"),
    ("note", "Notes"),
    ("url", "OnlineAddress"),
    ("urldate", "AccessDate"),
    ("language", "LanguageCode"),
)
_BIBTEX_VERBATIM = frozenset({"doi", "url", "urldate"})
_BIBTEX_MONTHS = frozenset({"jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"})


def _dropped_warning(label: str, dropped: dict[str, str], parent_field: str, reference_type: str) -> list[str]:
    """Name every source field that has no place in the plan. The parent title is quoted, because it is needed next."""
    if not dropped:
        return []
    text = f"{label}: nicht übernommen: {', '.join(sorted(dropped))}."
    if reference_type == "Contribution" and dropped.get(parent_field):
        text += (f" Das Elternwerk «{dropped[parent_field][:300]}» muss im Projekt bestehen und über"
                 " import_record mit parent_reference_id zugeordnet werden.")
    return [text]


def parse_bibtex_entries(bibtex_text: str) -> list[dict]:
    """Parse 1..25 BibTeX entries into normalized import-record dicts.

    An entry with losses carries "warnings". Callers remove that key before building the proposal.
    """
    if type(bibtex_text) is not str or not bibtex_text.strip():
        raise BridgeError("invalid-bibtex")
    entries: list[dict] = []
    macros: dict[str, str] = {}
    i = 0
    n = len(bibtex_text)
    while i < n:
        at = bibtex_text.find("@", i)
        if at < 0:
            break
        m = re.match(r"@([A-Za-z]+)\s*[\{\(]", bibtex_text[at:])
        if not m:
            i = at + 1
            continue
        etype = m.group(1).lower()
        start = at + m.end()
        pos = _closing(bibtex_text, start, "}" if bibtex_text[start - 1] == "{" else ")")
        body = bibtex_text[start:pos]
        i = pos + 1
        if etype == "string":
            macros.update((k.casefold(), v) for k, v in _parse_bibtex_fields(body, macros, set())[0].items())
            continue
        if etype in ("comment", "preamble"):
            continue
        comma = body.find(",")
        if comma < 0:
            continue
        label = f"Eintrag «{body[:comma].strip()[:80]}»"
        undefined: set[str] = set()
        unknown: set[str] = set()
        warnings: list[str] = []
        raw_fields, rest = _parse_bibtex_fields(body[comma + 1 :], macros, undefined)
        raw_fields = {k: v for k, v in raw_fields.items() if v.strip()}

        ref_type = _BIBTEX_TYPE_MAP.get(etype, "Book")
        if etype not in _BIBTEX_TYPE_MAP:
            warnings.append(f"{label}: Der Typ @{etype[:40]} ist nicht zugeordnet und wird als Buch übernommen.")
        fields: dict[str, str] = {}
        for bk, ck in _BIBTEX_FIELD_MAP:
            raw = raw_fields.get(bk, "")
            if bk in _BIBTEX_VERBATIM:
                val = re.sub(r"\\([%&#_$~{}])", r"\1", re.sub(r"(?<!\\)[{}]", "", raw)).strip()
            else:
                val = _latex_text(re.sub(r"-{2,}", "-", raw) if bk == "pages" else raw, unknown)
            if val and fields.setdefault(ck, val) == val:
                raw_fields.pop(bk)
        if not fields.get("Title"):
            raise BridgeError("bibtex-entry-missing-title")
        rec: dict = {"reference_type": ref_type, "fields": fields, "metadata_only": True}
        for role, target in (("author", "authors"), ("editor", "editors")):
            if role in raw_fields:
                rec[target], shortened = _parse_bibtex_persons(raw_fields.pop(role), unknown)
                if shortened:
                    warnings.append(f"{label}: Die Liste im Feld {role} ist mit «others» gekürzt. Weitere Personen fehlen.")
        for source, target in (("publisher", "publisher"), ("journal", "periodical"), ("journaltitle", "periodical"),
                               ("series", "series")):
            if source in raw_fields and target not in rec:
                rec[target] = _latex_text(raw_fields.pop(source), unknown)
        warnings += _dropped_warning(label, {k: _latex_text(v, set()) for k, v in raw_fields.items()}, "booktitle", ref_type)
        undefined -= _BIBTEX_MONTHS
        if undefined:
            warnings.append(f"{label}: nicht definierte Kürzel: {', '.join(sorted(undefined))[:300]}.")
        if unknown:
            warnings.append(f"{label}: unbekannte LaTeX-Befehle bleiben stehen: {', '.join(sorted(unknown))[:300]}.")
        if rest:
            warnings.append(f"{label}: Der Rest ab «{rest[:80]}» ist nicht lesbar.")
        if warnings:
            rec["warnings"] = warnings
        entries.append(rec)

    if not (1 <= len(entries) <= 25):
        raise BridgeError("invalid-bibtex-entry-count")
    return entries


def parse_csl_json_entries(csl_data: str | list[dict]) -> list[dict]:
    """Parse 1..25 CSL-JSON entries (JSON string or list of dicts) into normalized import-record dicts.

    An entry with losses carries "warnings". Callers remove that key before building the proposal.
    """
    import json as _json

    if isinstance(csl_data, str):
        try:
            parsed = _json.loads(csl_data)
        except Exception as exc:
            raise BridgeError("invalid-csl-json") from exc
    else:
        parsed = csl_data
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, list) or not (1 <= len(parsed) <= 25):
        raise BridgeError("invalid-csl-json")

    entries: list[dict] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise BridgeError("invalid-csl-json")
        csl_type = str(item.get("type") or "book").strip().lower()
        ref_type = _CSL_TYPE_MAP.get(csl_type, "Book")
        fields: dict[str, str] = {}
        title = str(item.get("title") or "").strip()
        if not title:
            raise BridgeError("csl-entry-missing-title")
        fields["Title"] = title
        for ck_src, ck_dst in (
            ("subtitle", "Subtitle"),
            ("edition", "Edition"),
            ("page", "PageRange"),
            ("publisher-place", "PlaceOfPublication"),
            ("ISBN", "Isbn"),
            ("DOI", "Doi"),
            ("volume", "Volume"),
            ("issue", "Number"),
            ("note", "Notes"),
            ("URL", "OnlineAddress"),
            ("language", "LanguageCode"),
        ):
            val = item.get(ck_src)
            if val is not None and str(val).strip():
                fields[ck_dst] = str(val).strip()
        issued = item.get("issued")
        if isinstance(issued, dict):
            dp = issued.get("date-parts")
            if isinstance(dp, list) and dp and isinstance(dp[0], list) and dp[0]:
                parts = [str(x) for x in dp[0] if x is not None]
                if parts:
                    fields["Year"] = parts[0]
                    if len(parts) >= 3:
                        fields["Date"] = f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
            elif issued.get("raw"):
                fields["Year"] = str(issued["raw"]).strip()
        accessed = item.get("accessed")
        if isinstance(accessed, dict):
            dp = accessed.get("date-parts")
            if isinstance(dp, list) and dp and isinstance(dp[0], list) and len(dp[0]) >= 3:
                fields["AccessDate"] = f"{dp[0][0]}-{int(dp[0][1]):02d}-{int(dp[0][2]):02d}"

        rec: dict = {"reference_type": ref_type, "fields": fields, "metadata_only": True}
        used = {"id", "type", "title", "subtitle", "edition", "page", "publisher-place", "ISBN", "DOI", "volume", "issue",
                "note", "URL", "language", "issued", "accessed", "author", "editor", "publisher", "collection-title",
                "citation-key"}
        dropped: dict[str, str] = {}
        for csl_role, dst_role in (("author", "authors"), ("editor", "editors")):
            plist = item.get(csl_role)
            if isinstance(plist, list) and plist:
                converted: list[dict[str, str]] = []
                for p in plist:
                    if not isinstance(p, dict):
                        dropped[csl_role + " (unlesbare Person)"] = ""
                        continue
                    dropped.update({f"{csl_role}.{k}": "" for k, v in p.items() if v and k not in ("family", "given", "literal")})
                    last = str(p.get("family") or p.get("literal") or "").strip()
                    first = str(p.get("given") or "").strip()
                    if last:
                        converted.append({"last": last, "first": first})
                    else:
                        dropped[csl_role + " (Person ohne Namen)"] = ""
                if converted:
                    rec[dst_role] = converted
        if item.get("publisher"):
            rec["publisher"] = str(item["publisher"]).strip()
        if item.get("container-title") and ref_type in ("JournalArticle", "NewspaperArticle"):
            rec["periodical"] = str(item["container-title"]).strip()
            used.add("container-title")
        if item.get("collection-title"):
            rec["series"] = str(item["collection-title"]).strip()
        dropped.update({str(k)[:80]: str(v) for k, v in item.items() if v not in (None, "", [], {}) and k not in used})
        label = f"Eintrag «{str(item.get('citation-key') or item.get('id') or title)[:80]}»"
        warnings = _dropped_warning(label, dropped, "container-title", ref_type)
        if csl_type not in _CSL_TYPE_MAP:
            warnings.append(f"{label}: Der Typ {csl_type[:40]} ist nicht zugeordnet und wird als Buch übernommen.")
        if warnings:
            rec["warnings"] = warnings
        entries.append(rec)
    return entries


def build_undo_proposal(
    undo_operation: str,
    undo_request_id: str,
    *,
    original_session_token: str = "",
) -> str:
    if type(undo_operation) is not str or undo_operation not in UNDO_OPERATIONS:
        raise BridgeError("invalid-undo-operation")
    if type(undo_request_id) is not str or not _HEX32_RE.fullmatch(undo_request_id):
        raise BridgeError("invalid-undo-request-id")
    attrs: dict[str, str] = {"operation": undo_operation, "undoRequestId": undo_request_id}
    if original_session_token:
        if type(original_session_token) is not str or not _HEX32_RE.fullmatch(original_session_token):
            raise BridgeError("invalid-session-token")
        attrs["originalSessionToken"] = original_session_token
    return _serialize_proposal(ET.Element("proposal", attrs))
