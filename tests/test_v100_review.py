"""Regressions for the 1.0.0 review. Each class names its finding; all data is synthetic."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
import os
import uuid
import xml.etree.ElementTree as ET
from types import SimpleNamespace
import time
from concurrent.futures import ThreadPoolExecutor
import re
import base64
import io
import json
import sqlite3
import zipfile
from mcp import Client

import host_adapter
import setup
from citavi_bridge_mcp.guided_setup import build_setup_server
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp import write_transport
from citavi_bridge_mcp.write_proposals import build_add_task_proposal
from citavi_bridge_mcp.write_proposals import build_create_knowledge_item_proposal
from citavi_bridge_mcp.write_transport import _build_apply_verification
from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.tools import Tools, invoke
from citavi_bridge_mcp import pdf_index
from citavi_bridge_mcp.citability import check_citability
from citavi_bridge_mcp.write_transport import hash_dotnet_outer_xml
from citavi_bridge_mcp.write_proposals import parse_bibtex_entries, parse_csl_json_entries
from citavi_bridge_mcp.exporters import format_bibtex, format_csl_json
from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.toolsets import VALID_TOOLSETS
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.vendor.plan_word_chapters import plan_chapters_bytes
from citavi_bridge_mcp.project_check import run_project_check
from fixtures import Fixture
import bootstrap

ROOT = Path(__file__).resolve().parents[1]
CLOUD_ID = "t" + "1" * 35


class TempDirCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def plan_fixture(self):
        """Synthetic bridge that accepts every proposal as a plan and keeps it."""
        fixture = Fixture(self.base, cloud=True)
        fixture.manifest.attrib.update(planProtocol="1", cloudMode="CloudTestWrites")
        fixture.write_manifest()
        self.addCleanup(fixture.close)

        proposals = []

        def respond(command):
            proposals.append(command.find("proposal"))
            operation, request = command.find("proposal").get("operation"), command.get("requestId")
            plan = (f'<writePlan schema="1" version="10.1-rc15" projectKey="{fixture.config.project_key}" '
                    f'projectPath="{fixture.config.project_path}" originSession="{fixture.config.session}" '
                    f'preparationRequestId="{request}" sdkSaveDuringApply="false"><before><CitaviExchangeData '
                    f'ConnectionIdentifier="{fixture.config.project_path}"><References /></CitaviExchangeData></before>'
                    f'<command operation="{operation}" requestId="{uuid.uuid4().hex}" /></writePlan>').encode()
            target = fixture.session / f"{request}.write-plan.xml"
            target.write_bytes(plan)
            answer = fixture.response(command)
            answer.attrib.update(planFile=str(target), planSha256=hash_dotnet_outer_xml(plan),
                                 state="plan-prepared-no-project-mutation")
            fixture.send(command, answer)

        fixture.start(respond)
        return fixture, proposals


class R3OriginalWritesConfirmation(TempDirCase):
    def initialize(self, folder, **kwargs):
        return setup.initialize(self.base / folder, CLOUD_ID, "Beispiel", Path(sys.executable).resolve(),
                                root=ROOT, write_mode="CloudOriginalWrites", **kwargs)

    def test_initialize_requires_real_confirmation(self):
        for value in ({}, {"confirm_original_writes": False}, {"confirm_original_writes": "true"}):
            with self.subTest(value=value):
                with self.assertRaises(BridgeError) as caught:
                    self.initialize("rejected", **value)
                self.assertEqual(caught.exception.code, "original-writes-confirmation-required")
                self.assertFalse((self.base / "rejected").exists())
        self.assertEqual(self.initialize("ok", confirm_original_writes=True)["write_mode"], "CloudOriginalWrites")

    async def test_guided_setup_requires_confirmation(self):
        connection = self.base / "guided"
        connection.mkdir()
        server = build_setup_server(connection, host_adapter.kit_identity(ROOT), root=ROOT,
                                    initial_state="needs_initialization", sync_envs=False)
        arguments = {"cloud_id": CLOUD_ID, "project_name": "Beispiel", "write_mode": "CloudOriginalWrites"}
        async with Client(server) as client:
            rejected = await client.call_tool("setup_initialize", arguments)
            self.assertTrue(rejected.is_error)
            self.assertEqual(rejected.structured_content["control"]["code"], "original-writes-confirmation-required")
            self.assertIn("confirm_original_writes=true", rejected.structured_content["control"]["hint"])
            self.assertFalse((connection / "machine.json").exists())
            accepted = await client.call_tool("setup_initialize", {**arguments, "confirm_original_writes": True})
            self.assertFalse(accepted.is_error, accepted.structured_content)


class R4SessionOutputs(TempDirCase):
    def make_session(self, retirable, files):
        token, now = uuid.uuid4().hex, datetime.now(timezone.utc)
        session, bridge = self.base / "Sessions" / token, self.base / "bridge-data" / token
        (session / "Outputs").mkdir(parents=True)
        bridge.mkdir(parents=True)
        (self.base / "Launches").mkdir(exist_ok=True)
        (self.base / "Launches" / f"{token}.xml").write_text("<launch/>", encoding="utf-8")
        for name in ("binding.json", "READY.json"):
            (session / name).write_text("{}", encoding="utf-8")
        for name, content in files.items():
            (session / "Outputs" / name).write_text(content, encoding="utf-8")
        if retirable is not None:
            attribute = f' exportsRetirable="{retirable}"' if retirable else ""
            (bridge / "manifest.xml").write_text(
                f'<bridge state="closed" session="{token}" projectKey="K" projectPath="cloud:{CLOUD_ID}" '
                f'closedUtc="{(now - timedelta(hours=49)).isoformat()}"{attribute}/>', encoding="utf-8")
        old = (now - timedelta(hours=49)).timestamp()
        for path in self.base.rglob("*"):
            if path.is_file():
                os.utime(path, (old, old))
        return session

    def prune(self):
        return bootstrap.prune_old_sessions(self.base, current_token=uuid.uuid4().hex, project_key="K",
                                            project_path="cloud:" + CLOUD_ID)

    def names(self, session):
        return sorted(p.name for p in (session / "Outputs").iterdir())

    def test_only_recognized_snapshots_are_removed(self):
        kept = {"Literatur.ris": "TY  - BOOK", "Anhang.pdf": "%PDF", "plan.xml": '<writePlan id="1"/>',
                "fremd.xml": "<CitaviExchangeDataExtra/>", "snapshot.txt": "<CitaviExchangeData/>"}
        session = self.make_session("true", {
            **kept, "snapshot.xml": "<CitaviExchangeData/>",
            "mit-kopf.xml": '\ufeff<?xml version="1.0" encoding="utf-8"?>\n<CitaviExchangeData Version="6">x</CitaviExchangeData>'})
        self.assertEqual(self.prune(), 2)
        self.assertEqual(self.names(session), sorted(kept))
        self.assertTrue((session / "binding.json").exists())
        self.assertTrue((self.base / "Launches" / f"{session.name}.xml").exists())

    def test_missing_manifest_or_unretirable_session_keeps_everything(self):
        sessions = [self.make_session(value, {"snapshot.xml": "<CitaviExchangeData/>"}) for value in (None, "false", "")]
        self.assertEqual(self.prune(), 0)
        for session in sessions:
            self.assertEqual(self.names(session), ["snapshot.xml"])

    def test_session_with_snapshots_only_is_removed_completely(self):
        session = self.make_session("true", {"snapshot.xml": "<CitaviExchangeData/>"})
        self.prune()
        self.assertFalse(session.exists())
        self.assertFalse((self.base / "Launches" / f"{session.name}.xml").exists())


class R6ToolAnnotations(TempDirCase):
    READ_ONLY = {
        "audit_citation_readiness", "audit_dissertation_checklist", "bridge_status", "check_citability", "check_project",
        "describe_write_schemas", "find_duplicates", "get_citation_style", "get_field", "get_reference_detail",
        "index_status", "list_attachments", "list_categories_tree", "list_knowledge_items", "list_organizer",
        "list_project_entities", "list_reference_links", "list_references", "list_references_full", "list_tasks",
        "list_uncategorized", "list_word_placeholders", "lookup_identifier", "pdf_extract_text", "pdf_search_text",
        "plan_chapter_category_diff", "render_bibliography", "search_all_pdfs", "search_knowledge_items",
        "search_references", "semantic_search",
    }
    DESTRUCTIVE = {"apply_write_plan", "prepare_remove_attachment", "rebaseline_write_state", "run_pdf_import_batch",
                   "save_project", "make_change"}
    OPEN_WORLD = {"lookup_identifier"}

    async def test_annotations_match_the_fixed_table(self):
        fixture = Fixture(self.base, cloud=True)
        self.addCleanup(fixture.close)
        server = create_server(fixture.config, toolsets=VALID_TOOLSETS, write_mode="CloudTestWrites")
        async with Client(server) as client:
            tools = {tool.name: tool.annotations for tool in (await client.list_tools()).tools}
        self.assertLessEqual(self.READ_ONLY | self.DESTRUCTIVE | self.OPEN_WORLD, set(tools))
        self.assertEqual({n for n, a in tools.items() if a.read_only_hint}, self.READ_ONLY)
        self.assertEqual({n for n, a in tools.items() if a.destructive_hint}, self.DESTRUCTIVE)
        self.assertEqual({n for n, a in tools.items() if a.open_world_hint}, self.OPEN_WORLD)


def snapshot_index(folder, references):
    """Build an index from dictionaries; "id" becomes the reference ID, everything else a child element."""
    root = ET.Element("CitaviExchangeData", ConnectionIdentifier="cloud:" + CLOUD_ID)
    parent = ET.SubElement(root, "References")
    for number, fields in enumerate(references, 1):
        node = ET.SubElement(parent, "Reference", id=str(uuid.UUID(int=number)))
        for name, value in fields.items():
            ET.SubElement(node, name).text = value
    path = folder / "index.sqlite3"
    build_index_from_snapshot(path, ET.tostring(root), allowed_roots=(folder,))
    return SnapshotIndex(path, allowed_roots=(folder,))


class R7TruncatedExport(TempDirCase):
    def test_both_exports_report_total_and_truncation(self):
        index = snapshot_index(self.base, [{"ReferenceType": "Book", "Title": f"Titel {n}"} for n in range(507)])
        ids = [str(uuid.UUID(int=n)) for n in (1, 2, 3)]
        for export in (index.export_bibtex, index.export_csl_json):
            for arguments, count, total in (({}, 500, 507), ({"limit": 5000}, 507, 507),
                                            ({"reference_ids": ids, "limit": 2}, 2, 3),
                                            ({"reference_ids": [ids[0], ids[0]]}, 1, 1)):
                with self.subTest(export=export.__name__, arguments=arguments):
                    control, data = export(**arguments)
                    for part in (control, data):
                        self.assertEqual((part["count"], part["total"], part["truncated"]), (count, total, count < total))
                    self.assertEqual("hint" in control, count < total)


class R11LiveQuery(TempDirCase):
    async def live_query(self, tool):
        fixture = Fixture(self.base)
        self.addCleanup(fixture.close)

        def respond(command):
            fixture.send(command, fixture.response(command))

        fixture.start(respond)
        async with Client(create_server(fixture.config, toolsets="knowledge")) as client:
            answer = await client.call_tool(tool, {"query": "Datenschutz", "source": "live"})
        self.assertFalse(answer.is_error, answer.structured_content)
        self.assertEqual(answer.structured_content["data"]["query"], "Datenschutz")
        return fixture.requests[-1].get("query")

    async def test_list_tasks_forwards_query(self):
        self.assertEqual(await self.live_query("list_tasks"), "Datenschutz")

    async def test_list_reference_links_forwards_query(self):
        self.assertEqual(await self.live_query("list_reference_links"), "Datenschutz")


class R17SavedSearches(TempDirCase):
    async def test_index_route_points_to_live(self):
        fixture = Fixture(self.base)
        self.addCleanup(fixture.close)
        async with Client(create_server(fixture.config, toolsets="search")) as client:
            tool = next(t for t in (await client.list_tools()).tools if t.name == "list_project_entities")
            self.assertIn("savedSearches gibt es nur mit source='live'", tool.description)
            answer = await client.call_tool("list_project_entities", {"kind": "savedSearches"})
        control = answer.structured_content["control"]
        self.assertEqual(control["code"], "saved-searches-live-only")
        self.assertIn("source='live'", control["hint"])


class R8ExportTypesAndCorporateNames(TempDirCase):
    @staticmethod
    def export(**fields):
        record = {"id": "1", "title": "T", "year": "2024", **fields}
        return format_bibtex([record]), format_csl_json([record])[0]

    def test_reference_types(self):
        for name, bibtex_type, csl_type in (
            ("LegalCommentary", "book", "book"), ("ContributionInLegalCommentary", "incollection", "chapter"),
            ("UnpublishedWork", "unpublished", "manuscript"), ("SpecialIssue", "book", "book"),
        ):
            with self.subTest(name=name):
                bibtex, csl = self.export(reference_type=name, authors="Muster, Anna")
                self.assertTrue(bibtex.startswith(f"@{bibtex_type}{{"), bibtex)
                self.assertEqual(csl["type"], csl_type)

    def test_corporate_authors_stay_in_one_piece(self):
        bibtex, csl = self.export(reference_type="Book", authors="Department of Health and Human Services; Muster, Anna")
        self.assertIn("author = {{Department of Health and Human Services} and Muster, Anna}", bibtex)
        self.assertEqual(csl["author"], [{"literal": "Department of Health and Human Services"},
                                         {"family": "Muster", "given": "Anna"}])

    def test_institution_is_exported(self):
        office = "Bundesamt für Justiz"
        bibtex, csl = self.export(reference_type="Book", organizations=office)
        self.assertIn("author = {{Bundesamt für Justiz}}", bibtex)
        self.assertNotIn("organization =", bibtex)
        self.assertEqual(csl["author"], [{"literal": office}])
        bibtex, csl = self.export(reference_type="Book", authors="Muster, Anna", organizations=office)
        self.assertIn("organization = {Bundesamt für Justiz}", bibtex)
        self.assertEqual(csl["authority"], office)
        bibtex, csl = self.export(reference_type="CourtDecision", organizations="Bundesgericht")
        self.assertNotIn("author =", bibtex)
        self.assertIn("organization = {Bundesgericht}", bibtex)
        self.assertEqual((csl.get("author"), csl["authority"]), (None, "Bundesgericht"))
        bibtex, csl = self.export(reference_type="Thesis", authors="Muster, Anna", organizations="Universität Beispiel")
        self.assertIn("school = {Universität Beispiel}", bibtex)
        self.assertEqual(csl["publisher"], "Universität Beispiel")

    def test_corporate_name_with_comma_from_snapshot(self):
        ids = [str(uuid.UUID(int=n)) for n in range(1, 4)]
        root = ET.Element("CitaviExchangeData", ConnectionIdentifier="cloud:" + CLOUD_ID)
        persons = ET.SubElement(root, "Persons")
        for person, last, first in ((ids[1], "Muster, Meier und Partner", ""), (ids[2], "Muster", "Anna")):
            node = ET.SubElement(persons, "Person", id=person)
            ET.SubElement(node, "LastName").text = last
            if first:
                ET.SubElement(node, "FirstName").text = first
        reference = ET.SubElement(ET.SubElement(root, "References"), "Reference", id=ids[0])
        ET.SubElement(reference, "ReferenceType").text = "Book"
        ET.SubElement(reference, "Title").text = "T"
        ET.SubElement(ET.SubElement(root, "ReferenceAuthors"), "OnetoN").text = ";".join(ids)
        path = self.base / "index.sqlite3"
        build_index_from_snapshot(path, ET.tostring(root), allowed_roots=(self.base,))
        index = SnapshotIndex(path, allowed_roots=(self.base,))
        self.assertIn("author = {{Muster, Meier und Partner} and Muster, Anna}", index.export_bibtex()[1]["bibtex"])
        self.assertEqual(index.export_csl_json()[1]["items"][0]["author"],
                         [{"literal": "Muster, Meier und Partner"}, {"family": "Muster", "given": "Anna"}])


class R9TextImport(TempDirCase):
    @staticmethod
    def one(fields, kind="book"):
        return parse_bibtex_entries("@" + kind + "{k, " + fields + "}")[0]

    def test_accents_and_escapes(self):
        for source, expected in (
            (r'M{\"u}ller', "Müller"), (r'M\"{u}ller', "Müller"), (r'M\"uller', "Müller"), (r"Caf\'e", "Café"),
            (r"Stra\ss e", "Straße"), (r"Stra{\ss}e", "Straße"), (r"Gro\ss{} und", "Groß und"), (r"Fran\c{c}ois", "François"),
            (r"\v{S}koda", "Škoda"), (r"na\"{\i}v", "naïv"), (r"\AA rhus", "Århus"), (r"A \& B, 5\,\% \_x\#", "A & B, 5 % _x#"),
            (r"\emph{Recht} und {DSG}", "Recht und DSG"), (r"Art.~5 -- 7", "Art. 5 – 7"),
            (r"a\textasciitilde{}b\textbackslash{}c\textasciicircum{}d", "a~b\\c^d"),
        ):
            with self.subTest(source=source):
                entry = self.one("title={" + source + "}")
                self.assertEqual(entry["fields"]["Title"], expected)
                self.assertNotIn("warnings", entry)

    def test_persons(self):
        for source, expected in (
            (r'M{\"u}ller, Hans', [("Müller", "Hans")]),
            ("Hans Peter Muster and others", [("Muster", "Hans Peter")]),
            ("{Bundesamt für Justiz}", [("Bundesamt für Justiz", "")]),
            ("{Handel and Gewerbe} and Muster, Anna", [("Handel and Gewerbe", ""), ("Muster", "Anna")]),
            ("Anna {de la Cruz}", [("de la Cruz", "Anna")]),
        ):
            with self.subTest(source=source):
                entry = self.one("title={T}, author={" + source + "}")
                self.assertEqual([(p["last"], p["first"]) for p in entry["authors"]], expected)
                self.assertEqual("warnings" in entry, "others" in source)

    def test_string_macros(self):
        entry = parse_bibtex_entries('@string{zbl = "Schweizerisches Zentralblatt"}\n@STRING(teil = {Teil})\n'
                                     '@article{k, title={T}, journal=ZBL # ", " # teil # " B", month=mar, year=2024}')[0]
        self.assertEqual(entry["periodical"], "Schweizerisches Zentralblatt, Teil B")
        self.assertEqual(entry["fields"]["Year"], "2024")
        self.assertEqual(entry["warnings"], ["Eintrag «k»: nicht übernommen: month."])
        self.assertIn("zbl", self.one("title={T}, journal=zbl", "article")["warnings"][0])

    def test_losses_are_named(self):
        text = "\n".join(self.one("title={T}, booktitle={Festschrift M\\\"uster}, abstract={A}, number=1, issue=2", "incollection")["warnings"])
        for part in ("booktitle", "abstract", "issue", "Festschrift Müster"):
            self.assertIn(part, text)
        self.assertIn("als Buch", self.one("title={T}", "patent")["warnings"][0])
        self.assertIn(r"\foo", self.one(r"title={T \foo{x}}")["warnings"][0])
        entry = parse_csl_json_entries([{"id": "c", "type": "chapter", "title": "T", "container-title": "Sammelband",
                                         "author": [{"family": "Beethoven", "non-dropping-particle": "van"}]}])[0]
        for part in ("container-title", "Sammelband", "author.non-dropping-particle"):
            self.assertIn(part, entry["warnings"][0])
        self.assertNotIn("warnings", parse_csl_json_entries([{"type": "article-journal", "title": "T", "container-title": "Z"}])[0])

    def test_own_export_can_be_read_back(self):
        record = {"id": "1", "reference_type": "Book", "title": r"A & B: 5 % _x_ #1 ~ $ ^ \ {y}", "year": "2024",
                  "authors": "Müller, Hans; Handel and Gewerbe", "online_address": "https://example.invalid/a_b?c=1&d=%20~x#y"}
        entry = parse_bibtex_entries(format_bibtex([record]))[0]
        self.assertEqual(entry["fields"]["Title"], record["title"])
        self.assertEqual(entry["fields"]["OnlineAddress"], record["online_address"])
        self.assertEqual(entry["authors"], [{"last": "Müller", "first": "Hans"}, {"last": "Handel and Gewerbe", "first": ""}])
        self.assertNotIn("warnings", entry)

    async def test_warnings_reach_the_answer(self):
        fixture, _ = self.plan_fixture()
        async with Client(create_server(fixture.config, toolsets="write", write_mode="CloudTestWrites")) as client:
            prepared = await client.call_tool("prepare_import_bibtex", {"bibtex": "@book{k, title={T}, abstract={A}}"})
            rejected = await client.call_tool("prepare_import_csl_json", {
                "csl_json": '{"id": "c", "type": "chapter", "title": "T", "container-title": "Sammelband"}'})
        self.assertFalse(prepared.is_error, prepared.structured_content)
        self.assertEqual(prepared.structured_content["data"]["import_warnings"], ["Eintrag «k»: nicht übernommen: abstract."])
        self.assertEqual(prepared.structured_content["control"]["import_warning_count"], 1)
        self.assertEqual(rejected.structured_content["control"]["code"], "contribution-requires-parent")
        self.assertIn("Sammelband", rejected.structured_content["data"]["import_warnings"][0])


class R15StalePdfIndex(TempDirCase):
    def test_project_change_removes_every_text_index(self):
        connection = self.base / "connection"
        python = Path(sys.executable).resolve()
        setup.initialize(connection, CLOUD_ID, "Beispiel", python, root=ROOT)
        index = connection / "Index"
        index.mkdir(exist_ok=True)
        stale = ["citavi-index.sqlite3", "pdf-" + "a" * 64 + ".sqlite3", "pdf-" + "a" * 64 + ".sqlite3-wal"]
        for name in [*stale, "notiz.txt"]:
            (index / name).write_bytes(b"alt")
        setup.rebind(connection, CLOUD_ID, "Umbenannt", root=ROOT)
        self.assertEqual({p.name for p in index.iterdir()}, {*stale, "notiz.txt"})
        setup.rebind(connection, "t" + "2" * 35, "Anderes", root=ROOT)
        self.assertEqual({p.name for p in index.iterdir()}, {"notiz.txt"})


class R16SecondaryPhrase(unittest.TestCase):
    def markers(self, passage):
        return check_citability("Einleitung\n" + "x " * 200 + passage, passage)["secondary_markers"]

    def test_only_a_capitalised_name_follows_nach(self):
        for passage in ("Die Auslegung folgt nach dem Wortlaut der Norm.", "Nach der Lehre gilt dies nach wie vor."):
            with self.subTest(passage=passage):
                self.assertEqual(self.markers(passage), [])
        for passage in ("Die Auslegung folgt nach Weber dem Zweck.", "Nach Müller gilt dies nicht.", "Dies gilt nach Öhler nicht.",
                        "ZITIERT NACH dem Entwurf", "vgl. dazu den Entwurf"):
            with self.subTest(passage=passage):
                self.assertTrue(self.markers(passage))


class R10ColumnOrder(TempDirCase):
    LEFT = ["Der Anspruch auf recht-", "liches Gehör umfasst das", "Recht auf Akteneinsicht."]
    RIGHT = ["Das Bundesgericht prüft", "diese Rüge mit freier", "Kognition und umfassend."]

    @staticmethod
    def line(x, y, text, width=200):
        return {"x1": x, "y1": y, "x2": x + width, "y2": y + 10, "text": text}

    def columns(self, *positions):
        return [self.line(x, 700 - 12 * row, text) for x, texts in positions for row, text in enumerate(texts)]

    @staticmethod
    def order(lines):
        return Tools._attach_margin_numbers(sorted(lines, key=lambda ln: (-ln["y1"], ln["x1"])))[1].split("\n")

    def test_columns_are_read_one_after_the_other(self):
        lines = self.columns((50, self.LEFT), (310, self.RIGHT))
        self.assertEqual(self.order(lines), self.LEFT + self.RIGHT)
        self.assertEqual(self.order(lines[:2] + lines[3:5]), self.LEFT[:2] + self.RIGHT[:2])

    def test_full_width_lines_divide_the_page(self):
        lower = [self.line(ln["x1"], ln["y1"] - 200, ln["text"] + " (2)") for ln in self.columns((50, self.LEFT), (310, self.RIGHT))]
        lines = self.columns((50, self.LEFT), (310, self.RIGHT)) + lower + [
            self.line(50, 740, "Titel über beide Spalten", 460), self.line(250, 600, "II. Mitte", 60), self.line(275, 40, "7", 10)]
        self.assertEqual(self.order(lines), ["Titel über beide Spalten", *self.LEFT, *self.RIGHT, "II. Mitte",
                                             *(t + " (2)" for t in self.LEFT + self.RIGHT), "7"])

    def test_three_columns(self):
        third = ["Dritte Spalte beginnt", "und wird fortgesetzt", "bis zu ihrem Ende."]
        lines = [dict(ln, x2=ln["x1"] + 140) for ln in self.columns((50, self.LEFT), (210, self.RIGHT), (370, third))]
        self.assertEqual(self.order(lines), self.LEFT + self.RIGHT + third)

    def test_margin_numbers_stay_with_their_column(self):
        lines = self.columns((50, self.LEFT), (310, self.RIGHT)) + [self.line(20, 688, "12", 15), self.line(530, 676, "13", 15)]
        self.assertEqual(self.order(lines), [self.LEFT[0], "[Rn. 12] " + self.LEFT[1], self.LEFT[2],
                                             *self.RIGHT[:2], "[Rn. 13] " + self.RIGHT[2]])

    def test_single_column_pages_keep_their_order(self):
        contents = [ln for row, name in enumerate(("Einleitung und Aufbau", "Grundlagen des Rechts", "Schlussfolgerungen"))
                    for ln in (self.line(50, 700 - 12 * row, name), self.line(500, 700 - 12 * row, f"S. {row + 1}", 20))]
        self.assertEqual(self.order(contents), [ln["text"] for ln in contents])
        text = [self.line(50, 700 - 12 * row, f"Durchgehende Zeile {row}", 460) for row in range(9)]
        table = [self.line(x, 580 - 12 * row, f"Zelle {name}{row} mit Text") for row in range(2) for x, name in ((50, "A"), (310, "B"))]
        self.assertEqual(self.order(text + table), [ln["text"] for ln in text + table])

    def test_index_finds_words_across_lines_and_rebuilds_old_layout(self):
        lines = self.columns((50, self.LEFT), (310, self.RIGHT))

        def extract(reference_id, location_id, **_):
            text = Tools._attach_margin_numbers(sorted(lines, key=lambda ln: (-ln["y1"], ln["x1"])))[1]
            return {"control": {"total_pages": 1, "truncated": False}, "data": {
                "reference_id": reference_id, "location_id": location_id,
                "pages": [{"number": 1, "label": "1", "text": "", "text_with_margin_numbers": text}]}}

        catalog = ET.Element("result")
        ET.SubElement(catalog, "pdf", reference_id="r", location_id="l", title="T", reference_type="Book", stamp="1")
        tools = SimpleNamespace(config=SimpleNamespace(project_name="P", project_key="k", project_path="cloud:p"),
                                client=SimpleNamespace(_execute_read=lambda *_: (catalog, {})), pdf_extract_text=extract,
                                _line_text=Tools._line_text)
        place = (lambda: (tools, {}), self.base / "Index" / "citavi-index.sqlite3", (self.base,), lambda _: True)
        self.assertEqual(pdf_index.build(*place, 25)[0]["pages_processed"], 1)

        def total(query):
            return pdf_index.search(*place, self.base, query, True, False, "", "", 10, 0, False)[0]["total"]

        self.assertEqual((total("rechtliches Gehör umfasst"), total("recht Das Bundesgericht")), (1, 0))
        self.assertEqual(pdf_index.build(*place, 25)[0]["pages_processed"], 0)
        import sqlite3
        db = sqlite3.connect(next((self.base / "Index").glob("pdf-*.sqlite3")))
        db.execute("PRAGMA user_version=0")
        db.close()
        self.assertEqual(pdf_index.build(*place, 25)[0]["pages_processed"], 1)


class R5ReadLimits(TempDirCase):
    def test_adapter_waits_longer_than_the_bridge(self):
        def run(operation, bridge_limit):
            fixture = Fixture(self.base / operation, cloud=True)  # general limit: one second
            left = []

            def slow(command):
                expires = datetime.fromisoformat(command.get("expiresUtc"))
                left.append((expires - datetime.now(timezone.utc)).total_seconds())
                time.sleep(1.6)
                fixture.send(command, fixture.response(command))

            fixture.start(slow)
            try:
                result, _ = FileClient(fixture.config)._execute_read(operation, {})
            finally:
                fixture.close()
            return result.get("ok"), left[0] >= bridge_limit + 5

        limits = {"lookup-identifier": 30, "export-attachment": 45, "export-ris": 60}
        with ThreadPoolExecutor(3) as pool:
            for operation, answer in zip(limits, pool.map(run, limits, limits.values())):
                with self.subTest(operation=operation):
                    self.assertEqual(answer, ("true", True))


class R12CarriageReturns(TempDirCase):
    async def test_old_and_new_text_reach_the_bridge_unchanged(self):
        fixture, proposals = self.plan_fixture()
        old, new = "Erster Absatz\r\nZweiter & <Absatz>\rDritter", "Neu\r\nZeile"
        async with Client(create_server(fixture.config, toolsets="write", write_mode="CloudTestWrites")) as client:
            answer = await client.call_tool("prepare_update_knowledge_item", {
                "knowledge_item_id": str(uuid.UUID(int=7)), "text": new, "expected_text": old})
        self.assertFalse(answer.is_error, answer.structured_content)
        self.assertEqual([proposals[0].find("update/" + name).text for name in ("expectedText", "text")], [old, new])


class R18MissingCheckValues(unittest.TestCase):
    def test_missing_value_is_unknown(self):
        for attrs, scope in (
            ({}, "unknown"),
            ({"diffVerified": "true"}, "unknown"),
            ({"highlightDiffVerified": "true"}, "unknown"),
            ({"diffVerified": "true", "highlightDiffVerified": "true"}, "full"),
            ({"diffVerified": "false"}, "unverified"),
        ):
            with self.subTest(attrs=attrs):
                verification = _build_apply_verification(ET.Element("result", attrs))
                self.assertEqual(verification["verification_scope"], scope)
                self.assertEqual(bool(verification["verification_warnings"]), scope != "full")


class R23UntestedCitaviVersion(TempDirCase):
    def test_status_names_the_untested_version(self):
        fixture = Fixture(self.base, cloud=True)
        self.addCleanup(fixture.close)
        state = {}

        def respond(command):
            answer = fixture.response(command)
            answer.attrib.update(name=fixture.config.project_name, type=fixture.config.project_type,
                                 total="1", writes="False", dirty="False", **state)
            fixture.send(command, answer)

        fixture.start(respond)
        tools = Tools(FileClient(fixture.config))
        for version, tested, confirmed, hint in (("7.5.0.3", "true", "false", False), ("7.6.0.0", "false", "false", True),
                                                 ("7.6.0.0", "false", "true", False)):
            state.update(citaviVersion=version, citaviVersionTested=tested, untestedVersionConfirmed=confirmed)
            status = tools.bridge_status()
            self.assertEqual(status["data"].get("citavi_version"), version)
            self.assertIs(status["control"]["citavi_version_tested"], tested == "true")
            self.assertEqual("Citavi-Version" in str(status["control"].get("hint")), hint)


class R14DocumentedButtons(unittest.TestCase):
    def test_setup_steps_name_the_buttons_of_the_add_on(self):
        dialog = (ROOT / "distribution" / "Entry.cs.in").read_text(encoding="utf-8")
        open_existing, new_project = re.search(r'new\[\] \{ "([^"]+)", "([^"]+)", "Abbrechen" \}', dialog).groups()
        for name in ("README.md", ".github/README.md", "docs/KI-EINRICHTUNG.md", "distribution/AddOn.md"):
            with self.subTest(document=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertIn(f"**{new_project}**", text)
                self.assertIn(f"**{open_existing}**", text)
                self.assertNotIn("**Ja**", text)


class R13SecurityContact(unittest.TestCase):
    def test_entry_pages_name_a_private_way_to_report(self):
        policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.assertIn("**Report a vulnerability**", policy)
        for name in ("README.md", ".github/README.md"):
            self.assertIn("/blob/main/SECURITY.md)", (ROOT / name).read_text(encoding="utf-8"))


class R2LocalWritesIsExperimental(unittest.TestCase):
    def test_every_guide_marks_the_mode(self):
        guides = ("README.md", ".github/README.md", "AGENTS.md", "PORTABLE.md", "docs/KI-EINRICHTUNG.md",
                  "docs/ZUGRIFF.md", "docs/WERKZEUGE.md", "distribution/AddOn.md", "distribution/Makro.md",
                  "distribution/README.md")
        for name in guides:
            with self.subTest(document=name):
                lines = [line for line in (ROOT / name).read_text(encoding="utf-8").splitlines() if "LocalWrites" in line]
                self.assertTrue(lines)
                for line in lines:
                    self.assertIn("experimentell", line.casefold())
                    self.assertIn("kopie", line.casefold())

    def test_the_setup_tool_marks_the_mode(self):
        package = ROOT / "src" / "citavi_bridge_mcp"
        for name, start in (("server.py", '"""Neue Verbindung.'), ("guided_setup.py", '"3. Schreiben lokal')):
            source = (package / name).read_text(encoding="utf-8")
            with self.subTest(text=start):
                line = next(line for line in source.splitlines() if start in line)
                self.assertRegex(line, r"LocalWrites \(experimentell, nur mit einer Kopie des Projekts\)")


