"""make_change plans, applies and saves in one call. It must never hide what has already happened in Citavi."""
import asyncio
import base64
from pathlib import Path
import re
import tempfile
import time
import unittest
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.changes import UNDO, previous_values, undo_call
from citavi_bridge_mcp.hints import CONTROL_HINTS, EXTENDED_CONTROL_HINTS
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import FOLDED_TOOLS, create_server
from citavi_bridge_mcp.tools import write_guidance
from citavi_bridge_mcp.write_transport import ALLOWED_PLAN_OPERATIONS, PlanWriteTransport, hash_dotnet_outer_xml
import setup
from fixtures import Fixture
from test_v110_usability import ROOT
from test_v130_changes import A, B, C, CALLS

EDIT = {"operation": "field_edits", "arguments": CALLS["field_edits"]}
STEPS = ["prepare_write_plan", "apply_write_plan", "save_project"]


class Writer:
    """Answers like PlanWriteTransport. An entry in broken replaces the answer of that step."""

    def __init__(self, session):
        self.session, self.log, self.broken, self.pause = session, [], {}, 0

    def _step(self, tool, data, **control):
        self.log.append(tool)
        time.sleep(self.pause)
        broken = self.broken.get(tool)
        if isinstance(broken, Exception):
            raise broken
        if broken and "raw" in broken:
            return broken["raw"]
        control, data = {"outcome": "success", "session": self.session, **control}, {**data}
        for part, target in ((broken or {}).get("control", {}), control), ((broken or {}).get("data", {}), data):
            target.update(part)
        return {"control": control, "data": data}

    def prepare_write_plan(self, proposal_xml, name="write-plan"):
        self.proposal = ET.fromstring(proposal_xml)
        return self._step("prepare_write_plan", {
            "plan_path": "C:/plan.xml", "plan_sha256": "a" * 64, "operation": ET.fromstring(proposal_xml).get("operation"),
            "sdk_save_during_apply": False, "field_changes": [{"reference_id": A, "field": "Year", "before": "2019"}],
            "catalogue_changes": [], "periodical_assignments": [], "type_changes": []})

    def apply_write_plan(self, plan_path, expected_plan_sha256, archive_evidence_path=None):
        assert (plan_path, expected_plan_sha256) == ("C:/plan.xml", "a" * 64)
        return self._step("apply_write_plan", {
            "plan_sha256": "a" * 64, "native_request_id": "b" * 32, "plan_journal": "C:/journal.xml", "created_reference_ids": [],
            "created_person_id": B, "verification_scope": "full", "verification_warnings": [], "saved": False,
            "undo": undo_call(self.proposal.get("operation"), "b" * 32, self.session)}, applied=True)

    def save_project(self, plan_sha256, archive_evidence_path=None):
        assert plan_sha256 == "a" * 64
        return self._step("save_project", {"plan_sha256": plan_sha256, "saved": True}, saved=True)


