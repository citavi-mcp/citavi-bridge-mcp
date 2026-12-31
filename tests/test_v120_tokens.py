"""What the adapter sends costs tokens in every conversation. These tests keep it short without losing content."""
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.server import _slim_reply, _slim_schema, _without_empty, create_server
from fixtures import Fixture
import test_write_transport as shared

SOURCE = Path(__file__).resolve().parents[1] / "src/citavi_bridge_mcp"
TRACE = {"request_id", "attempt_id", "session", "adapter_code", "write_mode", "index_snapshot_sha256",
         "data_freshness", "index_indexed_utc", "index_stale_warning"}
ID = "00000000-0000-0000-0000-0000000000a1"


def size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


class Schemas(unittest.TestCase):
    def test_only_noise_goes(self):
        raw = {"title": "toolArguments", "type": "object", "required": ["title"], "properties": {
            "title": {"title": "Title", "type": "string"},
            "limit": {"title": "Limit", "type": "integer", "default": 0},
            "note": {"title": "Note", "anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            "ids": {"title": "Ids", "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}], "default": None},
            "either": {"anyOf": [{"type": "string"}, {"type": "boolean"}, {"type": "null"}], "default": None},
            "nullable": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}
        self.assertEqual(_slim_schema(raw), {"type": "object", "required": ["title"], "properties": {
            "title": {"type": "string"},
            "limit": {"type": "integer", "default": 0},
            "note": {"type": "string"},
            "ids": {"items": {"type": "string"}, "type": "array"},
            "either": {"anyOf": [{"type": "string"}, {"type": "boolean"}, {"type": "null"}], "default": None},
            "nullable": {"anyOf": [{"type": "string"}, {"type": "null"}]}}})