class R9BracesAndQuotes(TempDirCase):
    def test_escaped_delimiters_do_not_swallow_the_next_field(self):
        for source, title in ((r"{A \{ B}", "A { B"), (r"{A \} B}", "A } B"), (r'"Ends with \\"', "Ends with"), (r"{C:\dir\}", None),
                              (r'"The {"word"} here"', 'The "word" here'), (r'"M\"uller"', "Müller"), ("{A {B} C}", "A B C")):
            with self.subTest(source=source):
                first, second = parse_bibtex_entries("@book{a, title = " + source + ", year = {2024}}\n@book{b, title = {Second}, year = 2020}")
                self.assertEqual(first["fields"]["Year"], "2024")
                self.assertEqual(second["fields"], {"Title": "Second", "Year": "2020"})
                self.assertNotIn("2024", first["fields"]["Title"])
                if title:
                    self.assertEqual(first["fields"]["Title"].rstrip("\\ "), title)
        self.assertEqual(parse_bibtex_entries('@book(a, title = "A (b) c", year = 2024)')[0]["fields"], {"Title": "A (b) c", "Year": "2024"})

    def test_single_braces_survive_the_own_export(self):
        for title in ("A \\ B { C", "A } B", "} {", "{x} y", "\\{"):
            with self.subTest(title=title):
                text = format_bibtex([{"id": "1", "reference_type": "Book", "title": title, "year": "2024"},
                                      {"id": "2", "reference_type": "Book", "title": "Second", "year": "2020"}])
                self.assertEqual(text.count("{"), text.count("}"))  # BibTeX counts escaped braces too
                self.assertEqual([e["fields"] for e in parse_bibtex_entries(text)],
                                 [{"Title": title, "Year": "2024"}, {"Title": "Second", "Year": "2020"}])


