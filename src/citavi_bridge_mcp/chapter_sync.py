"""Chapter sync: what has to change so that the categories follow the outline of a Word document.

The plan is computed here and kept in the connection folder, so that no IDs pass through the model. Only what the
sync itself created (or took over because it matched exactly) is ever renamed or unassigned by it. It deletes nothing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import uuid

from .safety import BridgeError
from .vendor.plan_word_chapters import plain_text

TITLES_PER_PLAN = 100
NEW_CATEGORIES_PER_PLAN = 100
RENAMES_PER_PLAN = 25  # PlanMaxCategoryActions of the generated bridge.
MAX_DEPTH = 6  # The bridge creates paths of at most six levels.
_EXAMPLES = 5


def _key(name: str) -> str:
    return plain_text(name)


def flatten(tree: list[dict]) -> dict[str, dict]:
    """Live category tree -> id: {name, parent}."""
    result: dict[str, dict] = {}

    def walk(nodes, parent):
        for node in nodes:
            cid, name = (node.get("id") or "").strip(), (node.get("name") or "").strip()
            if cid and name:
                result[cid] = {"name": name, "parent": parent}
                walk(node.get("children") or [], cid)

    walk(tree, "")
    return result


def path_of(categories: dict[str, dict], cid: str) -> list[str]:
    path: list[str] = []
    while cid:
        path.append(categories[cid]["name"])
        cid = categories[cid]["parent"]
    return path[::-1]


def find_path(categories: dict[str, dict], path: list[str]) -> str:
    """The category at this path, or "". The exact spelling wins over one that only looks the same."""
    parent = ""
    for name in path:
        children = [(cid, row["name"]) for cid, row in categories.items() if row["parent"] == parent]
        found = [cid for cid, other in children if other == name] or [cid for cid, other in children if _key(other) == _key(name)]
        if not found:
            return ""
        parent = found[0]
    return parent


def empty_state() -> dict:
    return {"categories": {}, "assignments": {}}


def resolve_references(extracted: dict, known_ids: set[str]) -> tuple[list[tuple[str, tuple[str, ...]]], set[str], list[dict]]:
    """(title, chapter path) of every citation, all cited titles, and the citations without exactly one title."""
    cited_in: list[tuple[str, tuple[str, ...]]] = []
    cited: set[str] = set()
    unresolved: list[dict] = []
    for placeholder in extracted["placeholders"]:
        rid = placeholder.get("reference_id", "")
        path = tuple(placeholder.get("chapter_path") or ())
        found = {rid, *placeholder.get("other_reference_ids", ())} & known_ids
        if len(found) != 1:
            row = {"reference_id": rid, "title": placeholder.get("title", ""), "chapter_path": list(path),
                   "candidates": sorted(found)}
            if row not in unresolved:
                unresolved.append(row)
            continue
        rid = found.pop()
        cited.add(rid)
        if path:
            cited_in.append((rid, path))
    return cited_in, cited, unresolved


def build_plan(extracted: dict, tree: list[dict], references: dict[str, dict], state: dict | None,
               uncited_category: str | None) -> dict:
    """references: id -> {title, category_ids, parent_id}. Nothing is changed or written here."""
    categories = flatten(tree)
    cited_in, cited, unresolved = resolve_references(extracted, set(references))
    titles = {tuple(path): title for path, title in extracted["titles_by_path"].items()}

    # Only chapters with citations and the chapters above them, in the order of the document.
    wanted = {path[:depth] for _, path in cited_in for depth in range(1, len(path) + 1)}
    order = [tuple(path) for path in extracted["outline_paths"] if tuple(path) in wanted]
    if any(len(path) > MAX_DEPTH for path in order):
        raise BridgeError("chapter-depth-limit", max_depth=MAX_DEPTH)

    owned = {cid: row for cid, row in (state or empty_state())["categories"].items() if cid in categories}
    node_of: dict[tuple[str, ...], str] = {}  # chapter path -> category id, "" while it does not exist
    renames: list[dict] = []
    claimed: set[str] = set()
    siblings: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    for path in order:
        siblings.setdefault(path[:-1], []).append(path)

    for above in sorted(siblings, key=len):
        parent = node_of[above] if above else ""
        children = [cid for cid, row in categories.items() if row["parent"] == parent] if parent or not above else []

        def pick(path, accept):
            if path not in node_of:
                found = next((cid for cid in children if cid not in claimed and accept(path, cid)), "")
                if found:
                    node_of[path] = found
                    claimed.add(found)

        def same_name(path, cid):
            return _key(categories[cid]["name"]) == _key(path[-1])

        def same_heading(path, cid):
            return cid in owned and owned[cid].get("title") == titles[path]

        # Same name first; then a chapter of ours whose number shifted; then a category someone else named like this.
        for path in siblings[above]:
            pick(path, lambda p, c: same_name(p, c) and (c not in owned or owned[c].get("title") == titles[p]))
        for path in siblings[above]:
            pick(path, same_heading)
        for path in siblings[above]:
            pick(path, same_name)
        for path in siblings[above]:
            node_of.setdefault(path, "")
            cid = node_of[path]
            if cid and cid in owned and _key(categories[cid]["name"]) != _key(path[-1]) and owned[cid].get("title") == titles[path]:
                renames.append({"id": cid, "expected_name": categories[cid]["name"], "new_name": path[-1]})

    # Paths as they will be after renaming: that is where creating and assigning look them up.
    renamed = {row["id"]: row["new_name"] for row in renames}
    final: dict[tuple[str, ...], tuple[str, ...]] = {}
    for path in order:
        cid = node_of[path]
        name = renamed.get(cid, categories[cid]["name"]) if cid else path[-1]
        final[path] = (*final.get(path[:-1], ()), name)

    desired: dict[str, set[tuple[str, ...]]] = {}  # title -> chapter categories (final paths)
    for rid, path in cited_in:
        desired.setdefault(rid, set()).add(final[path])
    node_by_final = {final[path]: node_of[path] for path in order}

    # While a citation is overlooked, nothing is removed and nothing counts as not cited.
    withheld = bool(unresolved or extracted.get("uncovered_citations")
                    or extracted.get("ignored_notes", {}).get("ambiguous"))
    collected_works: list[str] = []
    uncited: list[str] = []
    collection = ""
    if uncited_category:
        parents = {references[rid].get("parent_id") for rid in cited}
        for rid in sorted(set(references) - cited):
            (collected_works if rid in parents else uncited).append(rid)
        collection = find_path(categories, [uncited_category])
        if withheld:
            uncited = []
        if uncited:
            path = (categories[collection]["name"],) if collection else (uncited_category,)
            node_by_final[path] = collection
            for rid in uncited:
                desired.setdefault(rid, set()).add(path)

    # Take over what a previous way of working built, but only where a category holds exactly what belongs into it.
    adopted_categories: dict[str, str] = {}
    adopted_assignments: dict[str, list[str]] = {}
    if state is None:
        members: dict[str, set[str]] = {}
        for rid, row in references.items():
            for cid in row["category_ids"]:
                members.setdefault(cid, set()).add(rid)
        heading = {final[path]: titles[path] for path in order}
        for path, cid in node_by_final.items():
            belongs = {rid for rid, paths in desired.items() if path in paths}
            if cid and members.get(cid, set()) == belongs:
                adopted_categories[cid] = heading.get(path, path[-1])
                for rid in belongs:
                    adopted_assignments.setdefault(rid, []).append(cid)

    owned_assignments = {rid: set(ids) for rid, ids in (state or empty_state())["assignments"].items()}
    for rid, ids in adopted_assignments.items():
        owned_assignments.setdefault(rid, set()).update(ids)

    assignments: dict[str, dict] = {}
    for rid in sorted(set(desired) | set(owned_assignments)):
        if rid not in references:
            continue
        current = set(references[rid]["category_ids"])
        paths = desired.get(rid, set())
        keep = {node_by_final[path] for path in paths if node_by_final[path]}
        add = sorted(list(path) for path in paths if node_by_final[path] not in current)
        remove = [] if withheld else sorted((owned_assignments.get(rid, set()) & current) - keep)
        if add or remove:
            assignments[rid] = {"add": add, "remove": remove}

    creates = [list(final[path]) for path in order if not node_of[path]]
    if uncited and not collection:
        creates.append([uncited_category])

    # Headings by final path, so that applying can note what each new category stands for.
    headings = {json.dumps(list(final[path]), ensure_ascii=False): titles[path] for path in order}
    if uncited:
        headings[json.dumps([categories[collection]["name"] if collection else uncited_category], ensure_ascii=False)] = (
            uncited_category)

    return {
        "renames": renames,
        "creates": creates,
        "assignments": assignments,
        "headings": headings,
        "adopted": {"categories": adopted_categories, "assignments": adopted_assignments},
        "removals_withheld": withheld,
        "unresolved_references": unresolved,
        "uncovered_citations": extracted.get("uncovered_citations", []),
        "collected_works_without_category": [{"reference_id": rid, "title": references[rid]["title"]}
                                             for rid in collected_works],
        "summary": {
            "chapter_categories": len(order),
            "chapter_assignments": len({(rid, final[path]) for rid, path in cited_in}),
            "cited_titles_in_chapters": len({rid for rid, _ in cited_in}),
            "uncited_titles_in_collection": len(uncited),
            "collected_works_without_category": len(collected_works),
            "citations_before_first_heading": sum(1 for p in extracted["placeholders"] if not p.get("chapter_path")),
            "headings_without_contents_line": extracted.get("headings_without_contents_line", 0),
            "categories_to_create": len(creates),
            "categories_to_rename": len(renames),
            "assignments_to_add": sum(len(row["add"]) for row in assignments.values()),
            "assignments_to_remove": sum(len(row["remove"]) for row in assignments.values()),
            "titles_to_change": len(assignments),
            "adopted_categories": len(adopted_categories),
            "adopted_assignments": sum(map(len, adopted_assignments.values())),
        },
    }


def examples(plan: dict, references: dict[str, dict]) -> dict:
    """A few lines to tell the person what will happen. The full plan stays in the file."""
    def rows(kind):
        found = [{"title": references[rid]["title"][:120], kind: row[kind] if kind == "add" else len(row[kind])}
                 for rid, row in plan["assignments"].items() if row[kind]]
        return found[:_EXAMPLES]

    return {"create": plan["creates"][:_EXAMPLES], "rename": [[r["expected_name"], r["new_name"]]
                                                             for r in plan["renames"][:_EXAMPLES]],
            "add": rows("add"), "remove": rows("remove"),
            "collected_works_without_category": [row["title"][:120]
                                                 for row in plan["collected_works_without_category"][:_EXAMPLES]]}


def rename_batches(rows: list[dict], categories: dict[str, dict]) -> list[list[dict]]:
    """Packages in an order in which a new name is free by the time it is taken: §2 moves before §1 becomes §2."""
    moving = {row["id"]: row for row in rows}
    holder = {(row["parent"], row["name"].casefold()): cid for cid, row in categories.items()}
    ordered, seen = [], set()

    def visit(row):
        if row["id"] in seen:
            return
        seen.add(row["id"])
        blocker = holder.get((categories.get(row["id"], {}).get("parent"), row["new_name"].casefold()))
        if blocker in moving:
            visit(moving[blocker])
        ordered.append(row)

    for row in rows:
        visit(row)
    return [ordered[start:start + RENAMES_PER_PLAN] for start in range(0, len(ordered), RENAMES_PER_PLAN)]


def create_batches(creates: list[list[str]], categories: dict[str, dict]) -> list[list[list[str]]]:
    """Missing paths in packages of at most NEW_CATEGORIES_PER_PLAN new categories."""
    batches, batch, new = [], [], set()
    for path in creates:
        if find_path(categories, path):
            continue
        adds = {tuple(path[:depth]) for depth in range(1, len(path) + 1) if not find_path(categories, path[:depth])}
        if batch and len(new | adds) > NEW_CATEGORIES_PER_PLAN:
            batches.append(batch)
            batch, new = [], set()
        batch.append(path)
        new |= adds
    if batch:
        batches.append(batch)
    return batches


def pending_assignments(plan: dict, categories: dict[str, dict], current: dict[str, list[str]]) -> list[dict]:
    """What is still to assign, seen from the live state. So an interrupted run simply continues."""
    result = []
    for rid, row in plan["assignments"].items():
        have = list(current.get(rid, []))
        target = [cid for cid in have if cid not in row["remove"]]
        for path in row["add"]:
            cid = find_path(categories, path)
            if not cid:
                raise BridgeError("chapter-plan-outdated")
            if cid not in target:
                target.append(cid)
        if target != have:
            result.append({"reference_id": rid, "expected_ids": have, "target_ids": target})
    return result


class Store:
    """Plans, their progress and the note of what the sync owns, one folder per connection."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _read(self, name: str):
        try:
            return json.loads((self.folder / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise BridgeError("chapter-sync-file-damaged", file=name) from exc

    def _write(self, name: str, value) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / f"{name}.{uuid.uuid4().hex}.tmp"
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.folder / name)

    @staticmethod
    def _plan_file(plan_id: str) -> str:
        if not isinstance(plan_id, str) or not re.fullmatch(r"[a-f0-9]{32}", plan_id):
            raise BridgeError("chapter-plan-not-found")
        return f"plan-{plan_id}.json"

    def save_plan(self, plan: dict) -> str:
        plan_id = uuid.uuid4().hex
        self._write(self._plan_file(plan_id), {**plan, "plan_id": plan_id})
        return plan_id

    def plan(self, plan_id: str) -> dict:
        found = self._read(self._plan_file(plan_id))
        if found is None:
            raise BridgeError("chapter-plan-not-found")
        return found

    def state(self) -> dict | None:
        return self._read("state.json")

    def save_state(self, state: dict | None) -> None:
        if state is None:
            (self.folder / "state.json").unlink(missing_ok=True)
        else:
            self._write("state.json", state)

    def progress(self, plan_id: str) -> dict | None:
        return self._read("progress-" + self._plan_file(plan_id)[5:])

    def save_progress(self, plan_id: str, progress: dict) -> None:
        self._write("progress-" + self._plan_file(plan_id)[5:], progress)
