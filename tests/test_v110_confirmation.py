"""Every change waits for the person in the bridge window. These tests cover the adapter's side of that contract."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp import write_transport
from citavi_bridge_mcp.hints import hint_for_code
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.write_proposals import build_import_record_proposal
from citavi_bridge_mcp.write_transport import PlanWriteTransport
from fixtures import Fixture
import test_write_transport as shared


PDF = {"reference_type": "Book", "existing_id": str(uuid.UUID(int=1)), "pdf_path": "example.pdf", "metadata_only": False}


class Confirmation(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = shared.WriteTransportTests.asyncSetUp
    respond = shared.WriteTransportTests._responder

    def decline(self, cmd, **attrs):
        result = self.fixture.response(cmd)
        result.attrib.update({"ok": "false", "errorCode": "user-declined", "mutationAttempted": "false",
                              "failurePhase": "before-mutation", **attrs})
        ET.SubElement(result, "error").text = "Im Brückenfenster nicht bestätigt. Es wurde nichts geändert."
        self.fixture.send(cmd, result)

    def apply(self, answer, **transport):
        """Prepare and apply one plan. The answer decides what the bridge window returns."""
        def responder(cmd):
            answer(cmd) if cmd.get("operation") == "apply-write-plan" else self.respond(cmd)

        self.fixture.start(responder)
        writer = PlanWriteTransport(self.fixture.config, write_mode="CloudTestWrites", now_fn=lambda: self.now)
        proof = self.fixture.config.input_roots[0] / "proof.xml"
        proof.write_bytes(shared._archive_evidence_xml(self.fixture.config, created=self.now - timedelta(hours=1), inspected=self.now))
        plan = writer.prepare_write_plan('<proposal operation="assign-keywords" />')["data"]
        return writer.apply_write_plan(plan["plan_path"], plan["plan_sha256"], str(proof), **transport)

    def orders(self, operation):
        return [x for x in self.fixture.requests if x.get("operation") == operation]

    def test_no_means_nothing_changed_and_no_retry(self):
        with self.assertRaises(BridgeError) as caught:
            self.apply(self.decline)
        error = caught.exception
        self.assertEqual((error.code, error.outcome), ("user-declined", "rejected-before-mutation"))
        self.assertIs(error.details["project_mutated"], False)
        self.assertIs(error.details["safe_to_retry_after_fix"], False)
        self.assertEqual(len(self.orders("apply-write-plan")), 1)
        hint = hint_for_code("user-declined")
        self.assertLessEqual(len(hint), 512)
        self.assertIn("nicht von selbst", hint)

    def test_a_no_after_the_first_change_is_not_believed(self):
        for attrs in ({"mutationAttempted": "true"}, {"failurePhase": "after-mutation"}, {"state": "plan-failed-or-unknown"}):
            with self.subTest(attrs=attrs):
                with self.assertRaises(BridgeError) as caught:
                    self.apply(lambda cmd: self.decline(cmd, **attrs))
                self.assertEqual(caught.exception.outcome, "failed-or-unknown")
                self.assertNotEqual(caught.exception.code, "user-declined")
            self.fixture.close()
            self.fixture.stop.clear()

    def test_yes_is_reported_and_unknown_answers_are_not(self):
        for value, expected in (("user", "user"), ("batch", "batch"), ("<b>", None)):
            def answer(cmd, value=value):
                with patch.object(self.fixture, "send", lambda c, r, send=self.fixture.send: (r.set("confirmation", value), send(c, r))):
                    self.respond(cmd)
            with self.subTest(value=value):
                self.assertEqual(self.apply(answer)["control"].get("confirmation"), expected)
            self.fixture.close()
            self.fixture.stop.clear()

    def test_only_orders_with_a_question_name_the_thinking_time(self):
        self.apply(self.respond)
        self.assertEqual([x.get("decisionSeconds") for x in self.orders("apply-write-plan")], ["120"])
        self.assertEqual([x.get("decisionSeconds") for x in self.orders("prepare-write-plan")], [None])

    def test_reading_time_counts_once_the_bridge_has_the_order(self):
        def slow(cmd):
            time.sleep(2)
            self.respond(cmd)

        with patch.object(PlanWriteTransport, "_estimate_apply_timeout", return_value=1), \
             patch.object(write_transport, "DECISION_SECONDS", 10):
            self.fixture.config = replace(self.fixture.config, timeout_seconds=1)
            self.assertEqual(self.apply(slow)["control"]["outcome"], "success")

    def test_an_unclaimed_order_gets_no_extra_time(self):
        writer = PlanWriteTransport(replace(self.fixture.config, timeout_seconds=1), write_mode="CloudTestWrites")
        start = time.monotonic()
        with self.assertRaises(BridgeError) as caught:
            writer._execute_write_op("apply-write-plan", {}, (), decision_seconds=10)
        self.assertEqual(caught.exception.outcome, "cancelled-before-claim")
        self.assertLess(time.monotonic() - start, 5)

    def test_following_imports_travel_with_the_first_plan(self):
        following = tuple(build_import_record_proposal(reference_type="Book", fields={"Title": f"Titel & <{n}>\r\n"}) for n in range(2))
        self.apply(self.respond, _following_imports=following)
        order, = self.orders("apply-write-plan")
        batch, = order.findall("importBatch")
        self.assertEqual([ET.tostring(x) for x in batch], [ET.tostring(ET.fromstring(x)) for x in following])

    def test_undone_import_names_what_stays(self):
        first, second = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
        read = write_transport._remaining_import_details
        self.assertEqual(read(ET.Element("result")), {})
        found = read(ET.Element("result", remainingImportedEntities=f"Persons:{first},Publishers:{second}"))
        self.assertEqual(found["remaining_imported_entities"], [{"section": "Persons", "id": first}, {"section": "Publishers", "id": second}])
        self.assertIn("bleiben im Projekt", found["remaining_imported_entities_note"])


class ImportBatch(unittest.IsolatedAsyncioTestCase):
    async def run_batch(self, count, decline_at=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        fx = Fixture(Path(folder.name).resolve(), cloud=True)
        self.applied = []
        self.proposals = []

        class Writer:
            def prepare_write_plan(inner, proposal_xml, name):
                self.proposals.append(proposal_xml)
                return {"control": {"outcome": "success"}, "data": {"plan_path": name, "plan_sha256": "a" * 64}}

            def apply_write_plan(inner, plan_path, expected_plan_sha256, archive_evidence_path=None, *, _following_imports=()):
                self.applied.append(_following_imports)
                if len(self.applied) - 1 == decline_at:
                    return {"control": {"outcome": "rejected-before-mutation", "code": "user-declined", "project_mutated": False}, "data": {}}
                return {"control": {"outcome": "success"}, "data": {"created_reference_ids": []}}

            def save_project(inner, plan_sha256, archive_evidence_path=None):
                return {"control": {"outcome": "success"}, "data": {"saved": True}}

        server = create_server(fx.config, toolsets=("core", "write"), write_mode="CloudOriginalWrites",
                               write_provider=lambda: (Writer(), {"session": fx.config.session}))
        async with Client(server) as client:
            items = [{**PDF, "pdf_sha256": f"{n:064x}"} for n in range(count)]
            reply = await client.call_tool("run_pdf_import_batch", {"items": items})
            self.assertIsNotNone(reply.structured_content, reply)
            return reply.structured_content

    async def test_the_first_plan_announces_all_others(self):
        reply = await self.run_batch(3)
        self.assertEqual(reply["data"]["succeeded_count"], 3)
        self.assertEqual(self.applied, [tuple(self.proposals[1:]), (), ()])

    async def test_a_single_import_announces_nothing(self):
        await self.run_batch(1)
        self.assertEqual(self.applied, [()])

    async def test_no_stops_the_batch_without_a_retry(self):
        reply = await self.run_batch(3, decline_at=0)
        self.assertEqual(reply["control"]["code"], "user-declined")
        self.assertEqual(reply["control"]["outcome"], "rejected-before-mutation")
        self.assertIs(reply["control"]["project_mutated"], False)
        self.assertIs(reply["control"]["safe_to_retry_after_fix"], False)
        self.assertEqual((len(self.applied), reply["data"]["succeeded_count"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