class R8OrganizationSeparator(unittest.TestCase):
    def test_names_with_a_comma_stay_in_one_piece(self):
        for names in ("Office, North; Agency, South", "Office, North;Agency, South", " Office, North ;  Agency, South"):
            with self.subTest(names=names):
                record = {"id": "1", "reference_type": "Book", "title": "T", "year": "2024", "organizations": names}
                self.assertIn("author = {{Office, North} and {Agency, South}}", format_bibtex([record]))
                self.assertEqual(format_csl_json([record])[0]["author"], [{"literal": "Office, North"}, {"literal": "Agency, South"}])


class N7ThoughtPageRange(unittest.TestCase):
    def test_thought_with_page_range_is_refused(self):
        with self.assertRaises(BridgeError) as caught:
            build_create_knowledge_item_proposal(kind="thought", text="Synthetic", page_range="12")
        self.assertEqual(caught.exception.code, "thought-cannot-have-page-range")
        self.assertNotIn("pageRange", build_create_knowledge_item_proposal(kind="thought", text="Synthetic", page_range=" "))


class N8DueDate(unittest.TestCase):
    def test_only_iso_dates_are_accepted(self):
        for due in ("03.04.2026", "13.04.2026", "04/03/2026", "2026-4-3", "20260403", "2026-W14-5", "2026-04-03T10:00:00", "2026-02-30", "morgen"):
            with self.subTest(due=due), self.assertRaises(BridgeError) as caught:
                build_add_task_proposal("Synthetic", due_date=due)
            self.assertEqual(caught.exception.code, "invalid-due-date")
        self.assertIn('dueDate="2026-04-03"', build_add_task_proposal("Synthetic", due_date=" 2026-04-03 "))
        self.assertNotIn("dueDate", build_add_task_proposal("Synthetic"))


