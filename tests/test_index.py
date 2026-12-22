"""Unit tests for the local SQLite-FTS5 + TF-IDF semantic snapshot index (Stufe 2b-2)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from citavi_bridge_mcp.index import SnapshotIndex, build_index_from_snapshot
from citavi_bridge_mcp.safety import BridgeError

R1 = "11111111-1111-1111-1111-111111111111"
R2 = "22222222-2222-2222-2222-222222222222"
R3 = "33333333-3333-3333-3333-333333333333"
R4 = "44444444-4444-4444-4444-444444444444"
P1 = "aaaa1111-1111-1111-1111-111111111111"
P2 = "aaaa2222-2222-2222-2222-222222222222"
PER1 = "bbbb1111-1111-1111-1111-111111111111"
PUB1 = "cccc1111-1111-1111-1111-111111111111"
CAT1 = "dddd1111-1111-1111-1111-111111111111"
CAT2 = "dddd2222-2222-2222-2222-222222222222"
KW1 = "eeee1111-1111-1111-1111-111111111111"
GRP1 = "ffff1111-1111-1111-1111-111111111111"
KI1 = "99991111-1111-1111-1111-111111111111"
KI2 = "99992222-2222-2222-2222-222222222222"
TASK1 = "88881111-1111-1111-1111-111111111111"
LINK1 = "77771111-1111-1111-1111-111111111111"


SAMPLE_SNAPSHOT = f"""<?xml version="1.0" encoding="utf-8"?>
<CitaviExchangeData ConnectionIdentifier="cloud:testproject123456789012345678901234">
  <Persons>
    <Person id="{P1}"><FirstName>Anna</FirstName><LastName>Mueller</LastName></Person>
    <Person id="{P2}"><FirstName>Bernd</FirstName><LastName>Weber</LastName></Person>
  </Persons>
  <Periodicals>
    <Periodical id="{PER1}"><Name>Zeitschrift fuer Recht</Name><ISSN>1234-5678</ISSN></Periodical>
  </Periodicals>
  <Publishers>
    <Publisher id="{PUB1}"><Name>C.H. Beck</Name></Publisher>
  </Publishers>
  <Categories>
    <Category id="{CAT1}"><Name>Grundlagen</Name><Classification>1</Classification></Category>
    <Category id="{CAT2}"><Name>Datenschutz</Name><Classification>1.1</Classification><ParentCategoryID>{CAT1}</ParentCategoryID></Category>
  </Categories>
  <Keywords>
    <Keyword id="{KW1}"><Name>Verfassungsrecht</Name></Keyword>
  </Keywords>
  <Groups>
    <Group id="{GRP1}"><Name>Kernliteratur</Name></Group>
  </Groups>
  <References>
    <Reference id="{R1}">
      <ReferenceType>JournalArticle</ReferenceType>
      <Title>Datenschutzrecht und Grundrechte</Title>
      <Subtitle>Eine systematische Analyse</Subtitle>
      <Year>2023</Year>
      <Volume>42</Volume>
      <PageRange>10-25</PageRange>
      <DOI>10.1000/dsgvo.2023</DOI>
      <Abstract>Untersuchung zur Verfassungsbeschwerde im digitalen Datenschutzrecht.</Abstract>
      <PeriodicalID>{PER1}</PeriodicalID>
    </Reference>
    <Reference id="{R2}">
      <ReferenceType>Book</ReferenceType>
      <Title>Einfuehrung in die Methodik</Title>
      <Year>2021</Year>
      <PlaceOfPublication>Muenchen</PlaceOfPublication>
      <ISBN>978-3-406-70000-2</ISBN>
    </Reference>
    <Reference id="{R3}">
      <ReferenceType>JournalArticle</ReferenceType>
      <Title>Datenschutzrecht und Grundrechte</Title>
      <Year></Year>
      <DOI>https://doi.org/10.1000/dsgvo.2023</DOI>
    </Reference>
    <Reference id="{R4}">
      <ReferenceType>InternetDocument</ReferenceType>
      <Title>Leitfaden ohne URL</Title>
      <Year>2024</Year>
    </Reference>
  </References>
  <ReferenceAuthors>
    <OnetoN>{R1};{P1}</OnetoN>
    <OnetoN>{R2};{P2}</OnetoN>
    <OnetoN>{R3};{P1}</OnetoN>
  </ReferenceAuthors>
  <ReferencePublishers>
    <OnetoN>{R2};{PUB1}</OnetoN>
  </ReferencePublishers>
  <ReferenceCategories>
    <OnetoN>{R1};{CAT2}</OnetoN>
    <OnetoN>{R2};{CAT1}</OnetoN>
  </ReferenceCategories>
  <ReferenceKeywords>
    <OnetoN>{R1};{KW1}</OnetoN>
  </ReferenceKeywords>
  <ReferenceGroups>
    <OnetoN>{R1};{GRP1}</OnetoN>
  </ReferenceGroups>
  <KnowledgeItems>
    <KnowledgeItem id="{KI1}">
      <ReferenceID>{R1}</ReferenceID>
      <KnowledgeItemType>ReferenceQuotation</KnowledgeItemType>
      <QuotationType>DirectQuotation</QuotationType>
      <PageRange>14</PageRange>
      <CoreStatement>Verfassungsbeschwerde schuetzt informationelle Selbstbestimmung</CoreStatement>
      <Text>Das Grundrecht auf informationelle Selbstbestimmung gilt umfassend.</Text>
    </KnowledgeItem>
    <KnowledgeItem id="{KI2}">
      <KnowledgeItemType>Thought</KnowledgeItemType>
      <QuotationType>None</QuotationType>
      <CoreStatement>Eigener Gedanke zur Methodik</CoreStatement>
      <Text>Noch keine Kategorie zugewiesen.</Text>
    </KnowledgeItem>
  </KnowledgeItems>
  <KnowledgeItemCategories>
    <OnetoN>{KI1};{CAT2}</OnetoN>
  </KnowledgeItemCategories>
  <KnowledgeItemKeywords>
    <OnetoN>{KI1};{KW1}</OnetoN>
  </KnowledgeItemKeywords>
  <Tasks>
    <TaskItem id="{TASK1}">
      <ReferenceID>{R1}</ReferenceID>
      <Name>Seitenangabe pruefen</Name>
      <TaskState>Open</TaskState>
      <Importance>High</Importance>
      <Notes>Original-PDF abgleichen</Notes>
    </TaskItem>
  </Tasks>
  <EntityLinks>
    <EntityLink id="{LINK1}">
      <SourceID>{R1}</SourceID>
      <TargetID>{R2}</TargetID>
      <Indication>ReferenceLink</Indication>
      <Notes>Verweist auf Methodik</Notes>
    </EntityLink>
  </EntityLinks>