class MakeChange(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fixture.close)
        self.fixture.start(self.answer)  # The index asks for a snapshot after a save.
        self.session = self.fixture.config.session
        self.writer = Writer(self.session)
        self.live = [True, "CloudOriginalWrites"]
        self.server = create_server(self.fixture.config, toolsets="write", write_mode="CloudOriginalWrites",
                                    write_provider=lambda: (self.writer, {"session": self.session}),
                                    write_state_getter=lambda: tuple(self.live))

    def answer(self, command):
        if command.get("operation") == "status":
            self.writer.log.append("status")
        self.fixture.normal(command)

    async def change(self, **call):
        async with Client(self.server) as client:
            reply = await client.call_tool("make_change", call or EDIT)
        return reply.is_error, reply.structured_content["control"], reply.structured_content["data"]

    async def test_one_call_plans_applies_and_saves(self):
        error, control, data = await self.change()
        self.assertFalse(error, control)
        self.assertEqual(self.writer.log, STEPS)
        self.assertEqual((control["outcome"], control["applied"], control["saved"]), ("success", True, True))
        self.assertEqual(data, {
            "operation": "apply-batch", "plan_sha256": "a" * 64, "native_request_id": "b" * 32, "created_person_id": B,
            "field_changes": [{"reference_id": A, "field": "Year", "before": "2019"}], "saved": True, "index_refreshed": True,
            "undo": {"operation": "undo", "arguments": {
                "undo_operation": "undo", "undo_request_id": "b" * 32, "original_session_token": self.session}}})

    async def test_every_operation_runs_in_one_call(self):
        """A question before a change is an option in the bridge window, never the default."""
        self.assertEqual(set(CALLS), set(FOLDED_TOOLS))
        additive = {"import_record", "import_bibtex", "import_csl_json", "attach_epub", "create_knowledge_item", "add_pdf_highlight",
                    "add_task", "add_reference_link", "undo"}
        async with Client(self.server) as client:
            for operation, arguments in CALLS.items():
                with self.subTest(operation=operation):
                    self.writer.log.clear()
                    reply = await client.call_tool("make_change", {"operation": operation, "arguments": arguments})
                    control, data = reply.structured_content["control"], reply.structured_content["data"]
                    self.assertFalse(reply.is_error, control)
                    self.assertEqual((self.writer.log, control["saved"]), (STEPS, True))
                    self.assertEqual("undo" in data, operation not in additive)
                    if "undo" in data:  # The hint is a call that works as it stands.
                        undone = await client.call_tool("make_change", data["undo"])
                        self.assertFalse(undone.is_error, undone.structured_content)
                        # Without the session the bridge would look for the journal in the one that is open by then.
                        self.assertEqual(self.writer.proposal.attrib, {
                            "operation": data["undo"]["arguments"]["undo_operation"], "undoRequestId": "b" * 32,
                            "originalSessionToken": self.session})

    async def test_large_changes_run_without_a_question_as_well(self):
        type_step = {"operation": "change-reference-type", "items": CALLS["change_reference_type_batch"]["items"]}
        merge_step = {"operation": "merge-persons", **CALLS["merge_persons"]}
        edit_step = CALLS["composite_plan"]["steps"][0]
        for call in (
                {"operation": "composite-plan", "arguments": {"steps": [edit_step, type_step]}},
                {"operation": "prepare_composite_plan", "arguments": {"steps": [merge_step]}},
                {"operation": "composite_plan", "arguments": {"steps": [{"operation": "import-record", **CALLS["import_record"]}]}},
                {"operation": "import_record", "arguments": {"reference_type": "Book", "fields": {"Title": "Werk"}, "pdf_path": "werk.pdf",
                                                             "pdf_sha256": "e" * 64}},
                {"operation": "import_record", "arguments": {**CALLS["import_record"], "allow_new_despite": [A], "allow_new_reason": "Neuauflage"}},
                {"operation": "merge-persons", "arguments": {**CALLS["merge_persons"], "delete_empty_source": True}}):
            with self.subTest(call=call):
                self.writer.log.clear()
                error, control, _ = await self.change(**call)
                self.assertFalse(error, control)
                self.assertEqual((self.writer.log, control["saved"]), (STEPS, True))

    async def test_deleting_an_attachment_stays_a_step_of_its_own(self):
        for call, code in (({"operation": "remove_attachment", "arguments": {}}, "unknown-write-operation"),
                           ({"operation": "write_plan", "arguments": {"proposal_xml": '<proposal operation="remove-attachment" />'}},
                            "attachment-removal-has-its-own-tool"),
                           ({"operation": "composite_plan", "arguments": {"steps": [{"operation": "remove-attachment"}]}},
                            "operation-not-allowed-in-composite-plan")):
            error, control, _ = await self.change(**call)
            self.assertEqual((error, control["code"]), (True, code))
        self.assertEqual(self.writer.log, [])

    async def test_the_reply_says_what_the_plan_would_have_shown(self):
        types = [{"reference_id": A, "expected_type": "Book", "target_type": "Thesis", "hidden_fields": ["Edition"]}]
        self.writer.broken = {"prepare_write_plan": {"data": {"type_changes": types}}}
        _, _, data = await self.change(operation="change_reference_type", arguments=CALLS["change_reference_type"])
        self.assertEqual(data["type_changes"], types)
        entry = {"operation": "import_bibtex", "arguments": {"bibtex": "@sonderform{x, title={Werk}, year={2024}}"}}
        for broken in ({}, {"apply_write_plan": {"control": {"outcome": "rejected-before-mutation", "code": "bridge-rejected"}}}):
            self.writer.broken = broken
            _, _, data = await self.change(**entry)
            self.assertIn("@sonderform", str(data["import_warnings"]))

    async def test_a_plan_that_saves_while_it_is_applied_runs_too(self):
        """Citavi uploads an attachment to the cloud while the plan is applied. Then nobody may say that nothing was saved."""
        upload = {"prepare_write_plan": {"data": {"sdk_save_during_apply": True}}}
        refused = {"control": {"outcome": "rejected-before-mutation", "code": "bridge-rejected"}}
        for broken in (RuntimeError(), {"raw": None}):  # Nothing is known, but an upload may have happened.
            self.writer.broken = {**upload, "apply_write_plan": broken}
            _, control, data = await self.change()
            self.assertEqual((control["code"], data["sdk_save_during_apply"]), ("write-step-error", True))
        self.writer.log.clear()
        self.writer.broken = upload
        error, control, data = await self.change()
        self.assertEqual((error, control["saved"], self.writer.log), (False, True, STEPS))
        for broken in ({"apply_write_plan": {"data": {"verification_scope": "unverified"}}}, {"save_project": refused}):
            for prepared, saved in ((upload, None), ({}, False)):
                with self.subTest(broken=broken, saved=saved):
                    self.writer.broken = {**prepared, **broken}
                    error, control, data = await self.change()
                    self.assertEqual((error, control["code"]), (True, "change-applied-not-saved"))
                    self.assertIs(control["saved"], saved)
                    self.assertEqual(data.get("sdk_save_during_apply"), True if prepared else None)

    async def test_a_wrong_call_reaches_nothing(self):
        for call, code in (({"operation": "nope", "arguments": {}}, "unknown-write-operation"),
                           ({"operation": "remove_attachment", "arguments": {}}, "unknown-write-operation"),
                           ({"operation": "field_edits", "arguments": {}}, "missing-tool-arguments"),
                           ({"operation": "composite_plan", "arguments": {"steps": ["x"]}}, "invalid-tool-argument-type"),
                           ({"operation": "create_person", "arguments": {"last_name": ""}}, "invalid-person-name")):
            with self.subTest(code=code):
                error, control, data = await self.change(**call)
                self.assertTrue(error)
                self.assertEqual(control["code"], code)
                if "call" in data:
                    self.assertEqual(data["call"]["tool"], "make_change")
        _, _, data = await self.change(operation="merge_persons", arguments={})
        self.assertEqual(data["call"]["tool"], "make_change")
        self.assertEqual(self.writer.log, [])

    async def test_a_failed_step_ends_the_change_and_says_what_happened(self):
        def failure(outcome, code, **control):
            return {"control": {"outcome": outcome, "code": code, **control}}
        for tool, broken, expected, saved in (
                ("prepare_write_plan", failure("rejected-before-mutation", "bridge-rejected"), "bridge-rejected", None),
                ("apply_write_plan", failure("rejected-before-mutation", "user-declined", safe_to_retry_after_fix=False), "user-declined", None),
                ("apply_write_plan", failure("failed-or-unknown", "response-timeout"), "response-timeout", None),
                ("apply_write_plan", RuntimeError("geheim"), "write-step-error", None),
                ("save_project", failure("rejected-before-mutation", "bridge-rejected"), "change-applied-not-saved", False),
                ("save_project", failure("failed-or-unknown", "response-timeout"), "change-applied-not-saved", None),
                ("save_project", {"data": {"saved": False}}, "change-applied-not-saved", None),
                ("save_project", RuntimeError("geheim"), "change-applied-not-saved", None),
                # Broken answers. Nothing is known about the step itself, but what came before it is.
                ("prepare_write_plan", {"raw": {"control": {}, "data": {}}}, "write-step-error", None),
                ("apply_write_plan", {"raw": {"control": {"outcome": "success"}, "data": None}}, "write-step-error", None),
                ("apply_write_plan", {"raw": {"control": {"outcome": None}, "data": {}}}, "write-step-error", None),
                ("save_project", {"raw": {"control": {"outcome": None}, "data": {}}}, "change-applied-not-saved", None),
                ("save_project", {"raw": {"control": {"outcome": "success"}, "data": None}}, "change-applied-not-saved", None),
                ("save_project", {"raw": None}, "change-applied-not-saved", None)):
            with self.subTest(tool=tool, code=expected, broken=broken):
                self.writer.log.clear()
                self.writer.broken = {tool: broken}
                error, control, data = await self.change()
                self.assertTrue(error)
                self.assertEqual(control["code"], expected)
                # One attempt per step, none after the failure.
                self.assertEqual(self.writer.log, STEPS[:STEPS.index(tool) + 1])
                self.assertNotIn("geheim", str((control, data)))
                if tool == "apply_write_plan":
                    self.assertEqual((data["failed_step"], data["plan_sha256"]), ("apply_write_plan", "a" * 64))
                    self.assertNotIn("saved", control)
                if tool == "save_project":
                    self.assertEqual((control["outcome"], control["applied"], control["project_mutated"], control["safe_to_retry_after_fix"]),
                                     ("failed-or-unknown", True, True, False))
                    self.assertIs(control["saved"], saved)
                    self.assertEqual(data["plan_sha256"], "a" * 64)
                    self.assertIn("bridge_status", control["hint"])
                    self.assertIn("undo", data)

    async def test_a_missing_archive_does_not_lead_in_circles(self):
        # The words come from the bridge.
        source = (ROOT / "bridge" / "CitaviBridge.cs.in").read_text(encoding="utf-8-sig")
        for message, archive in (("Gepruefter passender Archivbeleg fehlt.", True),
                                 ("Archiv/Pruefbeleg zukuenftig oder nicht juenger als 24 Stunden.", True),
                                 ("Plan-Ausgangsstand ist veraltet; kein Auftrag versandt.", False)):
            with self.subTest(message=message):
                self.assertIn(message, source)
                self.writer.log.clear()
                self.writer.broken = {"apply_write_plan": {
                    "control": {"outcome": "rejected-before-mutation", "code": "bridge-rejected-before-mutation", "applied": False},
                    "data": {"bridge_error": message}}}
                _, control, data = await self.change()
                self.assertEqual((control["outcome"], self.writer.log), ("rejected-before-mutation", ["prepare_write_plan", "apply_write_plan"]))
                self.assertEqual((data["plan_path"], data["plan_sha256"]), ("C:/plan.xml", "a" * 64))
                self.assertEqual("next_step" in data, archive)
                if archive:
                    steps = [data["next_step"].index(step) for step in
                             ("create_archive", "verify_archive_evidence mit snapshot_or_plan_path=plan_path", "apply_write_plan mit plan_path",
                              "archive_evidence_path", "save_project")]
                    self.assertEqual(steps, sorted(steps))
                    self.assertIn("make_change nicht wiederholen", data["next_step"])

    async def test_an_unproven_result_is_not_saved(self):
        for broken in ({"verification_scope": "unverified"}, {"verification_scope": "unknown"}, {"verification_warnings": ["Prüfen"]}):
            with self.subTest(broken=broken):
                self.writer.log.clear()
                self.writer.broken = {"apply_write_plan": {"data": broken}}
                error, control, data = await self.change()
                self.assertEqual((error, control["code"], control["saved"]), (True, "change-applied-not-saved", False))
                self.assertEqual(self.writer.log, STEPS[:2])
                self.assertEqual(data["verification_warnings"], broken.get("verification_warnings", []))

    async def test_a_new_session_or_mode_stops_the_chain(self):
        class Moves(Writer):
            def _step(inner, tool, *args, **kwargs):
                reply = Writer._step(inner, tool, *args, **kwargs)
                if tool == self.last:
                    self.moved()
                return reply
        self.writer = Moves(self.session)
        for self.last in STEPS[:2]:
            for name in ("session", "live"):
                with self.subTest(changes=name, after=self.last):
                    self.writer.log.clear()
                    before = getattr(self, name)
                    self.moved = lambda: setattr(self, name, "f" * 32 if name == "session" else [True, "CloudTestWrites"])
                    error, control, data = await self.change()
                    setattr(self, name, before)
                    self.assertTrue(error)
                    if self.last == "apply_write_plan":
                        self.assertEqual((control["code"], control["applied"], control["saved"]), ("change-applied-not-saved", True, False))
                        control = data["save_project"]["control"]
                    self.assertEqual(control["code"], "batch-session-or-binding-changed")
                    self.assertEqual(self.writer.log, STEPS[:STEPS.index(self.last) + 1])

    async def test_the_reply_says_that_the_session_is_new(self):
        new = {"session_changed": True, "previous_session": "e" * 32}
        for broken in ({}, {"apply_write_plan": RuntimeError()}, {"save_project": RuntimeError()},
                       {"apply_write_plan": {"data": {"verification_scope": "unknown"}}}):
            with self.subTest(broken=broken):
                self.writer.broken = {"prepare_write_plan": {"control": new}, **broken}
                _, control, _ = await self.change()
                self.assertLessEqual(new.items(), control.items())

    async def test_nothing_comes_between_the_steps(self):
        self.writer.pause = 0.02
        async with Client(self.server) as client:
            replies = await asyncio.gather(
                client.call_tool("make_change", EDIT), client.call_tool("prepare_change", EDIT), client.call_tool("bridge_status", {}),
                client.call_tool("make_change", EDIT), client.call_tool("prepare_field_edits", CALLS["field_edits"]),
                client.call_tool("bridge_status", {}), client.call_tool("make_change", EDIT))
        self.assertFalse([reply for reply in replies if reply.is_error])
        order = " ".join(self.writer.log)
        self.assertEqual(order.count(" ".join(STEPS)), 3)
        self.assertEqual(sorted(self.writer.log), sorted(STEPS * 3 + ["prepare_write_plan", "status"] * 2))

    async def test_a_cancelled_call_starts_no_further_step(self):
        self.writer.pause = 0.2
        task = asyncio.create_task(self.server.call_tool("make_change", EDIT))
        while not self.writer.log:
            await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)
        self.assertEqual(self.writer.log, STEPS[:1])
        self.writer.pause = 0
        error, control, _ = await self.change()  # The lock is free again.
        self.assertFalse(error, control)

    async def test_the_tool_is_marked_as_changing_and_says_how(self):
        async with Client(self.server) as client:
            tool = next(tool for tool in (await client.list_tools()).tools if tool.name == "make_change")
        self.assertTrue(tool.annotations.destructive_hint)
        self.assertFalse(tool.annotations.read_only_hint)
        for words in ("kurz sagen, was sich ändert", "nicht auf eine Antwort warten", "im Brückenfenster", "data.undo", "data.import_warnings"):
            self.assertIn(words, tool.description)

    async def test_nothing_asks_the_person_to_approve_a_plan_first(self):
        async with Client(self.server) as client:
            texts = [tool.description for tool in (await client.list_tools()).tools]
            for operation in FOLDED_TOOLS:
                texts.append(str((await client.call_tool("describe_write_schemas", {"operation": operation})).structured_content))
        guidance = [write_guidance({"bridge_writes_enabled": True, "write_selected": selected}, False)["next_step"] for selected in (True, False)]
        for text in guidance:
            self.assertIn("make_change", text)
        texts += [self.server.instructions, *guidance, setup._WRITE_STEPS, setup.QUICK_GUIDE, *CONTROL_HINTS.values(), *EXTENDED_CONTROL_HINTS.values()]
        # What is new in a version tells the history as it was.
        guides = [path for path in (ROOT / "README.md", ROOT / ".github" / "README.md", ROOT / "PORTABLE.md", *(ROOT / "docs").glob("*.md"))
                  if path.name not in ("HISTORIE.md", "TESTSTAND.md")]
        self.assertGreater(len(guides), 5)
        texts += [path.read_text(encoding="utf-8") for path in guides]
        for hint in (*CONTROL_HINTS.values(), *EXTENDED_CONTROL_HINTS.values()):
            self.assertNotRegex(hint, "prepare_change mit ")
        for text in texts:
            self.assertNotRegex(text, r"(?i)einfache (Ä|Ae)nderung|sichtpr(ü|ue)fung|menschliche|plan (der|dem) (person|nutzer) zeigen|"
                                      r"vor dem anwenden|vor der anwendung|plan vor apply|prüfe den plan|vorschau (kontrollieren|prüfen)")