WORD = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


class ChapterDiffCase(TempDirCase):
    """Synthetic project: A belongs to chapter "Alpha", B to "Beta". The Word file is built per test."""
    A, B, CAT_A, CAT_B = (str(uuid.UUID(int=n)) for n in (1, 2, 11, 12))
    STYLES = (f'<w:styles {WORD}><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
              '<w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>'
              '<w:style w:type="paragraph" w:styleId="TOCHeading"><w:name w:val="TOC Heading"/>'
              '<w:basedOn w:val="Heading1"/><w:pPr><w:outlineLvl w:val="9"/></w:pPr></w:style></w:styles>')

    def setUp(self):
        super().setUp()
        fixture = Fixture(self.base, cloud=True)
        self.addCleanup(fixture.close)
        self.project_id = fixture.config.project_path[6:]
        snapshot = (
            f'<CitaviExchangeData Version="7.0.0.0" ConnectionIdentifier="{self.project_id}" ProjectKey="k" '
            f'ProjectPath="{fixture.config.project_path}" ProjectName="Synthetic"><References>'
            f'<Reference id="{self.A}"><ReferenceType>Book</ReferenceType><Title>Work A</Title></Reference>'
            f'<Reference id="{self.B}"><ReferenceType>Book</ReferenceType><Title>Work B</Title></Reference></References>'
            f'<ReferenceCategories><OnetoN>{self.A};{self.CAT_A}</OnetoN><OnetoN>{self.B};{self.CAT_B}</OnetoN>'
            '</ReferenceCategories></CitaviExchangeData>')
        path = self.base / "index.sqlite3"
        self.snapshot = snapshot.encode()
        build_index_from_snapshot(path, self.snapshot, allowed_roots=(self.base,))
        index = SnapshotIndex(path, allowed_roots=(self.base,), expected_project_matcher=lambda value: True)
        self.tools = Tools(FileClient(fixture.config), index=index)
        self.tools.list_categories_tree_live = lambda: {"data": {"categories": [
            {"id": self.CAT_A, "name": "Alpha"}, {"id": self.CAT_B, "name": "Beta"}]}}

    @staticmethod
    def field(reference_id, **reference):
        payload = json.dumps({"Entries": [{"ReferenceId": reference_id, "Reference": {"Title": "Work", **reference}}]})
        code = base64.b64encode(payload.encode()).decode()
        return f"<w:r><w:instrText>ADDIN CitaviPlaceholder{{{code}}}</w:instrText></w:r>"

    @staticmethod
    def heading(text, properties='<w:pStyle w:val="Heading1"/>'):
        return f"<w:p><w:pPr>{properties}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"

    def word(self, body, project_id=None, **parts):
        path = self.base / (uuid.uuid4().hex + ".docx")
        binding = "" if project_id == "" else (
            f'<property name="CitaviDocumentProperty_8"><v>{project_id or self.project_id}</v></property>')
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", f"<w:document {WORD}><w:body>{body}</w:body></w:document>")
            archive.writestr("word/styles.xml", self.STYLES)
            archive.writestr("docProps/custom.xml", f"<Properties>{binding}</Properties>")
            for name, content in parts.items():
                archive.writestr(f"word/{name}.xml", content)
        return path

    def diff(self, body, project_id=None, tool="plan_chapter_category_diff", **parts):
        data = getattr(self.tools, tool)(str(self.word(body, project_id, **parts)))["data"]
        if tool != "plan_chapter_category_diff":
            return data
        # The answer only summarises. The full plan is the file the tool wrote.
        plan = self.tools.chapter_store().plan(data["plan_id"])
        return {**data, "uncovered_citations": plan["uncovered_citations"],
                "unresolved_references": plan["unresolved_references"], "categories_to_create": plan["creates"],
                "assignments_diff": [{"reference_id": rid, "add": row["add"], "remove_category_ids": row["remove"]}
                                     for rid, row in plan["assignments"].items()]}

    def removed(self, result):
        return {row["reference_id"]: row["remove_category_ids"] for row in result["assignments_diff"] if row["remove_category_ids"]}


