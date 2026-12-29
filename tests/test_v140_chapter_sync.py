"""The chapter sync: categories follow the Word outline, only its own work is changed, and it can be taken back."""
import copy
import unittest
from unittest import mock
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.changes import undo_call
from citavi_bridge_mcp.chapter_sync import Store, flatten, path_of
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.tools import Tools
from test_v100_review import ChapterDiffCase
from test_v130_make_change import MakeChange, Writer


def ident(number):
    return str(uuid.UUID(int=1000 + number))


class Model:
    """Categories and assignments as Citavi would hold them, changed by the orders the adapter writes."""

    def __init__(self, titles, parents=()):
        self.categories, self.created, self.next, self.fail = {}, {}, 0, None
        self.references = {rid: {"title": title, "parent_id": "", "category_ids": []} for rid, title in titles.items()}
        for child, parent in parents:
            self.references[child]["parent_id"] = parent

    def add(self, name, parent=""):
        self.next += 1
        self.categories[ident(self.next)] = {"name": name, "parent": parent}
        return ident(self.next)

    def tree(self, parent=""):
        return [{"id": cid, "name": row["name"], "children": self.tree(cid)}
                for cid, row in self.categories.items() if row["parent"] == parent]

    def paths(self):
        return sorted(" > ".join(path_of(flatten(self.tree()), cid)) for cid in self.categories)

    def assigned(self):
        return {self.references[rid]["title"]: sorted(" > ".join(path_of(flatten(self.tree()), cid)) for cid in row["category_ids"])
                for rid, row in self.references.items() if row["category_ids"]}

    def apply(self, proposal_xml, request_id):
        proposal = ET.fromstring(proposal_xml)
        operation = proposal.get("operation")
        if operation == "create-categories":
            made = []
            for path in proposal.findall("path"):
                parent = ""
                for segment in path.findall("segment"):
                    found = [c for c, r in self.categories.items() if r["parent"] == parent and r["name"] == segment.text]
                    parent = found[0] if found else self.add(segment.text, parent)
                    if not found:
                        made.append(parent)
            self.created[request_id] = made
        elif operation == "rename-categories":
            for row in proposal.findall("rename"):
                assert self.categories[row.get("id")]["name"] == row.get("expectedName")
                self.categories[row.get("id")]["name"] = row.get("newName")
        elif operation == "assign-categories-batch":
            for row in proposal.findall("assignment"):
                reference = self.references[row.get("referenceId")]
                assert sorted(reference["category_ids"]) == sorted(filter(None, row.get("expectedIds").split(",")))
                target = [c for c in row.get("targetIds").split(",") if c]
                assert target or row.get("allowClear") == "true"
                reference["category_ids"] = target
        elif operation == "undo-organize":
            for cid in reversed(self.created[proposal.get("undoRequestId")]):
                assert not any(r["parent"] == cid for r in self.categories.values())
                assert not any(cid in r["category_ids"] for r in self.references.values())
                del self.categories[cid]
        else:
            raise AssertionError(operation)
        return operation


