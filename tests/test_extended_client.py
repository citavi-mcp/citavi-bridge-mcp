"""Unit tests for bruecke-10.1 extended read-only FileClient operations (Stufe 2b-1)."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from citavi_bridge_mcp.client import (
    ALL_READ_OPERATIONS,
    EXTENDED_READ_OPERATIONS,
    PROJECT_ENTITY_KINDS,
    READ_OPERATIONS,
    FileClient,
)
from citavi_bridge_mcp.safety import BridgeError
from fixtures import Fixture, RID

CAT_ID = "22222222-2222-2222-2222-222222222222"
LOC_ID = "33333333-3333-3333-3333-333333333333"
KI_ID = "44444444-4444-4444-4444-444444444444"


class ExtendedClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-ext-client-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = Fixture(Path(self.temp.name).resolve())
        self.addCleanup(self.fixture.close)
        self.client = FileClient(self.fixture.config)
        self.fixture.callback = self._handle
        self.tamper_sha = False
        self.escape_path = False

    def _handle(self, cmd: ET.Element):
        op = cmd.get("operation")
        res = self.fixture.response(cmd)
        req_id = cmd.attrib["requestId"]
        if op == "list-categories-tree":
            res.set("totalCategories", "2")
            root_cat = ET.SubElement(
                res, "category", id=CAT_ID, name="Kapitel 1",
                classification="1", referenceCount="3", knowledgeItemCount="1",
            )
            ET.SubElement(
                root_cat, "category", id=str(uuid.UUID(int=9)), name="Unterkapitel 1.1",
                classification="1.1", referenceCount="1", knowledgeItemCount="0",
            )
        elif op == "list-knowledge-items":
            scope = "thoughts" if cmd.get("kind") == "thoughts" else "reference"
            res.set("scope", scope)
            res.set("total", "1")
            if scope == "reference":
                res.set("referenceId", cmd.get("id", ""))
            ki = ET.SubElement(
                res, "knowledgeItem", id=KI_ID, knowledgeItemType="ReferenceQuotation",
                quotationType="DirectQuotation", coreStatementUpdateType="Automatic",
                pageRange="12-13", referenceId="" if scope == "thoughts" else cmd.get("id", ""),
                categoryIds=CAT_ID, keywordIds="", groupIds="",
            )
            ET.SubElement(ki, "coreStatement").text = "Kernaussage"
            ET.SubElement(ki, "text").text = "Woertliches Zitat"
        elif op == "list-organizer":
            res.set("categoryId", cmd.get("id", ""))
            res.set("categoryName", "Kapitel 1")
            res.set("autoSort", "false")
            res.set("total", "1")
            item = ET.SubElement(
                res, "item", position="0", id=KI_ID, knowledgeItemType="ReferenceQuotation",
                quotationType="DirectQuotation", referenceId=RID, pageRange="12",
            )
            ET.SubElement(item, "coreStatement").text = "Geordneter Eintrag"
        elif op == "list-project-entities":
            kind = cmd.get("kind", "")
            res.set("kind", kind)
            res.set("total", "1")
            if kind == "persons":
                ET.SubElement(res, "person", id=str(uuid.UUID(int=10)), lastName="Mueller", firstName="Anna", fullName="Mueller, Anna")
            elif kind == "tasks":
                t = ET.SubElement(res, "task", id=str(uuid.UUID(int=11)), name="Pruefen", referenceId=RID, state="Open", importance="High", dueDate="", assignedTo="")
                ET.SubElement(t, "notes").text = "Notiz"
            else:
                ET.SubElement(res, "item", id=str(uuid.UUID(int=12)), name="Eintrag")
        elif op == "render-bibliography":
            res.set("styleId", cmd.get("styleId"))
            res.set("state", "rendered")
            res.set("hasCompilationErrors", "false")
            for rid in cmd.get("referenceIds").split(","):
                entry = ET.SubElement(res, "entry", referenceId=rid)
                ET.SubElement(entry, "run", format="Italic, SmallCaps").text = "Sample"
        elif op == "get-citation-style":
            res.set("activeStyleId", str(uuid.UUID(int=20)))
            res.set("activeStyleName", "Citavi Basis-Stil")
            res.set("knownCount", "1")
            ET.SubElement(res, "style", id=str(uuid.UUID(int=20)), name="Citavi Basis-Stil")
        elif op == "find-citavi-duplicates":
            res.set("groupCount", "1")
            ET.SubElement(res, "duplicateGroup", referenceId=RID, duplicateIds=str(uuid.UUID(int=30)))
        elif op == "lookup-identifier":
            res.set("identifier", cmd.get("identifier", ""))
            res.set("identifierType", cmd.get("identifierType", "Doi"))
            res.set("projectMutated", "false")
            res.set("found", "true")
            res.set("duplicateMatchIds", "")
            cand = ET.SubElement(res, "candidate", referenceType="JournalArticle")
            ET.SubElement(cand, "Title").text = "Lookup Titel"
            ET.SubElement(cand, "author", lastName="Schmidt", firstName="Eva")
        elif op == "export-ris":
            payload = b"TY  - JOUR\r\nTI  - Beispiel\r\nER  - \r\n"
            dest = (self.fixture.output / "escape.ris") if self.escape_path else (self.fixture.session / f"{req_id}.export.ris")
            dest.write_bytes(payload)
            digest = "0" * 64 if self.tamper_sha else hashlib.sha256(payload).hexdigest()
            res.set("file", str(dest))
            res.set("sha256", digest)
            res.set("byteLength", str(len(payload)))
            res.set("referenceCount", "1")
        elif op == "list-attachments":
            res.set("referenceId", cmd.get("id", ""))
            res.set("count", "1")
            att = ET.SubElement(
                res, "attachment", locationId=LOC_ID, locationType="ElectronicAddress",
                linkedResourceType="AttachmentRemote", storage="cloud",
                originalName="paper.pdf", cached="false",
            )
            ET.SubElement(att, "notes").text = "Volltext"
        elif op == "export-attachment":
            payload = b"%PDF-1.7\n%mock\n"
            dest = (self.fixture.output / "escape.pdf") if self.escape_path else (self.fixture.session / f"{req_id}.attachment.pdf")
            dest.write_bytes(payload)
            digest = "0" * 64 if self.tamper_sha else hashlib.sha256(payload).hexdigest()
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("storage", "cloud")
            res.set("originalName", "paper.pdf")
            res.set("cacheTriggered", "true")
            res.set("file", str(dest))
            res.set("sha256", digest)
            res.set("byteLength", str(len(payload)))
        elif op == "pdf-extract-text":
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("totalPages", "10")
            res.set("startPage", cmd.get("startPage", "1"))
            res.set("endPage", cmd.get("endPage", "2"))
            res.set("truncated", "false")
            p1 = ET.SubElement(res, "page", number="1", label="i")
            p1.text = "Vorwort"
            p2 = ET.SubElement(res, "page", number="2", label="1")
            p2.text = "Haupttext Abschnitt 1"
        elif op == "pdf-search-text":
            res.set("referenceId", cmd.get("id", ""))
            res.set("locationId", cmd.get("locationId", ""))
            res.set("matchCount", "1")
            m = ET.SubElement(res, "match", index="0", page="2", quads="2:10,20,100,32")
            ET.SubElement(m, "text").text = cmd.get("query", "")
            ET.SubElement(m, "ambient").text = "... Kontext um Suchtreffer ..."
        else:
            res.set("ok", "false")
            ET.SubElement(res, "error").text = f"unexpected op: {op}"
        self.fixture.send(cmd, res)

    def test_operation_allowlists_are_strictly_readonly(self):
        self.assertEqual(READ_OPERATIONS, frozenset({"status", "list", "get-field", "snapshot"}))
        self.assertEqual(EXTENDED_READ_OPERATIONS, frozenset({
            "list-categories-tree", "list-knowledge-items", "list-organizer", "list-project-entities",
            "get-citation-style", "render-bibliography", "find-citavi-duplicates", "lookup-identifier",
            "export-ris", "list-attachments", "export-attachment", "pdf-index-catalog",
            "pdf-extract-text", "pdf-search-text",
        }))
        self.assertEqual(ALL_READ_OPERATIONS, READ_OPERATIONS | EXTENDED_READ_OPERATIONS)
        for forbidden in ("apply-batch", "save", "prepare-write-plan", "apply-write-plan",
                          "create-knowledge-item", "delete-reference", "undo"):
            with self.subTest(op=forbidden):
                with self.assertRaises(BridgeError) as ctx:
                    self.client.request(forbidden)
                self.assertEqual(ctx.exception.code, "operation-not-readonly")
                with self.assertRaises(BridgeError) as ctx2:
                    self.client._execute_read(forbidden, {})
                self.assertEqual(ctx2.exception.code, "operation-not-readonly")
        self.assertEqual(self.fixture.requests, [])

    def test_all_twelve_extended_read_operations_succeed(self):
        self.fixture.start(self._handle)
        res, _ = self.client.list_categories_tree()
        self.assertEqual(res.get("totalCategories"), "2")

        res, _ = self.client.list_knowledge_items(reference_id=RID, offset=0, limit=10)
        self.assertEqual(res.get("scope"), "reference")
        res, _ = self.client.list_knowledge_items(thoughts=True, offset=0, limit=10)
        self.assertEqual(res.get("scope"), "thoughts")

        res, _ = self.client.list_organizer(CAT_ID)
        self.assertEqual(res.get("categoryId"), CAT_ID)

        for kind in sorted(PROJECT_ENTITY_KINDS):
            res, _ = self.client.list_project_entities(kind, offset=0, limit=25)
            self.assertEqual(res.get("kind"), kind)

        res, _ = self.client.get_citation_style(limit=50)
        self.assertEqual(res.get("activeStyleName"), "Citavi Basis-Stil")
        res, _ = self.client.render_bibliography([RID], res.get("activeStyleId"))
        self.assertEqual(res.find("entry").get("referenceId"), RID)
        self.assertEqual(res.find("entry/run").get("format"), "Italic, SmallCaps")

        res, _ = self.client.find_citavi_duplicates(limit=20)
        self.assertEqual(res.get("groupCount"), "1")
        res, _ = self.client.find_citavi_duplicates(reference_id=RID, limit=20)
        self.assertEqual(res.get("groupCount"), "1")

        res, _ = self.client.lookup_identifier("10.1000/test", identifier_type="Doi")
        self.assertEqual(res.get("found"), "true")
        self.assertEqual(res.get("projectMutated"), "false")

        ris_bytes, ris_res, _ = self.client.export_ris(reference_ids=[RID])
        self.assertIn(b"TY  - JOUR", ris_bytes)
        self.assertEqual(ris_res.get("referenceCount"), "1")

        res, _ = self.client.list_attachments(RID)
        self.assertEqual(res.get("count"), "1")

        att_bytes, att_res, _ = self.client.export_attachment(RID, LOC_ID, trigger_cache=True)
        self.assertTrue(att_bytes.startswith(b"%PDF-1.7"))
        self.assertEqual(att_res.get("cacheTriggered"), "true")

        res, _ = self.client.pdf_extract_text(RID, LOC_ID, start_page=1, end_page=2)
        pages = list(res)
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0].get("label"), "i")
        self.assertEqual(pages[1].get("label"), "1")

        res, _ = self.client.pdf_search_text(RID, LOC_ID, "Suchtreffer", start_page=1, end_page=5, limit=10)
        self.assertEqual(res.get("matchCount"), "1")

    def test_validation_rejects_bad_arguments_before_publication(self):
        cases = [
            ("invalid-knowledge-item-scope", lambda: self.client.list_knowledge_items()),
            ("invalid-knowledge-item-scope", lambda: self.client.list_knowledge_items(reference_id=RID, thoughts=True)),
            ("invalid-knowledge-item-scope", lambda: self.client.list_knowledge_items(reference_id="not-a-uuid")),
            ("invalid-category-id", lambda: self.client.list_organizer("not-a-uuid")),
            ("invalid-entity-kind", lambda: self.client.list_project_entities("deleteAll")),
            ("invalid-reference-ids", lambda: self.client.render_bibliography([], RID)),
            ("invalid-reference-ids", lambda: self.client.render_bibliography([RID] * 51, RID)),
            ("invalid-style-id", lambda: self.client.render_bibliography([RID], "style.ccs")),
            ("invalid-limit", lambda: self.client.get_citation_style(limit=0)),
            ("invalid-limit", lambda: self.client.get_citation_style(limit=True)),
            ("invalid-reference-id", lambda: self.client.find_citavi_duplicates(reference_id="bad")),
            ("invalid-identifier", lambda: self.client.lookup_identifier("   ")),
            ("invalid-identifier-type", lambda: self.client.lookup_identifier("10.1/x", identifier_type="Evil")),
            ("invalid-reference-ids", lambda: self.client.export_ris(reference_ids=[])),
            ("invalid-reference-ids", lambda: self.client.export_ris(reference_ids=["bad"])),
            ("invalid-boolean-flag", lambda: self.client.list_attachments(RID, allow_linked="true")),  # type: ignore[arg-type]
            ("page-range-too-large", lambda: self.client.pdf_extract_text(RID, LOC_ID, start_page=1, end_page=26)),
            ("invalid-page-range", lambda: self.client.pdf_extract_text(RID, LOC_ID, start_page=5, end_page=4)),
            ("invalid-page-range", lambda: self.client.pdf_extract_text(RID, LOC_ID, start_page=0, end_page=1)),
            ("invalid-search-query", lambda: self.client.pdf_search_text(RID, LOC_ID, "")),
            ("invalid-limit", lambda: self.client.pdf_search_text(RID, LOC_ID, "abc", limit=51)),
        ]
        for expected_code, fn in cases:
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(BridgeError) as ctx:
                    fn()
                self.assertEqual(ctx.exception.code, expected_code)
                self.assertEqual(ctx.exception.outcome, "rejected-before-publication")
        self.assertEqual(self.fixture.requests, [])

    def test_file_exports_reject_tampered_sha256_and_escaped_paths(self):
        self.fixture.start(self._handle)
        self.tamper_sha = True
        with self.assertRaises(BridgeError) as ctx:
            self.client.export_ris()
        self.assertEqual(ctx.exception.code, "ris-integrity-mismatch")
        self.assertEqual(ctx.exception.outcome, "failed-or-unknown")

        with self.assertRaises(BridgeError) as ctx2:
            self.client.export_attachment(RID, LOC_ID)
        self.assertEqual(ctx2.exception.code, "attachment-integrity-mismatch")
        self.assertEqual(ctx2.exception.outcome, "failed-or-unknown")

        self.tamper_sha = False
        self.escape_path = True
        with self.assertRaises(BridgeError) as ctx3:
            self.client.export_ris()
        self.assertEqual(ctx3.exception.code, "unexpected-ris-path")

        with self.assertRaises(BridgeError) as ctx4:
            self.client.export_attachment(RID, LOC_ID)
        self.assertEqual(ctx4.exception.code, "unexpected-attachment-path")


if __name__ == "__main__":
    unittest.main()