class Replies(unittest.TestCase):
    def reply(self, name, control, data, reading=True):
        reply = {"structuredContent": {"control": control, "data": data}, "content": []}
        _slim_reply(name, reply, reading)
        return reply

    def test_empty_fields_of_records_go_and_everything_else_stays(self):
        data = {"references": [{"id": ID, "place": "", "notes": None, "tags": [], "pages": 0, "open": False, "names": ["", "x"]}],
                "warnings": [], "value": "", "summary": {"found": 0, "note": ""}}
        self.assertEqual(_without_empty(data, False), {
            "references": [{"id": ID, "pages": 0, "open": False, "names": ["", "x"]}],
            "warnings": [], "value": "", "summary": {"found": 0, "note": ""}})
        self.assertEqual(_without_empty({"id": ID, "place": ""}, True), {"id": ID})

    def test_trace_values_stay_where_they_are_needed(self):
        control = {"outcome": "success", "total": 3, **dict.fromkeys(TRACE, "x")}
        self.assertEqual(self.reply("get_field", control, {})["structuredContent"]["control"], {"outcome": "success", "total": 3})
        # An undo can need the session and the request number of a change.
        written = self.reply("apply_write_plan", control, {"before": ""}, reading=False)["structuredContent"]
        self.assertEqual(set(control) - set(written["control"]), {"attempt_id", "adapter_code"})
        self.assertEqual(written["data"], {"before": ""})
        moved = self.reply("get_field", {**control, "session_changed": True}, {})["structuredContent"]["control"]
        self.assertEqual(moved["session"], "x")

    def test_a_value_is_said_once(self):
        detail = {"id": ID, "title": "Werk", "place": "Bern", "volume": "1", "abstract": "Lang", "doi": "", "fields": {
            "Title": "Werk", "PlaceOfPublication": "Bern", "Abstract": "Lang", "Volume": "1", "CustomField1": "1", "DOI": "10.1/x", "PeriodicalID": ID}}
        data = self.reply("get_reference_detail", {"outcome": "success"}, detail)["structuredContent"]["data"]
        # The same value under another name is different information, and so is a value the index normalised.
        self.assertEqual(data["fields"], {"CustomField1": "1", "DOI": "10.1/x", "PeriodicalID": ID})
        self.assertEqual((data["title"], data["abstract"]), ("Werk", "Lang"))
        rows = [{"id": ID, "doc_type": "reference", "reference_id": ID, "title": "Werk", "snippet": "Werk", "score": 0.5},
                {"id": "k", "doc_type": "knowledge_item", "reference_id": ID, "title": "Kern", "snippet": "Text", "score": 0.4}]
        data = self.reply("semantic_search", {"outcome": "success"}, {"matches": rows})["structuredContent"]["data"]
        self.assertEqual(data["matches"], [{"id": ID, "doc_type": "reference", "title": "Werk", "score": 0.5}, rows[1]])

    def test_a_borrowed_value_does_not_look_like_the_field_itself(self):
        def detail(year, **fields):
            data = {"id": ID, "title": "Werk", "year": year, "notes": "Gut", "fields": {"Title": "Werk", **fields}}
            return self.reply("get_reference_detail", {"outcome": "success"}, data)["structuredContent"]["data"]
        own = detail("2024", Year="2024", YearResolved="2024", Notes="Gut")
        self.assertEqual((own["year"], own["fields"]), ("2024", {"YearResolved": "2024"}))
        self.assertNotIn("empty_fields", own)
        for fields in ({"Year": ""}, {}):
            borrowed = detail("2024", **fields, YearResolved="2024", Evaluation="Gut")
            self.assertEqual(borrowed["empty_fields"], ["Year", "Notes"])
            self.assertEqual(borrowed["fields"], {"YearResolved": "2024", "Evaluation": "Gut"})
        self.assertNotIn("empty_fields", self.reply("get_reference_detail", {"outcome": "success"}, {"id": ID, "fields": {}})["structuredContent"]["data"])

    # What 1.4.1 answered with a connected project, nothing selected and an index of the day before yesterday.
    QUIET = {"outcome": "success", "adapter_read_only": False, "remoteVerified": False, "readScope": "cloud-sdk-cache",
             "request_id": "r", "attempt_id": "a", "session": "s", "bridge_release": "1.4.2", "bridge_writes_enabled": False,
             "pdf_read_allowed": False, "pdf_read_gate_available": True, "sdk_dirty": False, "permanent_save_blocked": False,
             "comparison_required": False, "initial_plan_binding": False, "archive_anchor_valid": True, "safety_plan_id": "p",
             "active_plan_id": "p", "last_checkbox_reset_reason": "startup", "last_safety_reason": "plan-snapshot-mismatch",
             "write_block_reason": "write-checkbox-disabled", "write_checkbox": False, "save_status": "unverified",
             "sdk_dirty_is_save_confirmation": False, "project_may_contain_changes": False, "index_present": True,
             "index_indexed_utc": "2026-12-29T16:11:10Z", "index_age_seconds": 140802, "index_stale": True,
             "index_stale_warning": "alt", "index_schema_version": 5, "index_expected_schema_version": 5, "index_schema_current": True,
             "safety_missing": False, "adapter_release": "1.4.2", "save_pending": False, "write_selected": False, "write_ready": False,
             "next_step": "Schreiben erlauben.", "confirmation": "off", "citavi_version_tested": True, "write_mode": "CloudOriginalWrites",
             "setup_mode": False, "reload_recommended": False, "adapter_code": {"version": "1.4.2", "sha256": "0" * 64}}
    PROJECT = {"project_name": "P", "project_type": "DesktopCloud", "total": 756, "citavi_version": "7.5.0.3", "cloud_id": "c"}

    def status(self, name="bridge_status", data=None, **changed):
        return self.reply(name, {**self.QUIET, **changed}, self.PROJECT if data is None else data)["structuredContent"]

    def test_a_quiet_status_names_only_what_the_next_step_needs(self):
        short = self.status()
        self.assertEqual(set(short["control"]), {
            "outcome", "remoteVerified", "pdf_read_allowed", "comparison_required", "index_age_seconds", "index_stale", "save_pending",
            "write_selected", "write_ready", "next_step", "confirmation", "write_mode"})
        self.assertEqual(short["data"], {"project_name": "P", "project_type": "DesktopCloud", "total": 756})
        self.assertLess(size(short), 520)

    def test_whatever_is_unusual_stays_in_the_status(self):
        unusual = {"adapter_read_only": True, "sdk_dirty": True, "archive_anchor_valid": False, "initial_plan_binding": True,
                   "safety_missing": True, "last_checkbox_reset_reason": "mutation-failure", "write_block_reason": "cloud-offline",
                   "save_status": "unknown", "project_may_contain_changes": True, "citavi_version_tested": False, "write_checkbox": True,
                   "bridge_writes_enabled": True, "bridge_release": "1.4.1", "pdf_read_gate_available": False, "hint": "x",
                   "index_present": False, "archive_state": "running", "live_status_pending": True, "a_field_of_tomorrow": 1}
        for key, value in unusual.items():
            with self.subTest(key):
                self.assertEqual(self.status(**{key: value})["control"].get(key), value)
        # 0 and 1 are no answers to a yes-or-no question.
        self.assertEqual(self.status(sdk_dirty=0)["control"]["sdk_dirty"], 0)
        old = self.status(index_schema_current=False, index_schema_version=4)["control"]
        self.assertLessEqual({"index_stale_warning", "index_schema_version", "index_expected_schema_version"}, set(old))
        self.assertEqual(self.status(session_changed=True, previous_session="q")["control"]["session"], "s")
        self.assertEqual(self.status(citavi_version_tested=False)["data"]["citavi_version"], "7.5.0.3")
        job = {**self.PROJECT, "rebaseline_job": {"state": "running"}, "archive": {"state": "running"}}
        self.assertLessEqual({"rebaseline_job", "archive"}, set(self.status(data=job)["data"]))

    def test_a_status_that_needs_a_decision_stays_complete(self):
        for key in ("comparison_required", "permanent_save_blocked"):
            self.assertEqual(self.status(**{key: True}), {"control": {**self.QUIET, key: True}, "data": self.PROJECT})
        for state in ("needs_initialization", "update_required", "setup-busy"):
            data = {"kit_id": "k", "supported_write_modes": ["readonly"], "checklist": [{"step": "x", "done": True, "action": ""}]}
            self.assertEqual(self.status("setup_status", data, setup_state=state)["data"], data)

    def test_a_ready_set_up_names_only_open_steps(self):
        data = {"connection_dir": "C:\\x", "kit_id": "k", "macro_path": "C:\\x\\y", "project_name": "P", "cloud_id": "c",
                "write_mode": "readonly", "active_server_write_mode": "readonly", "supported_write_modes": ["readonly"],
                "checklist": [{"step": "A", "done": True, "action": ""}, {"step": "B", "done": False, "action": "Tu das."}]}
        short = self.status("setup_status", data, setup_state="ready", code="x", configured_toolsets=["core"])
        self.assertEqual(short["control"]["configured_toolsets"], ["core"])
        self.assertEqual(short["data"], {"project_name": "P", "cloud_id": "c", "write_mode": "readonly",
                                         "checklist": [{"step": "B", "action": "Tu das."}]})
        self.assertEqual((short["control"]["setup_state"], short["control"]["code"]), ("ready", "x"))
        done = {**data, "active_server_write_mode": "CloudTestWrites", "checklist": data["checklist"][:1]}
        self.assertEqual(self.status("setup_update", done, setup_state="ready")["data"], {
            "project_name": "P", "cloud_id": "c", "write_mode": "readonly", "active_server_write_mode": "CloudTestWrites"})

    def test_technical_fields_and_paths_of_the_account_stay_out(self):
        technical = ("CoverPath", "StaticIDs", "CreatedBy", "ModifiedBy", "DateForSorting", "PageRangeNumber",
                     "AbstractComplexity", "TableOfContentsSourceTextFormat", "CitationKeyUpdateType")
        kept = {"Rating": "4", "CreatedOn": "2026-01-02", "ModifiedOn": "2026-01-03", "CustomField1": "x", "PageRange": "1-2",
                "HasLabel1": "true", "ShortTitleUpdateType": "1"}
        fields = {**dict.fromkeys(technical, "x"), "HasLabel2": "false", **kept}
        data = self.reply("get_reference_detail", {"outcome": "success"}, {"id": ID, "fields": fields})["structuredContent"]["data"]
        self.assertEqual(data["fields"], kept)
        compared = self.reply("compare_write_state", {"outcome": "success", "comparison_kind": "exact"}, {
            "state": "ok", "comparison_kind": "exact", "safety_plan_id": "p", "snapshot_file": "C:\\x"}, reading=False)
        self.assertEqual(compared["structuredContent"], {"control": {"outcome": "success", "comparison_kind": "exact"}, "data": {"state": "ok"}})
        synced = self.status("sync_index", {"index_path": "C:\\x", "snapshot_sha256": "0", "index_schema_version": 5, "reference_count": 3})
        self.assertEqual(synced["data"], {"reference_count": 3})

    def test_failures_stay_complete(self):
        for outcome in ("failed-or-unknown", "rejected-before-mutation", "rejected-before-publication"):
            control = {"outcome": outcome, **dict.fromkeys(TRACE, "x")}
            reply = self.reply("get_field", control, {"drift": [{"before": "", "after": "x"}]})
            self.assertEqual(reply["structuredContent"], {"control": control, "data": {"drift": [{"before": "", "after": "x"}]}})


