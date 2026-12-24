"""The planning tools as operations of make_change and prepare_change.

Every tool in the list costs tokens in every conversation. So the list shows the planning tools as one tool with a short
signature each. Their own names still work, with the same checks, and describe_write_schemas has the full schema.
"""
from __future__ import annotations

import base64

PREFIX = "prepare_"
# Deletes a file, so the list shows it by itself and clients can ask before it runs.
LISTED = frozenset({"prepare_remove_attachment", "prepare_change"})
_LIST_KINDS = {"str_list": "[]", "str_list|none": "[]", "person_list|none": "[]", "dict_list": "[]", "edits_list": "[]",
               "tag_assignments_list": "[]", "str_list_list": "[][]"}
# Left out of the signatures: the plan's file name, and a limit that only matters when a plan was refused because of it.
_QUIET = frozenset({"name", "maximum_affected_references"})

# Operation of the applied plan -> operation that takes it back. The bridge has none for the additions missing here.
UNDO = {
    "apply-batch": "undo", "composite-plan": "undo-composite", "update-knowledge-item": "undo-knowledge",
    **dict.fromkeys(("create-person", "rename-person", "replace-reference-persons", "merge-persons"), "undo-persons"),
    **dict.fromkeys(("set-publishers", "edit-periodicals", "create-periodical", "merge-periodicals", "set-person-sex",
                     "set-reference-periodical", "set-reference-series", "set-parent-reference", "change-reference-type",
                     "convert-commentary"),
                    "undo-relations"),
    **dict.fromkeys(("create-categories", "assign-categories-batch", "assign-groups", "assign-keywords", "update-task",
                     "set-citation-style", "reorder-categories", "reorder-organizer"), "undo-organize"),
}


def folded_tools(specs: dict) -> dict[str, str]:
    """Operation name of make_change and prepare_change -> planning tool."""
    return {name.removeprefix(PREFIX): name for name in specs if name.startswith(PREFIX) and name not in LISTED}


def operation_key(operation: str) -> str:
    """Accept the spelling of a plan (rename-person) and of the planning tool (prepare_rename_person) as well."""
    name = operation.strip().replace("-", "_").removeprefix(PREFIX)
    return "field_edits" if name == "apply_batch" else name


def signatures(specs: dict) -> str:
    def one(key: str, tool: str) -> str:
        arguments = [name + _LIST_KINDS.get(kind, "") + ("" if required else "?")
                     for name, (kind, required) in specs[tool].items() if required or name not in _QUIET]
        return f"{key}({', '.join(arguments)})"
    return "; ".join(one(key, tool) for key, tool in folded_tools(specs).items())


def undo_call(operation: str, request_id: str, session: str | None) -> dict | None:
    """The call that takes a change back. With the session, because the bridge otherwise only looks in the current one."""
    if operation not in UNDO or not request_id:
        return None
    return {"operation": "undo", "arguments": {"undo_operation": UNDO[operation], "undo_request_id": request_id,
                                               **({"original_session_token": session} if session else {})}}


def previous_values(plan, limit: int = 300) -> list[dict]:
    """The values a plan replaces, read by the bridge when it wrote the plan. Long ones are cut, the journal keeps them whole."""
    rows = []
    for path in ("command/change", "command/step/change"):
        for change in plan.iterfind(path):
            expected = change.find("expected")
            if expected is None:
                continue
            text = expected.text or ""
            if expected.get("encoding") == "base64-utf16le":  # Characters XML cannot hold.
                try:
                    text = base64.b64decode(text, validate=True).decode("utf-16-le", "replace")
                except ValueError:
                    continue
            rows.append({"reference_id": change.get("id"), "field": change.get("field"),
                         "before": text if len(text) <= limit else text[:limit] + "…"})
    return rows


def linked_changes(plan, titles: int = 25, limit: int = 300) -> list[dict]:
    """Which titles a merge or an assignment touches, and the names and values it replaces. The bridge read them for the plan."""
    rows = []
    for path in ("command/personPlan", "command/relationPlan"):
        for part in plan.iterfind(path):
            before, after = part.find("before/state"), part.find("after/state")
            # A type change has its own list.
            if before is None or after is None or part.get("operation") == "change-reference-type":
                continue
            later = {item.get("id"): item for item in after.iterfind("*/*")}
            references = before.findall("references/reference")
            # The plan also lists the contributions of a changed work. Then it names the title it changes.
            target = part.get("referenceId")
            changed = [item for item in references if item.get("id") == target] if target else references if len(references) == 1 else []
            replaced = []
            for item in [*before.iterfind("persons/person"), *before.iterfind("periodicals/periodical"),
                         *before.iterfind("seriesTitles/seriesTitle"), *before.iterfind("parents/parent"), *changed]:
                name = item.get("title") or item.get("name") or ", ".join(filter(None, (item.get("LastName"), item.get("FirstName"))))
                now = later.get(item.get("id"))
                old = {} if now is None else {key: value for key, value in item.attrib.items() if now.get(key) != value}
                replaced.append({key: value if len(value) <= limit else value[:limit] + "…"
                                 for key, value in {**old, "id": item.get("id") or "", "name": name}.items()})
            series = [item.get("id") for item in before.iterfind("series/series")]
            if not (references or series or replaced):  # A new person replaces nothing.
                continue
            rows.append({"operation": part.get("operation"), "affected_count": len(references),
                         "reference_ids": [item.get("id") for item in references[:titles]],
                         **({"series_title_ids": series[:titles]} if series else {}), "before": replaced})
    return rows