class SyncCase(ChapterDiffCase):
    STYLES = ChapterDiffCase.STYLES.replace("</w:styles>", "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:pPr><w:outlineLvl w:val="{n - 1}"/>'
        "</w:pPr></w:style>" for n in range(2, 10))
        + '<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style></w:styles>')
    C = ident(901)
    D = ident(902)

    def setUp(self):
        super().setUp()
        self.model = Model({self.A: "Work A", self.B: "Work B", self.C: "Collected", self.D: "Contribution"},
                           parents=[(self.D, self.C)])
        real = self.tools.chapter_inputs
        self.tools.list_categories_tree_live = lambda: {"data": {"categories": []}}
        meta = real()[2]
        self.tools.chapter_inputs = lambda: (copy.deepcopy(self.model.references), self.model.tree(), meta)
        self.tools.list_categories_tree_live = lambda: {"data": {"categories": self.model.tree()}}

    def outline(self, *chapters):
        """chapters: (level, number, heading, cited title or None). With a table of contents like Word writes it."""
        contents, body = "", ""
        for index, (level, number, text, cited) in enumerate(chapters):
            mark = f"_Toc{index}"
            contents += (f'<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr><w:hyperlink w:anchor="{mark}"><w:r><w:t>{number}</w:t>'
                         f'<w:tab/><w:t>{text}</w:t><w:tab/><w:t>12</w:t></w:r></w:hyperlink></w:p>')
            body += (f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr><w:bookmarkStart w:id="{index}" w:name="{mark}"/>'
                     f'<w:r><w:t>{text}</w:t></w:r></w:p>')
            for rid in ([cited] if isinstance(cited, str) else cited or []):
                body += "<w:p>" + (rid if rid.startswith("<") else self.field(rid)) + "</w:p>"
        return contents + body

    def plan(self, body, **options):
        options = {"max_level": 6, "numbered": True, **options}
        data = self.tools.plan_chapter_category_diff(str(self.word(body)), **options)["data"]
        self.stored = self.tools.chapter_store().plan(data["plan_id"])
        return data

    def run_plan(self, plan_id, direction="apply", stop_after=None):
        kinds = []
        for number in range(50):
            step = self.tools.chapter_next_step(plan_id, direction)["data"]
            if step["done"] or number == stop_after:
                return kinds
            request_id = uuid.uuid4().hex
            operation = self.model.apply(step["proposal_xml"], request_id)
            self.tools.chapter_step_done(plan_id, direction, undo_call(operation, request_id, "a" * 32))
            kinds.append(step["kind"])
        self.fail("does not converge")

    def sync(self, body, **options):
        data = self.plan(body, **options)
        self.run_plan(data["plan_id"])
        return data


FIRST = [(2, "Erster Abschnitt", "Grundlagen", None), (3, "§ 1", "Begriff", None)]