class ThroughTheTransport(unittest.IsolatedAsyncioTestCase):
    async def through(self, plan, *calls, upload="false", applied=None, saved=None):
        """Runs the calls against a bridge that answers with this plan. applied and saved change its answer to that step."""
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp).resolve(), cloud=True)
            self.addCleanup(fixture.close)
            fixture.manifest.set("planProtocol", "1")
            fixture.manifest.set("cloudMode", "CloudTestWrites")
            fixture.write_manifest()
            self.seen = seen = []

            def respond(command):
                operation, number = command.get("operation"), command.attrib["requestId"]
                reply = fixture.response(command)
                if operation == "prepare-write-plan":
                    text = (f'<writePlan schema="1" version="10.1-rc15" projectKey="{fixture.config.project_key}" '
                            f'projectPath="{fixture.config.project_path}" sdkSaveDuringApply="{upload}">'
                            f'{plan.replace("<command ", f"""<command requestId="{uuid.uuid4().hex}" """, 1)}</writePlan>').encode()
                    target = fixture.session / f"{number}.write-plan.xml"
                    target.write_bytes(text)
                    reply.attrib.update(planFile=str(target), planSha256=hash_dotnet_outer_xml(text), state="plan-prepared-no-project-mutation")
                elif operation == "apply-write-plan":
                    reply.attrib.update(planSha256=command.get("planSha256"), state="plan-target-verified-save-required", saveRequired="true",
                                        diffVerified="true", highlightDiffVerified="true", nativeRequestId="c" * 32)
                    reply.attrib.update(applied or {})
                elif operation == "save":
                    reply.attrib.update(saved="true", verification="cloud-sdk", remoteVerified="false")
                    reply.attrib.update(saved or {})
                else:
                    return fixture.normal(command)
                seen.append(operation)
                fixture.send(command, reply)

            fixture.start(respond)
            self.session = fixture.config.session
            self.writer = PlanWriteTransport(fixture.config, write_mode="CloudTestWrites")
            async with Client(create_server(fixture.config, toolsets="write", write_mode="CloudTestWrites",
                                            write_provider=lambda: (self.writer, {"session": self.session}))) as client:
                replies = [(await client.call_tool(tool, call)).structured_content for tool, call in calls]
                if replies[0]["data"].get("plan_path"):
                    self.single = self.writer.apply_write_plan(replies[0]["data"]["plan_path"], replies[0]["data"]["plan_sha256"])
                return replies

    async def test_the_reply_names_the_values_the_plan_replaced(self):
        odd = base64.b64encode("alt\x01".encode("utf-16-le")).decode()
        values = (f'<change id="{A}" field="Title"><expected>Älter &amp; gut</expected><value>Neu</value></change>'
                  f'<change id="{A}" field="Notes"><expected encoding="base64-utf16le">{odd}</expected><value /></change>'
                  f'<change id="{B}" field="Abstract"><expected>{"x" * 900}</expected><value>kurz</value></change>'
                  f'<change id="{B}" field="Year"><expected /><value>2024</value></change>')
        planned, reply = await self.through(f'<command operation="apply-batch">{values}</command>', ("prepare_change", EDIT), ("make_change", EDIT))
        self.assertEqual(reply["control"]["outcome"], "success", reply)
        self.assertEqual(self.seen, ["prepare-write-plan", "prepare-write-plan", "apply-write-plan", "save", "apply-write-plan"])
        data = reply["data"]
        self.assertEqual(data["field_changes"], [
            {"reference_id": A, "field": "Title", "before": "Älter & gut"}, {"reference_id": A, "field": "Notes", "before": "alt\x01"},
            {"reference_id": B, "field": "Abstract", "before": "x" * 300 + "…"}, {"reference_id": B, "field": "Year", "before": ""}])
        self.assertEqual(planned["data"]["field_changes"], data["field_changes"])
        self.assertEqual(data["undo"], {"operation": "undo", "arguments": {
            "undo_operation": "undo", "undo_request_id": "c" * 32, "original_session_token": self.session}})
        self.assertEqual(self.single["data"]["undo"], data["undo"])  # The single steps name it as well.
        self.assertNotIn("planJournal", data)

    async def test_the_reply_names_the_titles_a_merge_or_an_assignment_touched(self):
        many = [f"00000000-0000-0000-0000-0000000001{n:02}" for n in range(30)]

        def plan(operation, element, before, after, more=""):
            return (f'<command operation="{operation}"><{element} operation="{operation}"{more}><before><state>{before}</state></before>'
                    f'<after><state>{after}</state></after></{element}></command>')
        people = f'<persons><person id="{A}" FirstName="E." LastName="Muster" /><person id="{B}" FirstName="Eva" LastName="Muster" /></persons>'
        titles = "".join(f'<reference id="{item}" title="Werk" Authors="{{0}}" />' for item in many)
        journals = f'<periodicals><periodical id="{A}" name="ZSR alt" issn="" /><periodical id="{B}" name="ZSR" issn="" /></periodicals>'
        one = '<references><reference id="' + C + '" title="Aufsatz" periodicalId="{0}" /></references>'
        # A work with a contribution: the plan lists both titles and changes one of them.
        edited = f'<references><reference id="{many[0]}" title="Beitrag" Editors="" /><reference id="{C}" title="Sammelband" Editors="{{0}}" /></references>'
        moved = f'<references><reference id="{C}" title="Beitrag" parentReferenceId="{{0}}" /></references>'
        works = f'<parents><parent id="{A}" title="Altes Werk" /><parent id="{B}" title="Neues Werk" /></parents>'
        for operation, call, text, expected in (
                ("replace-reference-persons", "replace_reference_persons", plan(
                    "replace-reference-persons", "personPlan", people + edited.format(A), people + edited.format(B), f' referenceId="{C}" role="Editors"'),
                 {"affected_count": 2, "reference_ids": [many[0], C], "before": [
                     {"id": A, "name": "Muster, E."}, {"id": B, "name": "Muster, Eva"}, {"id": C, "name": "Sammelband", "Editors": A}]}),
                ("set-parent-reference", "set_parent_reference", plan(
                    "set-parent-reference", "relationPlan", moved.format(A) + works, moved.format(B) + works, f' referenceId="{C}"'),
                 {"affected_count": 1, "reference_ids": [C], "before": [
                     {"id": A, "name": "Altes Werk"}, {"id": B, "name": "Neues Werk"},
                     {"id": C, "name": "Beitrag", "parentReferenceId": A}]}),
                ("create-person", "create_person", plan("create-person", "personPlan", "", ""), None),
                ("merge-persons", "merge_persons", plan(
                    "merge-persons", "personPlan",
                    f'{people}<references>{titles.format(A)}</references><series><series id="{C}" Editors="{A}" /></series>',
                    f'{people}<references>{titles.format(B)}</references><series><series id="{C}" Editors="{B}" /></series>'),
                 {"affected_count": 30, "reference_ids": many[:25], "series_title_ids": [C],
                  "before": [{"id": A, "name": "Muster, E."}, {"id": B, "name": "Muster, Eva"}]}),
                ("rename-person", "rename_person", plan(
                    "rename-person", "personPlan", f'<persons><person id="{A}" FirstName="E." LastName="Muster" /></persons><references />',
                    f'<persons><person id="{A}" FirstName="Eva" LastName="Muster" /></persons><references />'),
                 {"affected_count": 0, "reference_ids": [], "before": [{"id": A, "name": "Muster, E.", "FirstName": "E."}]}),
                ("merge-periodicals", "merge_periodicals", plan(
                    "merge-periodicals", "relationPlan", journals + one.format(A), journals + one.format(B)),
                 {"affected_count": 1, "reference_ids": [C], "before": [
                     {"id": A, "name": "ZSR alt"}, {"id": B, "name": "ZSR"}, {"id": C, "name": "Aufsatz", "periodicalId": A}]})):
            with self.subTest(operation=operation):
                reply, = await self.through(text, ("make_change", {"operation": call, "arguments": CALLS[call]}))
                self.assertEqual((reply["control"]["outcome"], reply["control"]["saved"]), ("success", True))
                self.assertEqual(reply["data"].get("catalogue_changes"), [{"operation": operation, **expected}] if expected else None)

    async def test_an_upload_and_an_incomplete_check_through_the_transport(self):
        """An attachment is uploaded while the plan is applied, a citation style may be missing in the export."""
        record = ('<command operation="import-record" />', {"operation": "import_record", "arguments": {
            "reference_type": "Book", "existing_id": A, "pdf_path": "werk.pdf", "pdf_sha256": "e" * 64}})
        style = ('<command operation="set-citation-style" />', {"operation": "set_citation_style", "arguments": CALLS["set_citation_style"]})
        applied = ["prepare-write-plan", "apply-write-plan"]
        for (plan, call), options, saved, seen in (
                (record, {"upload": "true"}, True, [*applied, "save"]),
                (record, {"upload": "true", "applied": {"diffVerified": "false"}}, None, applied),
                (record, {"upload": "true", "saved": {"saved": "false"}}, None, [*applied, "save"]),
                (style, {}, True, [*applied, "save"]),
                (style, {"applied": {"diffVerified": "false"}}, False, applied)):
            with self.subTest(call=call["operation"], options=options):
                reply, = await self.through(plan, ("make_change", call), **options)
                control = reply["control"]
                self.assertIs(control["saved"], saved, reply)
                self.assertEqual((control["outcome"], control.get("code")),
                                 ("success", None) if saved else ("failed-or-unknown", "change-applied-not-saved"))
                self.assertEqual(self.seen, seen)
                self.assertEqual(reply["data"].get("sdk_save_during_apply"), True if "upload" in options else None)

    async def test_the_status_names_a_plan_that_is_not_saved(self):
        """After a lost reply only the status can say which plan save_project has to save."""
        for attributes, expected in (({"savePending": "true", "savePendingPlan": "d" * 64}, "d" * 64),
                                     ({"savePending": "true", "savePendingPlan": "geheim"}, None),
                                     ({"savePending": "true", "savePendingPlan": ""}, None), ({"savePending": "true"}, None),
                                     ({"savePending": "false", "savePendingPlan": "d" * 64}, None)):
            with self.subTest(attributes=attributes), tempfile.TemporaryDirectory() as temp:
                fixture = Fixture(Path(temp).resolve(), cloud=True)
                self.addCleanup(fixture.close)

                def respond(command):
                    reply = fixture.response(command)
                    reply.attrib.update(name=fixture.config.project_name, type=fixture.config.project_type, total="1", writes="True",
                                        dirty="False", **attributes)
                    fixture.send(command, reply)

                fixture.start(respond)
                async with Client(create_server(fixture.config, toolsets="write", write_mode="CloudOriginalWrites")) as client:
                    reply = await client.call_tool("bridge_status", {})
                control = reply.structured_content["control"]
                self.assertEqual(control.get("pending_plan_sha256"), expected)
                self.assertNotIn("geheim", str(control))
                self.assertEqual("speichere ihn mit save_project und pending_plan_sha256" in control["next_step"], expected is not None)
                self.assertEqual("save_project nimmt diesen Plan nicht mehr an" in control["next_step"],
                                 expected is None and attributes["savePending"] == "true")