class N11CitationInTextBox(ChapterDiffCase):
    def test_overlooked_citations_never_lead_to_a_removal(self):
        # Only assignments the chapter sync made itself can be removed at all.
        self.tools.chapter_store().save_state({"categories": {}, "assignments": {self.B: [self.CAT_B]}})
        cited = "<w:p>" + self.field(self.B) + "</w:p>"
        box = "<w:p><w:r><w:pict><w:txbxContent>%s</w:txbxContent></w:pict></w:r></w:p>"
        start = self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>" + self.heading("Beta")
        self.assertEqual(self.removed(self.diff(start)), {self.B: [self.CAT_B]})
        self.assertEqual(self.removed(self.diff(start + box % "<w:p><w:r><w:t>Text only</w:t></w:r></w:p>")), {self.B: [self.CAT_B]})

        result = self.diff(start + box % cited)
        self.assertEqual(self.removed(result), {})
        self.assertTrue(result["removals_withheld"])
        self.assertEqual(result["uncovered_citations"], [{"location": "textbox", "note_id": "", "chapter_path": ["Beta"]}])

        header = f"<w:hdr {WORD}>{cited}</w:hdr>"
        result = self.diff(start, header1=header)
        self.assertEqual(self.removed(result), {})
        self.assertEqual([row["location"] for row in result["uncovered_citations"]], ["word/header1.xml"])

        # Word may split the field code over several runs, or keep it in one attribute.
        split = cited.replace("ADDIN CitaviPlaceholder", "ADDIN Citavi</w:instrText></w:r><w:r><w:instrText>Placeholder")
        simple = '<w:p><w:fldSimple w:instr="ADDIN CitaviPlaceholder{x}"/></w:p>'
        for part, content in (("footer1", split), ("comments", split), ("header2", simple)):
            with self.subTest(part=part):
                result = self.diff(start, **{part: f"<w:hdr {WORD}>{content}</w:hdr>"})
                self.assertEqual(self.removed(result), {})
                self.assertEqual([row["location"] for row in result["uncovered_citations"]], [f"word/{part}.xml"])

        anchor = '<w:p><w:r><w:footnoteReference w:id="5"/></w:r></w:p>'
        note = f'<w:footnotes {WORD}><w:footnote w:id="5">%s</w:footnote></w:footnotes>'
        result = self.diff(start + anchor, footnotes=note % (box % cited))
        self.assertEqual(self.removed(result), {})
        self.assertEqual(result["uncovered_citations"], [{"location": "textbox", "note_id": "5", "chapter_path": ["Beta"]}])
        result = self.diff(start + anchor + anchor, footnotes=note % cited)
        self.assertEqual(self.removed(result), {})
        self.assertTrue(result["removals_withheld"])