class ChapterSync(SyncCase):
    def base_outline(self):
        return self.outline(
            (2, "Erster Abschnitt", "Grundlagen", None),
            (3, "§ 1", "Begriff", self.A),
            (6, "1.", "Rechtliches", self.B),
            (3, "§ 2", "Verfahren", None),
            (6, "1.", "Rechtliches", self.D),
            (3, "§ 3", "Ohne Zitate", None))

    def test_first_run_uses_numbers_and_only_cited_chapters(self):
        data = self.sync(self.base_outline(), uncited_category="Nicht zitiert")
        top = "Erster Abschnitt: Grundlagen"
        self.assertEqual(self.model.paths(), sorted([
            top, f"{top} > § 1 Begriff", f"{top} > § 1 Begriff > 1. Rechtliches",
            f"{top} > § 2 Verfahren", f"{top} > § 2 Verfahren > 1. Rechtliches"]))
        self.assertEqual(self.model.assigned(), {
            "Work A": [f"{top} > § 1 Begriff"], "Work B": [f"{top} > § 1 Begriff > 1. Rechtliches"],
            "Contribution": [f"{top} > § 2 Verfahren > 1. Rechtliches"]})
        summary = data["summary"]
        self.assertEqual((summary["chapter_categories"], summary["cited_titles_in_chapters"],
                          summary["uncited_titles_in_collection"], summary["collected_works_without_category"]), (5, 3, 0, 1))
        self.assertEqual([row["title"] for row in self.stored["collected_works_without_category"]], ["Collected"])

    def test_second_run_changes_nothing(self):
        self.sync(self.base_outline())
        before = (self.model.paths(), self.model.assigned())
        data = self.plan(self.base_outline())
        self.assertEqual([data["summary"][key] for key in ("categories_to_create", "categories_to_rename", "titles_to_change")],
                         [0, 0, 0])
        self.assertEqual(self.run_plan(data["plan_id"]), [])
        self.assertEqual((self.model.paths(), self.model.assigned()), before)

    def test_inserted_chapter_renames_and_moved_citation_moves(self):
        self.sync(self.base_outline())
        ids = dict(self.model.categories)
        body = self.outline(
            (2, "Erster Abschnitt", "Grundlagen", None),
            (3, "§ 1", "Neu", self.B),
            (3, "§ 2", "Begriff", None),
            (6, "1.", "Rechtliches", self.A),
            (3, "§ 3", "Verfahren", None),
            (6, "1.", "Rechtliches", self.D))
        data = self.plan(body)
        self.assertEqual((data["summary"]["categories_to_create"], data["summary"]["categories_to_rename"]), (1, 2))
        self.assertEqual(self.run_plan(data["plan_id"]), ["rename", "create", "assign"])
        top = "Erster Abschnitt: Grundlagen"
        self.assertEqual(self.model.assigned(), {
            "Work A": [f"{top} > § 2 Begriff > 1. Rechtliches"], "Work B": [f"{top} > § 1 Neu"],
            "Contribution": [f"{top} > § 3 Verfahren > 1. Rechtliches"]})
        # Renamed, not created again. The emptied chapter category stays: the sync deletes nothing.
        for cid, row in ids.items():
            self.assertIn(cid, self.model.categories)
        self.assertEqual(len(self.model.categories), len(ids) + 1)

    def test_tracked_deletion_removes_only_what_the_sync_assigned(self):
        self.sync(self.base_outline())
        manual = self.model.add("Von Hand")
        self.model.references[self.A]["category_ids"].append(manual)
        deleted = f'<w:del w:id="9">{self.field(self.A)}</w:del>'
        body = self.base_outline().replace(self.field(self.A), deleted)
        self.sync(body)
        self.assertEqual(self.model.assigned()["Work A"], ["Von Hand"])

    def test_manual_assignment_into_a_chapter_is_never_removed(self):
        self.sync(self.base_outline())
        chapter = self.model.references[self.A]["category_ids"][0]
        self.model.references[self.B]["category_ids"].append(chapter)
        data = self.plan(self.base_outline())
        self.assertEqual(data["summary"]["assignments_to_remove"], 0)

    def test_unresolved_citation_withholds_every_removal(self):
        self.sync(self.base_outline())
        body = self.base_outline().replace(self.field(self.A), self.field(ident(999)))
        data = self.plan(body)
        self.assertTrue(data["removals_withheld"])
        self.assertEqual(data["summary"]["assignments_to_remove"], 0)

    def test_nothing_is_collected_as_uncited_while_citations_are_overlooked(self):
        textbox = ("<w:p><w:r><w:pict><v:shape xmlns:v='urn:schemas-microsoft-com:vml'><v:textbox><w:txbxContent><w:p>"
                   + self.field(self.B) + "</w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>")
        data = self.plan(self.outline((2, "A.", "Eins", self.A)) + textbox, uncited_category="Nicht zitiert")
        self.assertTrue(data["removals_withheld"])
        self.assertEqual(data["summary"]["uncited_titles_in_collection"], 0)
        self.assertEqual(list(self.stored["assignments"]), [self.A])

    def test_many_renames_go_in_packages_the_bridge_accepts_and_free_names_first(self):
        from citavi_bridge_mcp.chapter_sync import rename_batches

        categories = {ident(n): {"name": f"{n}.", "parent": ""} for n in range(1, 41)}
        rows = [{"id": ident(n), "expected_name": f"{n}.", "new_name": f"{n + 1}."} for n in range(1, 41)]
        names = {cid: row["name"] for cid, row in categories.items()}
        batches = rename_batches(rows, categories)
        self.assertEqual([len(batch) for batch in batches], [25, 15])
        for batch in batches:  # After every package the names are unique again.
            for row in batch:
                names[row["id"]] = row["new_name"]
            self.assertEqual(len(set(names.values())), len(names))

    def test_uncited_titles_are_collected_and_leave_when_cited(self):
        body = self.outline((2, "A.", "Eins", self.A), (2, "B.", "Zwei", self.D))
        self.sync(body, uncited_category="Nicht zitiert")
        self.assertEqual(self.model.assigned()["Work B"], ["Nicht zitiert"])
        self.assertNotIn("Collected", self.model.assigned())
        self.sync(self.outline((2, "A.", "Eins", [self.A, self.B]), (2, "B.", "Zwei", self.D)),
                  uncited_category="Nicht zitiert")
        self.assertEqual(self.model.assigned()["Work B"], ["A. Eins"])

    def test_undo_takes_back_everything_and_an_interrupted_run_continues(self):
        manual = self.model.add("Von Hand")
        self.model.references[self.A]["category_ids"] = [manual]
        start = (self.model.paths(), self.model.assigned())
        data = self.plan(self.base_outline())
        self.assertEqual(self.run_plan(data["plan_id"], stop_after=1), ["create"])
        self.assertEqual(self.run_plan(data["plan_id"]), ["assign"])
        self.assertEqual(self.run_plan(data["plan_id"], direction="undo"), ["assign", "create"])
        self.assertEqual((self.model.paths(), self.model.assigned()), start)
        self.assertIsNone(self.tools.chapter_store().state())
        with self.assertRaises(BridgeError) as caught:
            self.tools.chapter_next_step(data["plan_id"])
        self.assertEqual(caught.exception.code, "chapter-plan-undone")

    def test_a_step_whose_answer_was_lost_is_not_repeated(self):
        data = self.plan(self.base_outline())
        step = self.tools.chapter_next_step(data["plan_id"])["data"]
        self.model.apply(step["proposal_xml"], uuid.uuid4().hex)  # Citavi did it, nobody recorded it.
        self.assertEqual(self.run_plan(data["plan_id"]), ["assign"])
        self.assertEqual(len(self.model.categories), 5)

    def test_an_existing_tree_that_matches_is_taken_over(self):
        top = self.model.add("Erster Abschnitt: Grundlagen")
        chapter = self.model.add("§ 1 Begriff", top)
        self.model.references[self.A]["category_ids"] = [chapter]
        data = self.sync(self.outline(*FIRST[:1], (3, "§ 1", "Begriff", self.A)))
        self.assertEqual((data["summary"]["adopted_categories"], data["summary"]["adopted_assignments"],
                          data["summary"]["categories_to_create"], data["summary"]["titles_to_change"]), (2, 1, 0, 0))
        # Taken over, so a shifted number renames it and a removed citation is followed.
        self.sync(self.outline(*FIRST[:1], (3, "§ 2", "Begriff", self.B)))
        self.assertEqual(self.model.categories[chapter]["name"], "§ 2 Begriff")
        self.assertEqual(self.model.assigned(), {"Work B": ["Erster Abschnitt: Grundlagen > § 2 Begriff"]})

    def test_skipped_levels_are_no_chapter_and_max_level_counts_used_ones(self):
        body = self.outline((2, "", "Teil", None), (4, "", "Abschnitt", None), (7, "", "Tief", self.A), (9, "", "Ganz tief", self.B))
        self.sync(body, max_level=3, numbered=False)
        self.assertEqual(self.model.paths(), ["Teil", "Teil > Abschnitt", "Teil > Abschnitt > Tief"])
        self.assertEqual(self.model.assigned(), {"Work A": ["Teil > Abschnitt > Tief"], "Work B": ["Teil > Abschnitt > Tief"]})