class PreviousValues(unittest.TestCase):
    def test_a_combined_plan_names_the_values_of_all_its_steps(self):
        plan = ET.fromstring(
            '<writePlan><command operation="composite-plan">'
            f'<step operation="apply-batch"><change id="{A}" field="Year"><expected>2019</expected><value>2024</value></change></step>'
            '<step operation="rename-person"/>'
            f'<step operation="apply-batch"><change id="{B}" field="Title"><expected/><value>A &amp; B</value></change></step>'
            '</command></writePlan>')
        self.assertEqual(previous_values(plan), [{"reference_id": A, "field": "Year", "before": "2019"},
                                                 {"reference_id": B, "field": "Title", "before": ""}])


class UndoTable(unittest.TestCase):
    def test_the_bridge_knows_every_operation(self):
        """The bridge writes one kind of journal for a change and for what takes it back. Its source says which."""
        self.assertLessEqual(set(UNDO) | set(UNDO.values()), set(ALLOWED_PLAN_OPERATIONS))
        source = (ROOT / "bridge" / "CitaviBridge.cs.in").read_text(encoding="utf-8")
        catalogue = re.search(r'static bool IsCatalogue\(string op\) \{\s*return ([^;]*);', source).group(1)
        journals = [set(re.findall(r'"([a-z-]+)"', condition.replace("CitaviRelations.IsCatalogue(op)", catalogue)))
                    for condition in re.findall(r'if\((.*?)\)suffix="\.[a-z]+\.xml";', source)]
        self.assertGreaterEqual(len(journals), 6)
        for operation, undo in UNDO.items():
            self.assertEqual([undo in group for group in journals if operation in group], [True], operation)
        # Journals of one kind can belong to changes without a way back. These two places name the ones that have it.
        named = re.search(r'jOp=="undo-organize"\|\|!new\[\]\{([^}]*)\}', source).group(1)
        self.assertEqual({operation for operation, undo in UNDO.items() if undo == "undo-organize"}, set(re.findall(r'"([a-z-]+)"', named)))
        self.assertIn("Nur update-knowledge-item-Journale sind ueber undo-knowledge ruecknehmbar", source)
        self.assertEqual([operation for operation, undo in UNDO.items() if undo == "undo-knowledge"], ["update-knowledge-item"])
        # Persons and relations can always be taken back.
        for undo in ("undo-persons", "undo-relations"):
            group = next(group for group in journals if undo in group)
            self.assertEqual({operation for operation in UNDO if UNDO[operation] == undo}, group - {undo})


if __name__ == "__main__":
    unittest.main()