class N12WordProjectBinding(ChapterDiffCase):
    def test_other_project_is_refused(self):
        body = self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>"
        for project_id in ("t" + "9" * 35, ""):
            with self.subTest(project_id=project_id), self.assertRaises(BridgeError) as caught:
                self.diff(body, project_id=project_id)
            self.assertEqual(caught.exception.code, "word-project-binding-mismatch")

    def test_current_id_wins_over_the_outdated_one(self):
        old = str(uuid.UUID(int=99))
        for label, field in (("Id", self.field(old, Id=self.B)), ("StaticIds", self.field(old, Id=old, StaticIds=[self.B]))):
            with self.subTest(source=label):
                result = self.diff(self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>"
                                   + self.heading("Beta") + "<w:p>" + field + "</w:p>")
                self.assertEqual(result["assignments_diff"], [])
                self.assertFalse(result["removals_withheld"])

    def test_damaged_static_ids_are_reported_as_such(self):
        for static_ids in (123, self.B, {self.B: 1}, [5]):
            with self.subTest(static_ids=static_ids), self.assertRaises(BridgeError) as caught:
                self.diff(self.heading("Alpha") + "<w:p>" + self.field(self.A, StaticIds=static_ids) + "</w:p>")
            self.assertEqual(caught.exception.code, "malformed-citavi-placeholder")

    def test_unknown_or_ambiguous_title_is_named_and_changes_nothing(self):
        old = str(uuid.UUID(int=99))
        for label, field in (("unknown", self.field(old)), ("ambiguous", self.field(self.A, Id=self.B))):
            with self.subTest(case=label):
                result = self.diff(self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>"
                                   + self.heading("Beta") + "<w:p>" + field + "</w:p>")
                self.assertEqual(result["assignments_diff"], [])
                self.assertTrue(result["removals_withheld"])
                self.assertEqual([row["chapter_path"] for row in result["unresolved_references"]], [["Beta"]])


