"""Contracts for existing-ID type changes and bounded diagnostics."""
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from mcp import Client

from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_proposals import (
    ATTACHMENT_ONLY_TYPES, IMPORT_REFERENCE_TYPES, REFERENCE_TYPE_PAIRS, TYPE_CHANGE_SCHEMA,
    build_change_reference_type_proposal, build_composite_plan_proposal, build_field_edits_proposal,
    build_import_record_proposal,
)
from citavi_bridge_mcp.write_transport import _composite_steps, _parse_drift
from fixtures import Fixture

EXAMPLE = TYPE_CHANGE_SCHEMA["example"]
RID = EXAMPLE["reference_id"]


class TypeChanges(unittest.TestCase):
    def test_clean_sdk_flag_is_no_save_receipt_after_failure(self):
        from types import SimpleNamespace
        from citavi_bridge_mcp.tools import Tools

        config = SimpleNamespace(project_name="Synthetic", project_type="DesktopCloud", project_path="cloud:synthetic")
        status = ET.Element("result", name=config.project_name, type=config.project_type, total="2",
                            writes="false", dirty="false", comparisonRequired="true",
                            permanentSaveBlocked="false", lastCheckboxResetReason="mutation-failure")
        result = Tools(SimpleNamespace(config=config, status=lambda: (status, {}))).bridge_status()["control"]
        self.assertFalse(result["sdk_dirty"])
        self.assertTrue(result["project_may_contain_changes"])
        self.assertEqual(result["save_status"], "unknown")
        self.assertFalse(result["sdk_dirty_is_save_confirmation"])

    def test_organization_and_thesis(self):
        from citavi_bridge_mcp.write_proposals import build_create_person_proposal, parse_bibtex_entries
        spec = ET.fromstring(build_create_person_proposal(last_name="Example Forum", is_organization=True,
                                                          abbreviation="EF")).find("people")
        self.assertEqual((spec.get("FirstName"), spec.get("IsOrganization"), spec.get("Abbreviation")), ("", "true", "EF"))
        for first, org in (("", False), ("Ada", True), ("", 1)):
            with self.assertRaises(BridgeError):
                build_create_person_proposal(first, "Test", is_organization=org)
        for kind in ("phdthesis", "mastersthesis", "thesis"):
            rec = parse_bibtex_entries("@" + kind + "{key, title={A}, TitleSupplement={Diss. Test 2025,}}")[0]
            self.assertEqual(rec["reference_type"], "Thesis")
            self.assertIn('name="TitleSupplement">Diss. Test 2025,', build_import_record_proposal(**rec))

    def test_composite_catalogue(self):
        from citavi_bridge_mcp.write_proposals import WRITE_PROPOSAL_SCHEMAS
        self.assertIn("Publisher", WRITE_PROPOSAL_SCHEMAS["editable_fields"])
        self.assertEqual(_composite_steps("set-publishers:rolled-back")[0]["status"], "rolled-back")
        create = {"operation": "create-periodical", "name": "New"}
        link = {"operation": "set-reference-periodical", "reference_id": RID, "periodical_from_step": 1}
        sex = {"operation": "set-person-sex", "items": [{"person_id": RID, "expected_name": "A", "sex": "Male"}]}
        edit = {"operation": "edit-periodicals", "items": [{"periodical_id": RID, "expected_name": "X", "name": "Y"}]}
        doc = ET.fromstring(build_composite_plan_proposal([create, link, sex, edit]))
        self.assertEqual(doc[1][0].get("periodicalFromStep"), "1")
        for bad in ([link], [sex, link], [create, dict(link, periodical_id=RID)], [create, dict(link, periodical_from_step=True)]):
            with self.assertRaises(BridgeError):
                build_composite_plan_proposal(bad)
        changes = [{"reference_id": RID, "field": "Publisher", "value": ""},
                   {"reference_id": RID, "field": "Year", "value": "2025"}]
        step = {"operation": "apply-batch", "edits": changes}
        mixed = ET.fromstring(build_composite_plan_proposal([step, create, dict(link, periodical_from_step=2)]))
        self.assertEqual(mixed[3][0].get("periodicalFromStep"), "3")
        self.assertEqual(mixed[1][0][0].get("value"), "")
        self.assertEqual(ET.fromstring(build_field_edits_proposal(changes[:1])).get("operation"), "set-publishers")
        with self.assertRaises(BridgeError):
            build_composite_plan_proposal([step, dict(step, edits=[dict(changes[0], reference_id=str(uuid.uuid4())) for _ in range(49)])])

    def test_catalogue_constraints(self):
        from citavi_bridge_mcp.write_proposals import build_catalogue_proposal as plan, build_rename_person_proposal
        items = [{"periodical_id": str(uuid.uuid4()), "expected_name": "A", "pagination": "Annually",
                  "standard_abbreviation": ""} for _ in range(25)]
        self.assertEqual(len(ET.fromstring(plan("edit-periodicals", items)).findall("relations/item")), 25)
        for invalid in ([], items + [items[0]], items[:1] * 2, [dict(items[0], pagination="2")],
                        [dict(items[0], x=True)], [dict(items[0], name="")], [{"periodical_id": RID, "expected_name": "A"}]):
            with self.assertRaises(BridgeError):
                plan("edit-periodicals", invalid)
        self.assertIn('Sex="Female"', build_rename_person_proposal(RID, sex="Female"))
        for args in (dict(sex="0"), dict(sex="Male", is_organization=True), dict(first_name="Test"), {}):
            with self.assertRaises(BridgeError):
                build_rename_person_proposal(RID, **args)

    def test_allowed_pairs_and_explicit_clear(self):
        pairs = {(a, b) for a, targets in REFERENCE_TYPE_PAIRS.items() for b in targets}
        self.assertEqual(len(pairs), 13)
        for old, new in pairs:
            proposal = build_change_reference_type_proposal([
                dict(reference_id=RID, expected_type=old, target_type=new)
            ])
            change = ET.fromstring(proposal).find("relations/typeChange")
            self.assertEqual(change.attrib, {"referenceId": RID, "expectedType": old, "targetType": new})
        detach = dict(reference_id=RID, expected_type="Contribution", target_type="JournalArticle",
                      parent_reference_id="", collaborators=[])
        change = ET.fromstring(build_change_reference_type_proposal([detach])).find("relations/typeChange")
        self.assertEqual(change.attrib["parentReferenceId"], "")
        self.assertEqual(change.attrib["Collaborators"], "")

    def test_batch_boundaries_and_validation(self):
        items = [dict(EXAMPLE, reference_id=str(uuid.uuid4())) for _ in range(26)]
        self.assertEqual(len(ET.fromstring(build_change_reference_type_proposal(items[:25])).findall("relations/typeChange")), 25)
        for invalid in ([], items, [EXAMPLE, EXAMPLE], [dict(EXAMPLE, name="bad")],
                        [dict(EXAMPLE, collaborators="bad")], [dict(EXAMPLE, authors=[RID, RID])],
                        [dict(EXAMPLE, expected_type="Book")], [dict(EXAMPLE, target_type="JournalArticle")]):
            with self.assertRaises(BridgeError):
                build_change_reference_type_proposal(invalid)

    def test_composite_and_shared_field_cap(self):
        one = dict(reference_id=RID, expected_type="JournalArticle", target_type="NewspaperArticle")
        edits = [dict(reference_id=RID, field=k, value=v) for k, v in
                 (("Date", "2026-01-01"), ("Year", "2026"), ("Number", "7"))]
        steps = [dict(operation="change-reference-type", **one), dict(operation="apply-batch", edits=edits)]
        root = ET.fromstring(build_composite_plan_proposal(steps))
        self.assertEqual(len(root.findall("step/relations/typeChange")), 1)
        self.assertEqual(len(root.findall("step/change")), 3)
        many = [dict(edits[0], reference_id=str(uuid.uuid4())) for _ in range(51)]
        self.assertTrue(build_field_edits_proposal(many[:50]))
        with self.assertRaises(BridgeError):
            build_field_edits_proposal(many)
        with self.assertRaises(BridgeError):
            build_composite_plan_proposal([dict(operation="apply-batch", edits=part) for part in (many[:25], many[25:])])

    def test_relation_examples_and_distinct_ids(self):
        from citavi_bridge_mcp.write_proposals import WRITE_PROPOSAL_SCHEMAS, build_relation_proposal
        import xml.etree.ElementTree as X
        for op in ("set-parent-reference","merge-periodicals","convert-commentary","rename-categories"):
            root = X.fromstring(WRITE_PROPOSAL_SCHEMAS["xml_examples"][op])
            self.assertEqual(root.get("operation"), op)
            if op == "rename-categories":
                self.assertEqual(set(root[0].attrib), {"id","expectedName","newName"})
            else:
                self.assertEqual(root.find("relations").get("operation"), op)
        for op in ("set-parent-reference","merge-periodicals"):
            with self.assertRaises(BridgeError):
                build_relation_proposal(op, RID, RID, 20)
            with self.assertRaises(BridgeError):
                build_relation_proposal(op, RID, str(uuid.uuid4()), 101)

    def test_all_sdk_types_existing_only(self):
        self.assertEqual(len(IMPORT_REFERENCE_TYPES | ATTACHMENT_ONLY_TYPES), 35)
        for name in IMPORT_REFERENCE_TYPES | ATTACHMENT_ONLY_TYPES:
            proposal = build_import_record_proposal(reference_type=name, existing_id=RID, pdf_path="test.pdf",
                                                     pdf_sha256="a" * 64, metadata_only=False)
            self.assertEqual(ET.fromstring(proposal).find("record").get("existingId"), RID)
            if name in ATTACHMENT_ONLY_TYPES:
                with self.assertRaises(BridgeError):
                    build_import_record_proposal(reference_type=name, fields={"Title": "New"}, metadata_only=True)

    def test_drift_without_reference_edits_is_explained(self):
        node = ET.Element("drift", modifiedCount="0", addedCount="0", removedCount="0")
        self.assertIn("nicht bestätigt", _parse_drift(node, {})["explanation"])
        child = ET.SubElement(node, "changedSection", name="CitaviExchangeData", reason="section-order")
        self.assertIn("Reihenfolge", _parse_drift(node, {})["explanation"])
        child.set("reason", "invalid")
        with self.assertRaises(BridgeError):
            _parse_drift(node, {})

    def test_step_status_and_truncation(self):
        statuses = _composite_steps("rename-person:rolled-back,apply-batch:open")
        self.assertEqual(statuses[1], {"index": 1, "operation": "apply-batch", "status": "open"})
        with self.assertRaises(BridgeError):
            _composite_steps("apply-batch:untrusted")
        node = ET.Element("drift", modifiedCount="61", addedCount="0", removedCount="0")
        for _ in range(50):
            ET.SubElement(node, "modifiedRef", id=str(uuid.uuid4()), fields="ModifiedOn", metadataOnly="true")
        data = _parse_drift(node, {})
        self.assertTrue(data["modified_truncated"])
        self.assertEqual((data["modified_shown"], data["modified_omitted"]), (50, 11))
        self.assertFalse(data["metadata_only"])


