"""Unit and MCP integration tests for Stufe 2b-3 toolsets (search, knowledge, analysis) & citability."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from mcp import Client

from citavi_bridge_mcp.citability import check_citability
from citavi_bridge_mcp.index import build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.server import create_server
from citavi_bridge_mcp.toolsets import READONLY_TOOLSETS, parse_toolsets
from fixtures import Fixture, RID
from test_index import CAT1, CAT2, KI1, R1, R2, R3, SAMPLE_SNAPSHOT


class ToolsetParserTests(unittest.TestCase):
    def test_defaults_and_aliases(self):
        self.assertEqual(parse_toolsets(""), ("core",))
        self.assertEqual(parse_toolsets(None, env={}), ("core",))
        self.assertEqual(parse_toolsets("search,analysis"), ("core", "search", "analysis"))
        self.assertEqual(parse_toolsets("all-readonly"), READONLY_TOOLSETS)
        with self.assertRaises(BridgeError) as ctx:
            parse_toolsets("search,nonexistent")
        self.assertEqual(ctx.exception.code, "invalid-toolset-configuration")


class CitabilityTests(unittest.TestCase):
    SAMPLE_TEXT = (
        "Abstract\n"
        "Diese Zusammenfassung beschreibt die Methode im Ueberblick.\n\n"
        "1. Einleitung\n"
        "Die eigene empirische Untersuchung zeigt eine deutliche Verbesserung der Genauigkeit.\n"
        "Bereits fruehere Arbeiten betonten diesen Zusammenhang (Mueller, 2020, S. 12).\n"
        "Auch in der Literatur wird dies hervorgehoben [4, 5].\n"
        "Vgl. Weber fuer weitere Details zur Methodik.\n"
        "Ein weiterer Punkt folgt aus der Fussnote.¹\n\n"
        "Literaturverzeichnis\n"
        "Mueller, A. (2020). Grundlagen der Analyse. Berlin.\n"
    )

    def test_direct_main_text_is_citable(self):
        res = check_citability(
            self.SAMPLE_TEXT,
            "Die eigene empirische Untersuchung zeigt eine deutliche Verbesserung der Genauigkeit.",
        )
        self.assertTrue(res["found_in_text"])
        self.assertEqual(res["section"], "main_text")
        self.assertTrue(res["in_main_text"])
        self.assertFalse(res["has_secondary_citations"])
        self.assertTrue(res["citable_directly"])

    def test_abstract_and_bibliography_flagged(self):
        abs_res = check_citability(self.SAMPLE_TEXT, "Diese Zusammenfassung beschreibt die Methode im Ueberblick.")
        self.assertEqual(abs_res["section"], "front_matter_or_abstract")
        self.assertFalse(abs_res["in_main_text"])
        self.assertFalse(abs_res["citable_directly"])

        bib_res = check_citability(self.SAMPLE_TEXT, "Mueller, A. (2020). Grundlagen der Analyse.")
        self.assertEqual(bib_res["section"], "references_or_bibliography")
        self.assertFalse(bib_res["in_main_text"])
        self.assertFalse(bib_res["citable_directly"])

    def test_secondary_citation_markers_detected(self):
        for passage in (
            "Bereits fruehere Arbeiten betonten diesen Zusammenhang (Mueller, 2020, S. 12).",
            "Auch in der Literatur wird dies hervorgehoben [4, 5].",
            "Vgl. Weber fuer weitere Details zur Methodik.",
            "Ein weiterer Punkt folgt aus der Fussnote.¹",
        ):
            with self.subTest(passage=passage):
                res = check_citability(self.SAMPLE_TEXT, passage)
                self.assertTrue(res["has_secondary_citations"])
                self.assertFalse(res["citable_directly"])
                self.assertTrue(res["secondary_markers"])


class ServerToolset2bTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-ts2b-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve())
        self.addCleanup(self.fixture.close)

    def _rich_snapshot(self) -> bytes:
        # Match fixture's project_path so snapshot validation accepts SAMPLE_SNAPSHOT.
        return SAMPLE_SNAPSHOT.replace(
            b"cloud:testproject123456789012345678901234",
            self.fixture.config.project_path.encode("utf-8"),
        )

    def _responder(self, cmd: ET.Element):
        op = cmd.get("operation")
        req_id = cmd.attrib["requestId"]
        res = self.fixture.response(cmd)
        if op == "snapshot":
            snap_path = self.fixture.session / f"{req_id}.snapshot.xml"
            snap_path.write_bytes(self._rich_snapshot())
            res.set("file", str(snap_path))
        elif op == "list-categories-tree":
            res.set("totalCategories", "1")
            ET.SubElement(res, "category", id=CAT1, name="Grundlagen", classification="1", referenceCount="2", knowledgeItemCount="1")
        elif op == "list-knowledge-items":
            res.set("scope", "reference")
            res.set("total", "1")
            ki = ET.SubElement(res, "knowledgeItem", id=KI1, knowledgeItemType="ReferenceQuotation",
                               quotationType="DirectQuotation", coreStatementUpdateType="Automatic",
                               pageRange="14", referenceId=R1, categoryIds=CAT2, keywordIds="", groupIds="")
            ET.SubElement(ki, "coreStatement").text = "Live-Kernaussage"
            ET.SubElement(ki, "text").text = "Live-Zitat"
        elif op == "list-organizer":
            res.set("categoryId", CAT2)
            res.set("categoryName", "Datenschutz")
            res.set("autoSort", "false")
            res.set("total", "1")
            it = ET.SubElement(res, "item", position="0", id=KI1, knowledgeItemType="ReferenceQuotation",
                               quotationType="DirectQuotation", referenceId=R1, pageRange="14")
            ET.SubElement(it, "coreStatement").text = "Geordnet"
        elif op == "list-project-entities":
            res.set("kind", cmd.get("kind", ""))
            res.set("total", "1")
            ET.SubElement(res, "person", id=str(uuid.UUID(int=55)), lastName="Mueller", firstName="Anna", fullName="Mueller, Anna")
        elif op == "export-ris":
            ris = b"TY  - JOUR\r\nTI  - Datenschutzrecht\r\nER  - \r\n"
            dest = self.fixture.session / f"{req_id}.export.ris"
            dest.write_bytes(ris)
            res.set("file", str(dest))
            res.set("sha256", hashlib.sha256(ris).hexdigest())
            res.set("byteLength", str(len(ris)))
            res.set("referenceCount", "1")
        elif op == "find-citavi-duplicates":
            res.set("groupCount", "1")
            ET.SubElement(res, "duplicateGroup", referenceId=R1, duplicateIds=R3)
        elif op == "render-bibliography":
            res.set("styleId", cmd.get("styleId"))
            res.set("state", "rendered")
            res.set("hasCompilationErrors", "false")
            for rid in cmd.get("referenceIds").split(","):
                entry = ET.SubElement(res, "entry", referenceId=rid)
                ET.SubElement(entry, "run", format="Italic, SmallCaps").text = "Test <&>"
        elif op == "get-citation-style":
            res.set("activeStyleId", str(uuid.UUID(int=77)))
            res.set("activeStyleName", "Basis-Stil")
            res.set("knownCount", "1")
            ET.SubElement(res, "style", id=str(uuid.UUID(int=77)), name="Basis-Stil")
        elif op == "lookup-identifier":
            res.set("identifier", cmd.get("identifier", ""))
            res.set("identifierType", "Doi")
            res.set("projectMutated", "false")
            res.set("found", "true")
            res.set("duplicateMatchIds", R1)
            cand = ET.SubElement(res, "candidate", referenceType="JournalArticle")
            ET.SubElement(cand, "Title").text = "Lookup-Ergebnis"
            ET.SubElement(cand, "author", lastName="Mueller", firstName="Anna")
        else:
            self.fixture.normal(cmd)
            return
        self.fixture.send(cmd, res)

    async def test_search_knowledge_analysis_live_and_indexed_end_to_end(self):
        self.fixture.start(self._responder)
        server = create_server(self.fixture.config, toolsets="search,knowledge,analysis")
        async with Client(server) as client:
            listing = await client.list_tools()
            names = {t.name for t in listing.tools}
            self.assertTrue({
                "bridge_status", "sync_index", "index_status",
                "search_references", "get_reference_detail", "list_project_entities", "export_ris",
                "search_knowledge_items", "list_knowledge_items", "list_categories_tree",
                "list_uncategorized", "list_organizer", "list_tasks", "list_reference_links",
                "find_duplicates", "audit_citation_readiness", "check_citability",
                "get_citation_style", "lookup_identifier",
            }.issubset(names))
            for tool in listing.tools:
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertIsNotNone(tool.output_schema)

            # Sync local index from live bridge snapshot
            synced = await client.call_tool("sync_index", {})
            self.assertFalse(synced.is_error, synced.content)
            self.assertEqual(synced.structured_content["data"]["reference_count"], 4)

            # Indexed search & detail
            found = await client.call_tool("search_references", {"query": "Datenschutzrecht", "year": "2023"})
            self.assertFalse(found.is_error)
            self.assertEqual(found.structured_content["control"]["readScope"], "local-sqlite-index")
            self.assertEqual(found.structured_content["data"]["references"][0]["id"], R1)

            detail = await client.call_tool("get_reference_detail", {"reference_id": R1})
            self.assertEqual(len(detail.structured_content["data"]["knowledge_items"]), 1)

            # Live bridge calls
            ki_live = await client.call_tool("list_knowledge_items", {"reference_id": R1})
            self.assertFalse(ki_live.is_error)
            self.assertEqual(ki_live.structured_content["data"]["knowledge_items"][0]["core_statement"], "Live-Kernaussage")

            org = await client.call_tool("list_organizer", {"category_id": CAT2})
            self.assertEqual(org.structured_content["data"]["items"][0]["position"], 0)

            ris = await client.call_tool("export_ris", {"name": "test-ris", "reference_ids": [R1]})
            self.assertFalse(ris.is_error)
            self.assertTrue(Path(ris.structured_content["data"]["path"]).is_file())

            dups_live = await client.call_tool("find_duplicates", {"source": "live"})
            self.assertEqual(dups_live.structured_content["data"]["duplicate_groups"][0]["reference_id"], R1)

            preview = await client.call_tool("render_bibliography", {"reference_ids": [R1, R3], "style_id": str(uuid.UUID(int=77))})
            rows = preview.structured_content["data"]["entries"]
            self.assertEqual([x["reference_id"] for x in rows], [R1, R3])
            self.assertTrue(rows[0]["runs"][0]["small_caps"] and rows[0]["runs"][0]["italic"])
            self.assertEqual(rows[0]["runs"][0]["text"], "Test <&>")
            duplicate = await client.call_tool("render_bibliography", {"reference_ids": [R1, R1], "style_id": str(uuid.UUID(int=77))})
            self.assertTrue(duplicate.is_error)
            style = await client.call_tool("get_citation_style", {})
            self.assertEqual(style.structured_content["data"]["active_style_name"], "Basis-Stil")

            lookup = await client.call_tool("lookup_identifier", {"identifier": "10.1000/dsgvo.2023"})
            self.assertTrue(lookup.structured_content["control"]["found"])
            self.assertFalse(lookup.structured_content["control"]["project_mutated"])

            # Strict contract rejects unknown args and invalid source with zero new requests
            before = len(self.fixture.requests)
            bad = await client.call_tool("search_references", {"unknown": "x"})
            self.assertTrue(bad.is_error)
            self.assertEqual(bad.structured_content["control"]["code"], "unknown-tool-arguments")
            bad_src = await client.call_tool("list_categories_tree", {"source": "evil"})
            self.assertTrue(bad_src.is_error)
            self.assertEqual(bad_src.structured_content["control"]["code"], "invalid-data-source")
            self.assertEqual(len(self.fixture.requests), before)

    async def test_offline_index_tools_work_even_when_citavi_macro_is_closed(self):
        idx_dir = Path(self.temp.name).resolve() / "Index"
        idx_path = idx_dir / "citavi-index.sqlite3"
        build_index_from_snapshot(idx_path, self._rich_snapshot(), allowed_roots=(idx_dir,))

        def no_session():
            raise BridgeError("no-active-bridge-session", session=None)

        server = create_server(
            no_session,
            session_getter=lambda: None,
            toolsets="search,knowledge,analysis",
            index_path=idx_path,
            index_allowed_roots=(idx_dir,),
            index_project_matcher=self.fixture.config.same_snapshot_project,
        )
        async with Client(server) as client:
            # Live bridge tool fails gracefully with German hint
            st = await client.call_tool("bridge_status", {})
            self.assertTrue(st.is_error)
            self.assertEqual(st.structured_content["control"]["code"], "no-active-bridge-session")
            self.assertIn("hint", st.structured_content["control"])

            # All offline index & local tools succeed with session=None!
            idx_st = await client.call_tool("index_status", {})
            self.assertFalse(idx_st.is_error)
            self.assertTrue(idx_st.structured_content["data"]["exists"])
            self.assertIsNone(idx_st.structured_content["control"]["session"])
            self.assertEqual(idx_st.structured_content["control"]["data_freshness"], "snapshot-index-not-live")

            sr = await client.call_tool("search_references", {"query": "Methodik"})
            self.assertFalse(sr.is_error)
            self.assertEqual(sr.structured_content["data"]["references"][0]["id"], R2)

            uncat = await client.call_tool("list_uncategorized", {"kind": "references"})
            self.assertEqual(uncat.structured_content["control"]["total"], 2)

            audit = await client.call_tool("audit_citation_readiness", {})
            self.assertEqual(audit.structured_content["data"]["ready_count"], 2)

            dups = await client.call_tool("find_duplicates", {"source": "index"})
            self.assertEqual(dups.structured_content["control"]["candidate_count"], 1)

            cite = await client.call_tool("check_citability", {
                "full_text": "1. Einleitung\nEin klarer eigener Befund ohne fremdes Zitat.",
                "passage": "Ein klarer eigener Befund ohne fremdes Zitat.",
            })
            self.assertFalse(cite.is_error)
            self.assertTrue(cite.structured_content["data"]["citable_directly"])


if __name__ == "__main__":
    unittest.main()