class N13BodyTextIsNoChapter(ChapterDiffCase):
    def test_outline_level_body_text(self):
        body = (self.heading("Contents", '<w:pStyle w:val="TOCHeading"/>') + self.heading("Alpha")
                + self.heading("Marked as body text", '<w:pStyle w:val="Heading1"/><w:outlineLvl w:val="9"/>')
                + "<w:p>" + self.field(self.A) + "</w:p>")
        listed = self.diff(body, tool="list_word_placeholders")
        self.assertEqual(listed["outline_paths"], [["Alpha"]])
        self.assertEqual(listed["placeholders"][0]["chapter_path"], ["Alpha"])

    def test_outline_levels_seven_to_nine(self):
        for level in (6, 7, 8):
            with self.subTest(level=level + 1):
                body = self.heading("Alpha") + self.heading("Deep", f'<w:pStyle w:val="Heading1"/><w:outlineLvl w:val="{level}"/>')
                self.assertEqual(self.diff(body, tool="list_word_placeholders")["outline_paths"], [["Alpha"]])


class N24HeadingText(ChapterDiffCase):
    def test_breaks_tabs_and_hyphens_lead_to_the_existing_category(self):
        for source, expected, category in (
            ("Erster Teil</w:t><w:br/><w:t>Grundlagen", "Erster Teil Grundlagen", "Erster Teil Grundlagen"),
            ("Erster Teil </w:t><w:cr/><w:t>Grundlagen", "Erster Teil Grundlagen", "Erster Teil  Grundlagen"),
            ("1.</w:t><w:tab/><w:t>Einleitung", "1. Einleitung", "1.\u00a0Einleitung"),
            ("E</w:t><w:noBreakHyphen/><w:t>Discovery", "E-Discovery", "E-Discovery"),
            # A heading copied from Word brings these characters along.
            ("E</w:t><w:noBreakHyphen/><w:t>Discovery", "E-Discovery", "E\u2011Discovery"),
            ("Daten</w:t><w:softHyphen/><w:t>schutz", "Datenschutz", "Daten\u00adschutz"),
        ):
            with self.subTest(source=source, category=category):
                self.tools.list_categories_tree_live = lambda: {"data": {"categories": [{"id": self.CAT_A, "name": category}]}}
                stops = '<w:pStyle w:val="Heading1"/><w:tabs><w:tab w:val="left" w:pos="567"/></w:tabs>'
                body = self.heading(source, stops) + "<w:p>" + self.field(self.A) + "</w:p>"
                result = self.diff(body)
                self.assertEqual((result["categories_to_create"], result["assignments_diff"]), ([], []))
                self.assertEqual(self.diff(body, tool="list_word_placeholders")["outline_paths"], [[expected]])
                plan = plan_chapters_bytes(self.word(body).read_bytes(), self.snapshot, {"heading_styles": ["Heading1"]})
                self.assertEqual(plan["categories"], [[expected]])
                below = self.heading("Neu", '<w:outlineLvl w:val="1"/>') + "<w:p>" + self.field(self.A) + "</w:p>"
                self.assertEqual(self.diff(body + below)["categories_to_create"], [[category, "Neu"]])


class N25NameAffixes(TempDirCase):
    def findings(self, *people):
        root = ET.Element("CitaviExchangeData", ConnectionIdentifier="cloud:" + CLOUD_ID)
        ET.SubElement(root, "References")
        persons = ET.SubElement(root, "Persons")
        for number, person in enumerate(people, 1):
            node = ET.SubElement(persons, "Person", id=str(uuid.UUID(int=number)))
            for name, value in zip(("FirstName", "LastName", "Prefix", "Suffix"), person):
                ET.SubElement(node, name).text = value
        path = self.base / f"{uuid.uuid4().hex}.sqlite3"
        build_index_from_snapshot(path, ET.tostring(root), allowed_roots=(self.base,))
        rows = run_project_check(SnapshotIndex(path, allowed_roots=(self.base,)), categories=["duplicate_person"])[1]["findings"]
        return [(row["subcategory"], [uuid.UUID(i).int for i in row["ids"]]) for row in rows]

    def test_different_affixes_are_only_similar(self):
        for people, expected in (
            ((("Karl", "Meier", "", "sen."), ("Karl", "Meier", "", "jun.")), [("different-affix", [1, 2])]),
            ((("Hans", "Müller", "von", ""), ("Hans", "Müller", "", "")), [("different-affix", [1, 2])]),
            ((("K.", "Meier", "", "sen."), ("Karl", "Meier", "", "jun.")), [("different-affix", [1, 2])]),
            ((("Karl", "Meier", "", "sen."), ("Karl", "Meier", "", "Sen")), [("exact-normalized", [1, 2])]),
            ((("K.", "Meier", "von", ""), ("Karl", "Meier", "Von", "")), [("initial-vs-full", [1, 2])]),
            ((("Karl", "Meier", "", "sen."), ("Karl", "Meier", "", "sen."), ("Karl", "Meier", "", "jun.")),
             [("exact-normalized", [1, 2]), ("different-affix", [1, 2, 3])]),
            ((("Karl", "Meier", "", "sen."), ("Anna", "Meier", "", "jun.")), []),
        ):
            with self.subTest(people=people):
                self.assertEqual(self.findings(*people), expected)