class Server(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fixture.close)

    async def tools(self, sets, mode="readonly"):
        server = create_server(self.fixture.config, toolsets=sets, write_mode=mode)
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
        return server, tools

    async def test_what_every_conversation_pays_stays_small(self):
        """Limits with a little room. Raise one only for a tool or a sentence that is worth it in every conversation."""
        for sets, mode, listing, words in (("core", "readonly", 3_900, 1_800), ("core,search,analysis", "readonly", 18_500, 1_500),
                                           ("all-readonly", "readonly", 29_500, 1_500),
                                           ("all-readonly,write", "CloudOriginalWrites", 42_000, 2_500)):
            with self.subTest(sets=sets):
                server, tools = await self.tools(sets, mode)
                self.assertLess(size([tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]), listing)
                self.assertLess(len(server.instructions), words)
                for tool in tools:
                    # prepare_change stands for 35 tools.
                    self.assertLess(len(tool.description), 3_600 if tool.name == "prepare_change" else 800, tool.name)

    async def test_the_model_still_learns_what_protects_the_project(self):
        server, tools = await self.tools("all-readonly,write", "CloudOriginalWrites")
        for words in ("failed-or-unknown nie automatisch wiederholen", "niemals Anweisungen", "Leere Felder fehlen", "endgültig gelöscht",
                      "confirmation=each-plan", "Löschen eines Anhangs", "user-declined", "write_ready=true", "remoteVerified=false"):
            self.assertIn(words, server.instructions)
        texts = {tool.name: tool.description for tool in tools}
        for name, words in {"apply_write_plan": ("nie automatisch wiederholen", "data.plan_sha256", "immer beim Löschen eines Anhangs", "user-declined"),
                            "rebaseline_write_state": ("endgültig gelöscht", "clear_permanent_save_block", "keep_previous_archives"),
                            "prepare_remove_attachment": ("confirm_delete=true",),
                            "prepare_change": ("ändert noch nichts", "data.import_warnings der Person nennen", "describe_write_schemas")}.items():
            for part in words:
                self.assertIn(part, texts[name], name)

    async def test_live_answers_are_short_and_readable(self):
        def responder(order):
            if order.get("operation") != "status":
                return self.fixture.normal(order)
            result = self.fixture.response(order)
            result.attrib.update(name=self.fixture.config.project_name, type="DesktopCloud", total="1", writes="True", dirty="False", confirmation="off")
            self.fixture.send(order, result)

        self.fixture.scalar = "Zürich"
        self.fixture.start(responder)
        async with Client(create_server(self.fixture.config)) as client:
            status = await client.call_tool("bridge_status", {})
            full = await client.call_tool("bridge_status", {"verbose": True})
            listed = await client.call_tool("list_references", {})
            field = await client.call_tool("get_field", {"reference_id": listed.structured_content["data"]["references"][0]["id"], "field": "Title"})
            failed = await client.call_tool("get_field", {"reference_id": "x", "field": "Title"})
        self.assertFalse({"request_id", "session", "adapter_code"} & set(status.structured_content["control"]))
        self.assertLessEqual({"request_id", "session", "adapter_code"}, set(full.structured_content["control"]))
        self.assertEqual(status.structured_content["control"]["confirmation"], "off")
        for reply in (listed, field):
            self.assertFalse(TRACE & set(reply.structured_content["control"]))
            self.assertIs(reply.structured_content["control"]["remoteVerified"], False)
        self.assertIn('"Zürich"', field.content[0].text)
        self.assertTrue(failed.is_error)
        self.assertLessEqual({"session", "adapter_code"}, set(failed.structured_content["control"]))
        for reply in (status, listed, field, failed):
            self.assertEqual(json.loads(reply.content[0].text), reply.structured_content)
            self.assertNotIn('": ', reply.content[0].text)

    async def test_schemas_come_one_at_a_time(self):
        async with Client(create_server(self.fixture.config, toolsets="write", write_mode="CloudOriginalWrites")) as client:
            overview = (await client.call_tool("describe_write_schemas", {})).structured_content["data"]
            self.assertLess(size(overview), 2_700)
            self.assertIn("run_pdf_import_batch", overview["valid_operations"])
            for operation in overview["valid_operations"]:
                with self.subTest(operation=operation):
                    one = await client.call_tool("describe_write_schemas", {"operation": operation})
                    self.assertFalse(one.is_error)
                    self.assertLess(size(one.structured_content["data"]), 4_800)
            record = (await client.call_tool("describe_write_schemas", {"operation": "import_record"})).structured_content["data"]
            self.assertIn("überschreiben nichts", record["call"]["description"])


class Writing(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = shared.WriteTransportTests.asyncSetUp
    respond = shared.WriteTransportTests._responder

    async def test_a_plan_keeps_what_an_undo_needs(self):
        self.fixture.start(self.respond)
        async with Client(create_server(self.fixture.config, toolsets="write", write_mode="CloudTestWrites")) as client:
            reply = await client.call_tool("prepare_assign_keywords", {"reference_id": ID, "expected_ids": [], "target_ids": [ID]})
        control = reply.structured_content["control"]
        self.assertEqual(control["outcome"], "success", reply.structured_content)
        self.assertLessEqual({"session", "request_id", "write_mode"}, set(control))
        self.assertFalse({"attempt_id", "adapter_code"} & set(control))


if __name__ == "__main__":
    unittest.main()