</CitaviExchangeData>
""".encode("utf-8")


class SnapshotIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-idx-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.db_path = self.root / "citavi-index.sqlite3"
        self.index = SnapshotIndex(self.db_path, allowed_roots=(self.root,))

    def test_catalogue_metadata(self):
        sample = SAMPLE_SNAPSHOT.replace(b"<FirstName>Anna", b"<Sex>1</Sex><FirstName>Anna").replace(
            b"<FirstName>Bernd</FirstName>", b"<Abbreviation>W</Abbreviation>").replace(
            b"</Periodical>", b"<Pagination>2</Pagination><StandardAbbreviation>ZR</StandardAbbreviation>"
            b"<UserAbbreviation1>Z</UserAbbreviation1><eISSN>123</eISSN><Protected>true</Protected></Periodical>")
        build_index_from_snapshot(self.db_path, sample, allowed_roots=(self.root,), same_project=lambda cid: True, project_name="Test")
        people = {p["id"]: p for p in self.index.list_entities("persons")[1]["entities"]}
        self.assertEqual(people[P1]["sex"], "Female")
        self.assertTrue(people[P2]["isOrganization"])
        periodical = self.index.list_entities("periodicals")[1]["entities"][0]
        self.assertEqual((periodical["pagination"], periodical["eissn"], periodical["referenceCount"],
                          periodical["standardAbbreviation"], periodical["protected"]), ("Annually", "123", 1, "ZR", True))

    def test_missing_index_reports_not_built(self):
        self.assertFalse(self.index.exists())
        ctrl, data = self.index.status()
        self.assertFalse(data["exists"])
        self.assertEqual(ctrl["data_freshness"], "index-not-built")
        with self.assertRaises(BridgeError) as ctx:
            self.index.search_references("Datenschutz")
        self.assertEqual(ctx.exception.code, "index-not-built")

    def test_build_rejects_wrong_project_and_dtd(self):
        with self.assertRaises(BridgeError) as ctx:
            build_index_from_snapshot(
                self.db_path,
                SAMPLE_SNAPSHOT,
                allowed_roots=(self.root,),
                same_project=lambda cid: cid == "cloud:otherproject123456789012345678901",
            )
        self.assertEqual(ctx.exception.code, "snapshot-project-mismatch")
        self.assertFalse(self.db_path.exists())

        with self.assertRaises(BridgeError) as ctx2:
            build_index_from_snapshot(
                self.db_path,
                b'<!DOCTYPE CitaviExchangeData [<!ENTITY x "1">]><CitaviExchangeData><References/></CitaviExchangeData>',
                allowed_roots=(self.root,),
            )
        self.assertEqual(ctx2.exception.code, "unsafe-xml")

    def test_effective_year_agrees_with_check_project(self):
        from citavi_bridge_mcp.project_check import run_project_check
        build_index_from_snapshot(self.db_path, SAMPLE_SNAPSHOT, allowed_roots=(self.root,),
            same_project=lambda cid: True, project_name="TestProjekt")
        for year, date, parent in [("", "2024-04-20", ""), ("", "", R1), ("", "", R3)]:
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(self.db_path)) as conn:
                conn.execute("UPDATE references_tbl SET year=?,date=?,parent_id=? WHERE id=?", (year,date,parent,R3))
                conn.commit()
            _, audit = self.index.audit_citation_readiness()
            gaps = {v["id"]: v["missing_fields"] for v in audit["incomplete"]}
            self.assertEqual("Year" in gaps[R3], parent == R3)
            _, summary = run_project_check(self.index, categories=["missing_required"])
            self.assertEqual(len(summary["findings"]), audit["incomplete_count"])
            self.assertEqual(set(gaps), {x["ids"][0] for x in summary["findings"]})

    def test_full_offline_queries_and_freshness_metadata(self):
        meta = build_index_from_snapshot(
            self.db_path,
            SAMPLE_SNAPSHOT,
            allowed_roots=(self.root,),
            same_project=lambda cid: cid == "cloud:testproject123456789012345678901234",
            project_name="TestProjekt",
        )
        self.assertEqual(meta["reference_count"], 4)
        self.assertEqual(meta["knowledge_item_count"], 2)
        self.assertEqual(meta["category_count"], 2)
        self.assertEqual(meta["task_count"], 1)
        self.assertEqual(meta["reference_link_count"], 1)

        ctrl, status = self.index.status()
        self.assertTrue(status["exists"])
        self.assertEqual(ctrl["readScope"], "local-sqlite-index")
        self.assertEqual(ctrl["data_freshness"], "snapshot-index-not-live")
        self.assertFalse(ctrl["remoteVerified"])
        self.assertEqual(ctrl["index_snapshot_sha256"], meta["snapshot_sha256"])

        # FTS5 search + filters
        ctrl, res = self.index.search_references("Grundrechte", author="Mueller", year="2023")
        self.assertEqual(ctrl["total"], 1)
        self.assertEqual(res["references"][0]["id"], R1)

        # Injection-safe FTS5 query with operators and quotes never crashes
        ctrl, res = self.index.search_references('Datenschutz "OR NOT" (foo):*^--')
        self.assertGreaterEqual(ctrl["total"], 0)

        # Reference detail includes knowledge items
        _, detail = self.index.get_reference_detail(R1)
        self.assertEqual(detail["title"], "Datenschutzrecht und Grundrechte")
        self.assertEqual(len(detail["knowledge_items"]), 1)
        self.assertEqual(detail["knowledge_items"][0]["id"], KI1)

        # Knowledge item FTS5 search
        ctrl, kis = self.index.search_knowledge_items("Selbstbestimmung", quotation_type="DirectQuotation")
        self.assertEqual(ctrl["total"], 1)
        self.assertEqual(kis["knowledge_items"][0]["id"], KI1)

        # Category tree hierarchy & counts
        ctrl, tree = self.index.list_categories_tree()
        self.assertEqual(ctrl["total_categories"], 2)
        self.assertEqual(len(tree["categories"]), 1)
        root_cat = tree["categories"][0]
        self.assertEqual(root_cat["id"], CAT1)
        self.assertEqual(root_cat["reference_count"], 1)
        self.assertEqual(len(root_cat["children"]), 1)
        self.assertEqual(root_cat["children"][0]["id"], CAT2)
        self.assertEqual(root_cat["children"][0]["knowledge_item_count"], 1)

        # Uncategorized references and knowledge items
        ctrl, uncat_refs = self.index.list_uncategorized(kind="references")
        self.assertEqual({r["id"] for r in uncat_refs["items"]}, {R3, R4})
        ctrl, uncat_kis = self.index.list_uncategorized(kind="knowledge_items")
        self.assertEqual([k["id"] for k in uncat_kis["items"]], [KI2])

        # Entities (persons, tasks, referenceLinks)
        _, persons = self.index.list_entities("persons", query="Mueller")
        self.assertEqual(len(persons["entities"]), 1)
        _, tasks = self.index.list_entities("tasks")
        self.assertEqual(tasks["entities"][0]["name"], "Seitenangabe pruefen")
        _, links = self.index.list_entities("referenceLinks")
        self.assertEqual(links["entities"][0]["source_id"], R1)
        self.assertEqual(links["entities"][0]["target_id"], R2)

        # E18 Citation readiness audit
        _, audit = self.index.audit_citation_readiness()
        self.assertEqual(audit["total_references"], 4)
        self.assertEqual(audit["ready_count"], 2)  # R1 and R2 complete; R3 and R4 incomplete
        incomplete_by_id = {x["id"]: x["missing_fields"] for x in audit["incomplete"]}
        self.assertIn("Year", incomplete_by_id[R3])
        self.assertIn("Periodical", incomplete_by_id[R3])
        self.assertEqual(incomplete_by_id[R4], ["Authors/Editors/Organizations"])

        # O(N) duplicate detection in index
        _, dups = self.index.find_duplicates_in_index()
        self.assertEqual(len(dups["candidates"]), 1)
        cand = dups["candidates"][0]
        self.assertEqual({cand["left_id"], cand["right_id"]}, {R1, R3})
        self.assertIn("same-valid-doi", cand["evidence"])
        self.assertIn("same-normalized-title", cand["evidence"])

        # Offline semantic search (German compound & inflection matching via TF-IDF + char 4-grams)
        ctrl, sem = self.index.semantic_search("Verfassung Datenschutz", scope="all", limit=5)
        self.assertEqual(ctrl["readScope"], "local-sqlite-index")
        self.assertGreaterEqual(len(sem["matches"]), 1)
        top_ids = [m["id"] for m in sem["matches"][:2]]
        self.assertTrue(R1 in top_ids or KI1 in top_ids)

        # Scoped semantic search
        _, sem_ki = self.index.semantic_search("Selbstbestimmung", scope="knowledge_items", limit=5)
        self.assertTrue(all(m["doc_type"] == "knowledge_item" for m in sem_ki["matches"]))
        self.assertEqual(sem_ki["matches"][0]["id"], KI1)


if __name__ == "__main__":
    unittest.main()