class ChapterSyncThroughMakeChange(MakeChange):
    """The server runs the packages one after another and answers once."""

    async def test_apply_and_undo_in_one_call_each(self):
        model = Model({ident(1): "Work"})
        model.add("Alt")
        store = Store(self.base_folder())
        plan_id = store.save_plan({"renames": [], "creates": [["Teil", "Kapitel"]], "headings": {},
                                   "assignments": {ident(1): {"add": [["Teil", "Kapitel"]], "remove": []}},
                                   "adopted": {"categories": {}, "assignments": {}}})
        outer = self

        class Citavi(Writer):
            def apply_write_plan(self, plan_path, expected_plan_sha256, archive_evidence_path=None):
                request_id = uuid.uuid4().hex
                operation = model.apply(ET.tostring(self.proposal, encoding="unicode"), request_id)
                reply = self._step("apply_write_plan", {"plan_sha256": "a" * 64, "verification_scope": "full",
                                                        "verification_warnings": [],
                                                        "undo": undo_call(operation, request_id, outer.session)}, applied=True)
                return reply

        self.writer.__class__ = Citavi
        with mock.patch.object(Tools, "chapter_store", lambda tools: store), \
                mock.patch.object(Tools, "chapter_inputs", lambda tools: (copy.deepcopy(model.references), model.tree(), {})), \
                mock.patch.object(Tools, "list_categories_tree_live",
                                  lambda tools: {"control": {}, "data": {"categories": model.tree()}}):
            async with Client(self.server) as client:
                reply = await client.call_tool("make_change", {"operation": "apply_chapter_plan",
                                                               "arguments": {"plan_id": plan_id}})
                control, data = reply.structured_content["control"], reply.structured_content["data"]
                self.assertFalse(reply.is_error, reply.structured_content)
                self.assertEqual(data["completed_steps"], ["create", "assign"])
                self.assertEqual(model.assigned(), {"Work": ["Teil > Kapitel"]})
                undone = await client.call_tool("make_change", data["undo"])
                self.assertFalse(undone.is_error, undone.structured_content)
        self.assertEqual((model.paths(), model.assigned()), (["Alt"], {}))

    async def test_a_step_that_was_not_saved_is_not_noted_as_done(self):
        model = Model({ident(1): "Work"})
        store = Store(self.base_folder())
        plan_id = store.save_plan({"renames": [], "creates": [["Teil"]], "headings": {},
                                   "assignments": {ident(1): {"add": [["Teil"]], "remove": []}},
                                   "adopted": {"categories": {}, "assignments": {}}})
        outer, unsaved = self, [False]

        class Citavi(Writer):
            def apply_write_plan(self, plan_path, expected_plan_sha256, archive_evidence_path=None):
                request_id = uuid.uuid4().hex
                operation = model.apply(ET.tostring(self.proposal, encoding="unicode"), request_id)
                return self._step("apply_write_plan", {"plan_sha256": "a" * 64, "verification_scope": "full",
                                                       "verification_warnings": [],
                                                       "undo": undo_call(operation, request_id, outer.session)}, applied=True)

        self.writer.__class__ = Citavi
        self.writer.broken["save_project"] = {"control": {"outcome": "failed-or-unknown"}}
        with mock.patch.object(Tools, "chapter_store", lambda tools: store), \
                mock.patch.object(Tools, "chapter_inputs", lambda tools: (copy.deepcopy(model.references), model.tree(), {})), \
                mock.patch.object(Tools, "chapter_save_pending", lambda tools: {"data": {"pending": unsaved[0]}, "control": {"outcome": "success"}}), \
                mock.patch.object(Tools, "list_categories_tree_live",
                                  lambda tools: {"control": {}, "data": {"categories": model.tree()}}):
            call = {"operation": "apply_chapter_plan", "arguments": {"plan_id": plan_id}}
            async with Client(self.server) as client:
                reply = await client.call_tool("make_change", call)
                self.assertTrue(reply.is_error)
                self.assertEqual(store.progress(plan_id)["steps"], [])
                unsaved[0] = True
                reply = await client.call_tool("make_change", call)
                self.assertEqual(reply.structured_content["control"]["code"], "chapter-step-not-saved")
                unsaved[0], self.writer.broken = False, {}  # The person saved it.
                reply = await client.call_tool("make_change", call)
                self.assertFalse(reply.is_error, reply.structured_content)
                self.assertEqual([step["kind"] for step in store.progress(plan_id)["steps"]], ["create", "assign"])
                undone = await client.call_tool("make_change", reply.structured_content["data"]["undo"])
                self.assertFalse(undone.is_error, undone.structured_content)
        self.assertEqual((model.paths(), model.assigned()), ([], {}))

    def base_folder(self):
        import tempfile
        from pathlib import Path
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name)


# Only the new test: the inherited ones run in their own module.
for name in [n for n in dir(MakeChange) if n.startswith("test_")]:
    setattr(ChapterSyncThroughMakeChange, name, None)
del MakeChange, ChapterDiffCase


if __name__ == "__main__":
    unittest.main()
