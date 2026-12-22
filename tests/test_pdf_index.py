import unittest
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from citavi_bridge_mcp import pdf_index as f
from citavi_bridge_mcp.safety import BridgeError


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "Index" / "citavi-index.sqlite3"
        self.macro = self.root / "bridge-data"
        self.cfg = SimpleNamespace(project_name="Test", project_key="a", project_path="cloud:test")
        self.tools = SimpleNamespace(config=self.cfg, client=self, pdf_extract_text=self.extract, _line_text=lambda p: p["text"])
        self.rows = {"a": "1", "b": "2", "c": ""}
        self.allow = True
        self.reads = []
        self.args = (lambda: (self.tools, {}), self.path, (self.root,), lambda s: s == self.cfg.project_path)

    def _execute_read(self, op, _attrs):
        self.assertEqual(op, "pdf-index-catalog")
        if not self.allow:
            raise BridgeError("pdf-read-disabled")
        result = ET.Element("result")
        for loc, stamp in self.rows.items():
            ET.SubElement(result, "pdf", reference_id="r" + loc, location_id=loc, title="Müller " + loc,
                          reference_type="Book", stamp=stamp)
        return result, {}

    def extract(self, rid, loc, start_page, end_page, **kw):
        self.reads.append((loc, start_page))
        total = 3 if loc == "a" else 1
        text = "[Rn. 24] Rechts-\nfolge und Gehör" if loc == "a" else ""
        return {"control": {"total_pages": total, "truncated": False},
                "data": {"reference_id": rid, "location_id": loc, "pages": [
                    {"number": i, "label": str(i+9), "text": text} for i in range(start_page, min(total,end_page)+1)]}}

    def find(self, query="rechtsfolge", offline=False, **opts):
        return f.search(*self.args, self.macro, query, offline=offline, **dict(
            dict(phrase=False, prefix=False, title="", reference_type="", limit=10, offset=0), **opts))

    def grant(self, hours=0, state="closed"):
        token = "a"*32
        when = (datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()
        raw = ET.tostring(ET.Element("bridge", session=token, projectPath="cloud:test", projectKey="a",
             projectName="Test", bridgeVersion=f.BRIDGE_RELEASE, state=state, closedUtc=when, offlinePdfHours="24"))
        (self.macro/token).mkdir(parents=True, exist_ok=True)
        (self.macro/token/"manifest.xml").write_bytes(raw)
        (self.macro/"testproject-session.xml").write_bytes(raw)

    def test_incremental_ocr_and_results(self):
        self.assertTrue(f.build(*self.args, 1)[0]["more"])
        self.assertEqual(self.find()[0]["total"], 0)
        c,d = f.build(*self.args, 25)
        self.assertEqual(self.reads, [("a",1),("a",2),("b",1)])
        self.assertEqual(d["ocr_candidates"][0]["location_id"], "b")
        self.assertEqual(d["unavailable"][0]["location_id"], "c")
        self.assertEqual(f.build(*self.args, 25)[0]["pages_processed"], 0)
        c,d = self.find("rechtsfolge und geh", phrase=True, prefix=True, title="müll", reference_type="Book",
                        limit=1, offset=1)
        self.assertEqual(c["total"], 3)
        hit, = d["hits"]
        self.assertEqual((hit["page"], hit["label"], hit["margin_number"]), (2,"11","24"))
        self.assertEqual(self.find(reference_type="Thesis")[0]["total"], 0)
        self.assertEqual(self.find("und rechtsfolge", phrase=True)[0]["total"], 0)
        self.rows["a"] = "changed"
        self.assertEqual(self.find()[0]["total"], 0)
        self.assertEqual(f.build(*self.args, 25)[0]["pages_processed"], 3)
        del self.rows["a"]
        f.build(*self.args, 25)
        self.assertEqual(self.find()[0]["total"], 0)

    def test_bounded_retries_reach_later_files_between_builds(self):
        self.rows = {f"{i:02}": "1" for i in range(11)}
        attempts, readable = [], set()

        def extract(rid, loc, **kwargs):
            attempts.append(loc)
            if loc not in readable:
                raise BridgeError("temporary-read-error")
            return {"control": {"truncated": False, "total_pages": 1},
                    "data": {"reference_id": rid, "location_id": loc,
                             "pages": [{"number": 1, "label": "i", "text": "Recovered"}]}}

        self.tools.pdf_extract_text = extract
        self.assertTrue(f.build(*self.args, 100)[0]["more"])
        ctrl, _ = f.build(*self.args, 100)
        self.assertEqual((ctrl["more"], ctrl["counts"]), (False, {"error": 11}))
        attempts.clear()
        readable.add("10")
        ctrl, _ = f.build(*self.args, 100)
        self.assertEqual((ctrl["more"], ctrl["retry_remaining"]), (True, 1))
        self.allow = False
        with self.assertRaisesRegex(BridgeError, "pdf-read-disabled"):
            f.build(*self.args, 100)
        self.allow = True
        ctrl, _ = f.build(*self.args, 1)
        self.assertEqual(attempts, list(self.rows))
        self.assertEqual((ctrl["more"], ctrl["retry_remaining"]), (False, 0))
        self.assertEqual(self.find("recovered")[0]["total"], 1)
        self.assertFalse(f.build(*self.args, 100)[0]["more"])

    def test_retry_queue_reconciles_removed_and_replaced_files(self):
        self.rows = {f"{i:02}": "1" for i in range(12)}
        def fail_read(*args, **kwargs):
            raise BridgeError("temporary-read-error")

        self.tools.pdf_extract_text = fail_read
        for _ in range(3):
            ctrl, _ = f.build(*self.args, 25)
        self.assertEqual(ctrl["retry_remaining"], 2)
        del self.rows["10"]
        self.rows["11"] = "new"
        self.tools.pdf_extract_text = self.extract
        ctrl, _ = f.build(*self.args, 25)
        self.assertEqual(self.reads, [("11", 1)])
        self.assertEqual((ctrl["retry_remaining"], ctrl["more"]), (0, False))

    def test_gate_and_binding(self):
        f.build(*self.args, 25)
        self.allow = False
        with self.assertRaises(BridgeError):
            self.find()
        with self.assertRaises(BridgeError):
            f.build(*self.args, 1)
        with self.assertRaises(BridgeError):
            self.find(offline=True)
        self.grant()
        self.assertEqual(self.find(offline=True)[0]["total"], 3)
        self.cfg.project_path = "cloud:other"
        with self.assertRaises(BridgeError):
            self.find(offline=True)
        self.cfg.project_path = "cloud:test"
        for hours,state in ((24,"closed"),(0,"open"),(-1,"closed")):
            self.grant(hours,state)
            with self.assertRaises(BridgeError):
                self.find(offline=True)

class PdfToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_then_offline_mcp(self):
        from mcp import Client
        from citavi_bridge_mcp.server import create_server
        t = IndexTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        server = create_server(t.args[0], session_getter=lambda: None, toolsets="pdf",
                               index_path=t.path, index_allowed_roots=t.args[2],
                               index_project_matcher=t.args[3], pdf_bridge_root=t.macro)
        async with Client(server) as client:
            self.assertFalse((await client.call_tool("build_pdf_index", {})).is_error)
            query = {"query": "rechtsfolge"}
            live = await client.call_tool("search_all_pdfs", query)
            self.assertEqual(len(live.structured_content["data"]["hits"]), 3)
            query["offline"] = True
            denied = await client.call_tool("search_all_pdfs", query)
            self.assertEqual(denied.structured_content["control"]["code"], "pdf-offline-grant-required")
            t.grant()
            t.allow = False
            offline = await client.call_tool("search_all_pdfs", query)
            self.assertEqual(offline.structured_content["data"], live.structured_content["data"])