class ServerTypeChanges(unittest.IsolatedAsyncioTestCase):
    async def test_prepare_schema_and_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            fx = Fixture(Path(folder).resolve(), cloud=True)
            self.addCleanup(fx.close)
            calls = []

            class Writer:
                def prepare_write_plan(self, proposal_xml, name):
                    calls.append(ET.fromstring(proposal_xml))
                    return {"control": {"outcome": "success"}, "data": {}}

            server = create_server(fx.config, toolsets=("core", "write"), write_mode="CloudOriginalWrites",
                                   write_provider=lambda: (Writer(), {"session": fx.config.session}))
            async with Client(server) as client:
                for mode, args in (
                    ("edit-periodicals", {"items": [dict(periodical_id=RID, expected_name="Review", name="REVIEW")]}),
                    ("create-periodical", {"name": "New Review", "pagination": "Annually"}),
                    ("set-person-sex", {"items": [dict(person_id=RID, expected_name="Example, Ada", sex="Female")]}),
                    ("rename-person", {"person_id": RID, "sex": "Unknown"}),
                ):
                    query = await client.call_tool("describe_write_schemas", {"operation": mode})
                    self.assertEqual(query.structured_content["data"]["operation"], mode)
                    result = await client.call_tool("prepare_" + mode.replace("-", "_"), args)
                    self.assertFalse(result.is_error, result.structured_content)
                    self.assertEqual(calls.pop().get("operation"), mode)
                schema = await client.call_tool("describe_write_schemas", {"operation": "change-reference-type"})
                data = schema.structured_content["data"]
                self.assertEqual(data["batch"]["maxItems"], 25)
                self.assertEqual(data["example"], EXAMPLE)
                self.assertIn("Thesis", data["import_reference_types"])
                self.assertIn("Thesis", data["new_reference_types"])
                self.assertIn("NewspaperArticle", data["new_reference_types"])
                self.assertEqual(data["max_field_changes"], 50)
                for name, args in (("prepare_change_reference_type", EXAMPLE),
                                   ("prepare_change_reference_type_batch", {"items": [EXAMPLE]})):
                    result = await client.call_tool(name, args)
                    self.assertFalse(result.is_error, result.structured_content)
            self.assertEqual(len(calls), 2)
            for proposal in calls:
                node = proposal.find("relations/typeChange")
                self.assertEqual(node.get("Authors"), EXAMPLE["authors"][0])
                self.assertEqual(node.get("Editors"), "")
                self.assertNotIn("Collaborators", node.attrib)