class N26UnreadableIdentifiers(TempDirCase):
    ISBN, OTHER = "9783161484100", "9780306406157"

    def compare(self, first, second):
        index = snapshot_index(self.base, [{"ReferenceType": "Book", "Title": f"Titel {n}", **fields}
                                           for n, fields in enumerate((first, second))])
        found_control, found = index.find_duplicates_in_index()
        check_control, check = run_project_check(index, categories=["duplicate"])
        gaps = [row for part in check["summary"].get("incomplete_checks", []) for row in part["items"]]
        self.assertEqual(found.get("unreadable_identifiers", []), gaps)
        for part in (found_control, check_control, check["summary"]):
            self.assertEqual(part.get("coverage_complete", True), not gaps)
        self.assertFalse(found_control["truncated"] or check_control["truncated"])
        self.assertEqual(len(found["candidates"]), len(check["findings"]))
        return len(found["candidates"]), [(uuid.UUID(row["id"]).int, row["field"], row["value"]) for row in gaps]

    def test_additions_and_labels_do_not_hide_a_duplicate(self):
        for value in ("978-3-16-148410-0 (Print)", "978-3-16-148410-0 (Print, geb.)", "ISBN 978\u20113\u201116\u2011148410\u20110",
                      "978-0-306-40615-7 (Print) 978-3-16-148410-0 (eBook)", "Print: 0-306-40615-2 / Online: 978 3 16 148410 0",
                      "ISBN-10 3-16-148410-X (kart.), 2. Aufl."):
            with self.subTest(isbn=value):
                self.assertEqual(self.compare({"ISBN": self.ISBN}, {"ISBN": value}), (1, []))
        for value in ("DOI 10.1000/xyz.1", "doi: 10.1000/XYZ.1", "DOI10.1000/xyz.1", "doi.org/10.1000/xyz.1",
                      "DOI: https://doi.org/10.1000/xyz.1", "https://www.doi.org/10.1000/xyz.1"):
            with self.subTest(doi=value):
                self.assertEqual(self.compare({"DOI": "10.1000/xyz.1"}, {"DOI": value}), (1, []))

    def test_unreadable_values_are_named(self):
        for field, value in (("ISBN", "978-3-16-148410-1 (Print)"), ("ISBN", "978-3-16-14841"), ("ISBN", "unbekannt"),
                             ("DOI", "beim Verlag"), ("DOI", "10.1000/xyz.1 und 10.1000/xyz.2")):
            with self.subTest(value=value):
                self.assertEqual(self.compare({field: value}, {}), (0, [(1, field, value)]))
        mixed = self.ISBN + "; 978-0-306-40615 (Online)"
        self.assertEqual(self.compare({"ISBN": self.ISBN}, {"ISBN": mixed}), (1, [(2, "ISBN", mixed)]))


class ImportReadsIdentifiersLikeTheDuplicateSearch(TempDirCase):
    def test_import_finds_the_same_identifier_in_another_spelling(self):
        index = snapshot_index(self.base, [
            {"ReferenceType": "JournalArticle", "Title": "Aufsatz", "DOI": "https://doi.org/10.1000/XYZ.1"},
            {"ReferenceType": "Book", "Title": "Buch", "ISBN": "978-3-16-148410-0 (Print)"},
            {"ReferenceType": "Book", "Title": "Unlesbar", "DOI": "beim Verlag", "ISBN": "978-3-16-14841"},
        ])
        for fields, expected in (
            ({"Doi": "10.1000/xyz.1"}, [(1, "doi")]),
            ({"Doi": "doi: 10.1000/xyz.1"}, [(1, "doi")]),
            ({"Isbn": "3-16-148410-X"}, [(2, "isbn")]),
            ({"Isbn": "9783161484100"}, [(2, "isbn")]),
            # An unreadable value was found before when it was spelled the same, and still is.
            ({"Doi": "Beim Verlag"}, [(3, "doi")]),
            ({"Isbn": "978316 14841"}, [(3, "isbn")]),
            ({"Doi": "10.1000/xyz.2", "Isbn": "9780306406157"}, []),
        ):
            with self.subTest(fields=fields):
                hits = index.find_import_duplicates([{"fields": {"Title": "Neu", **fields}}])
                self.assertEqual([(uuid.UUID(m["id"]).int, m["match_by"]) for hit in hits for m in hit["matches"]], expected)


class N27ChapterDiffNeedsTheIndex(ChapterDiffCase):
    def plan(self):
        body = self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>"
        return invoke(self.tools, "plan_chapter_category_diff", word_path=str(self.word(body)))

    def test_missing_index_is_an_error(self):
        self.tools.list_categories_tree_live = lambda: self.fail("no request without an index")
        for index in (None, SnapshotIndex(self.base / "missing.sqlite3", allowed_roots=(self.base,))):
            with self.subTest(index=index):
                self.tools.index = index
                control = self.plan()["control"]
                self.assertEqual((control["code"], control["outcome"]), ("index-not-built", "rejected-before-publication"))
                self.assertIn("sync_index", control["hint"])

    def test_age_of_the_index_is_reported(self):
        control = self.plan()["control"]
        self.assertLess(control["index_age_seconds"], 600)
        self.assertNotIn("index_stale", control)
        old = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(timespec="seconds")
        connection = sqlite3.connect(self.base / "index.sqlite3")
        connection.execute("UPDATE meta SET value = ? WHERE key = 'indexed_utc'", (old,))
        connection.commit()
        connection.close()
        control = self.plan()["control"]
        self.assertEqual((control["outcome"], control["index_stale"], control["index_indexed_utc"]), ("success", True, old))
        self.assertIn("ca. 30.0 Stunden alt", control["index_stale_warning"])


class SmallRemarks(TempDirCase):
    def test_cite_key_uses_the_institution(self):
        for fields, key in (
            ({"reference_type": "Book", "organizations": "Bundesamt, Abteilung Nord; Agentur"}, "BundesamtAbteilungNord2024"),
            ({"reference_type": "CourtDecision", "organizations": "Bundesgericht"}, "Bundesgericht2024"),
            ({"reference_type": "Book", "authors": "Muster, Anna", "organizations": "Bundesamt"}, "Muster2024"),
            ({"reference_type": "Book"}, "ref2024"),
        ):
            with self.subTest(key=key):
                self.assertIn("{" + key + ",", format_bibtex([{"id": "1", "title": "T", "year": "2024", **fields}]))

    def test_quoted_value_ending_in_a_backslash(self):
        for source, title in ((r'"C:\Ordner\"', "C:\\Ordner\\"), (r'"M\"uller, A"', "Müller, A"), (r'"A \\"', "A")):
            for rest in (', year = "2024"', ', year = {2024}', ',\n  year="2024", isbn = "1"', ', year = 2024, place = "Bern"'):
                with self.subTest(source=source, rest=rest):
                    fields = parse_bibtex_entries("@book{a, title = " + source + rest + "}")[0]["fields"]
                    self.assertEqual((fields["Title"], fields["Year"]), (title, "2024"))


class ForeignWordFile(ChapterDiffCase):
    def test_project_binding_comes_first(self):
        damaged = self.heading("Alpha") + "<w:p>" + self.field(self.A, StaticIds=123) + "</w:p>"
        for project_id, code in (("t" + "9" * 35, "word-project-binding-mismatch"), (None, "malformed-citavi-placeholder")):
            with self.subTest(code=code), self.assertRaises(BridgeError) as caught:
                self.diff(damaged, project_id=project_id)
            self.assertEqual(caught.exception.code, code)


class N9UndoneSeries(unittest.TestCase):
    def test_reply_names_the_series(self):
        first, second = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
        for attrs, expected in (
            ({}, {}),
            ({"seriesTitleId": first, "seriesCreated": "true"}, {"series_title_id": first, "series_created": True}),
            ({"removedSeriesTitleId": first}, {"removed_series_title_ids": [first]}),
            ({"removedSeriesTitleIds": f"{first},{second}"}, {"removed_series_title_ids": [first, second]}),
            ({"remainingSeriesTitleId": first}, {"remaining_series_title_ids": [first]}),
            ({"remainingSeriesTitleIds": f"{first},{second}"}, {"remaining_series_title_ids": [first, second]}),
        ):
            with self.subTest(attrs=attrs):
                self.assertEqual(write_transport._series_details(ET.Element("result", attrs)), expected)


if __name__ == "__main__":
    unittest.main()
