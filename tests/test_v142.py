"""1.4.2: attachments of several titles in one call."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp import tools
from citavi_bridge_mcp.server import create_server
from fixtures import Fixture

A, B, C = (f"{digit * 8}-{digit * 4}-{digit * 4}-{digit * 4}-{digit * 12}" for digit in "123")


class Attachments(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fixture.close)
        self.unreadable, self.silent, self.error = set(), set(), "Titel-ID nicht im gebundenen Projekt: "
        self.fixture.start(self.respond)

    def respond(self, order):
        self.assertEqual(order.get("operation"), "list-attachments")
        title, result = order.get("id"), self.fixture.response(order)
        if title in self.silent:
            return
        if title in self.unreadable:
            result.set("ok", "false")
            ET.SubElement(result, "error").text = self.error + title
        else:
            result.set("referenceId", title)
            if title != B:  # B has no attachment.
                ET.SubElement(result, "attachment", locationId=C, storage="cloud", originalName=title[0] + ".pdf", cached="true")
        self.fixture.send(order, result)

    async def ask(self, **arguments):
        async with Client(create_server(self.fixture.config, toolsets="pdf")) as client:
            return (await client.call_tool("list_attachments", arguments)).structured_content

    async def test_several_titles_come_in_one_answer_in_the_same_order(self):
        reply = await self.ask(reference_ids=[C, B, A])
        self.assertEqual((reply["control"]["outcome"], reply["control"]["count"]), ("success", 2))
        self.assertEqual([title["reference_id"] for title in reply["data"]["titles"]], [C, B, A])
        self.assertEqual(reply["data"]["titles"][0]["attachments"][0]["original_name"], "3.pdf")
        self.assertNotIn("attachments", reply["data"]["titles"][1])
        self.assertEqual(set(reply["data"]), {"titles"})
        single = await self.ask(reference_id=A)
        self.assertEqual(single["data"], reply["data"]["titles"][2])

    async def test_one_unreadable_title_does_not_hide_the_others(self):
        self.unreadable = {B}
        reply = await self.ask(reference_ids=[A, B, C])
        self.assertEqual([title["reference_id"] for title in reply["data"]["titles"]], [A, C])
        self.assertEqual(reply["data"]["failed"], [{"reference_id": B, "bridge_error": self.error + B}])
        alone = await self.ask(reference_id=B)
        self.assertEqual(alone["control"]["code"], "bridge-reported-failure")

    async def test_a_failure_of_the_whole_bridge_ends_the_call(self):
        self.unreadable = {B, C}
        for self.error in ("PROJEKTWECHSEL: ", "CLOUD_LESESPERRE: ", "", "Etwas Neues "):
            with self.subTest(self.error):
                self.fixture.requests.clear()
                reply = await self.ask(reference_ids=[A, B, C])
                self.assertEqual((reply["control"]["outcome"], reply["control"]["code"]), ("failed-or-unknown", "bridge-reported-failure"))
                self.assertIn(B, str(reply))
                self.assertEqual(len(self.fixture.requests), 2)

    def test_the_pinned_bridge_says_it_like_this(self):
        source = (Path(tools.__file__).parents[2] / "bridge" / "CitaviBridge.cs.in").read_text(encoding="utf-8-sig")
        self.assertIn(f'"{tools.UNKNOWN_TITLE}" + id', source)

    async def test_wrong_lists_are_refused_before_anything_is_asked(self):
        for arguments, code in (({}, "missing-tool-arguments"), ({"reference_ids": []}, "invalid-reference-ids"),
                                ({"reference_ids": [A, "x"]}, "invalid-reference-ids"), ({"reference_ids": [A, A]}, "duplicate-reference-id"),
                                ({"reference_id": A, "reference_ids": [B]}, "invalid-reference-ids"),
                                ({"reference_ids": [A] * 51}, "invalid-reference-ids")):
            with self.subTest(code=code, arguments=list(arguments)):
                reply = await self.ask(**arguments)
                self.assertEqual((reply["control"]["outcome"], reply["control"]["code"]), ("rejected-before-publication", code))
        self.assertEqual(self.fixture.requests, [])

    async def test_a_slow_project_names_what_is_left(self):
        with mock.patch.object(tools, "ATTACHMENT_SECONDS", -1):
            reply = await self.ask(reference_ids=[A, B, C])
        self.assertEqual([title["reference_id"] for title in reply["data"]["titles"]], [A])
        self.assertEqual(reply["data"]["not_checked"], [B, C])

    async def test_a_bridge_that_stops_answering_ends_the_call(self):
        self.silent = {B}
        reply = await self.ask(reference_ids=[A, B, C])
        self.assertEqual((reply["control"]["outcome"], reply["control"]["code"]), ("failed-or-unknown", "request-timeout"))
        self.assertEqual(len(self.fixture.requests), 2)


if __name__ == "__main__":
    unittest.main()
