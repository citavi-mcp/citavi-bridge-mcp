"""Index compatibility is observable even when queries must remain blocked."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing

from mcp import Client
from fixtures import Fixture
from citavi_bridge_mcp.server import create_server


class IndexSchema(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fx = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fx.close)
        self.fx.start()
        self.db = self.fx.output / "index.sqlite3"
        self.server = create_server(self.fx.config, toolsets="search", index_path=self.db)

    def set_meta(self, key, value):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE meta SET value=? WHERE key=?", (value, key))
            db.commit()

    async def check(self, client, name, version, *, stale, present=True):
        result = await client.call_tool(name, {})
        self.assertFalse(result.is_error, result.structured_content)
        control = result.structured_content["control"]
        self.assertIs(control.get("index_present", True), present)
        self.assertIs(control.get("index_stale"), stale)
        # An index that fits needs no explanation, except in the tool that is about nothing else.
        for fields in ([control] if version != 5 else []) + ([result.structured_content["data"]] if name == "index_status" else []):
            self.assertEqual(fields["index_schema_version"], version)
            self.assertEqual(fields["index_expected_schema_version"], 5)
            self.assertIs(fields["index_schema_current"], version == 5)
        if version == 5:
            self.assertFalse({"index_present", "index_schema_version", "index_schema_current", "index_stale_warning"} & set(control))
        return control

    async def test_missing_sync_and_legacy_upgrade(self):
        async with Client(self.server) as client:
            for name in ("index_status", "bridge_status"):
                await self.check(client, name, None, stale=True, present=False)
            await self.check(client, "sync_index", 5, stale=False)
            self.set_meta("schema_version", "4")
            for name in ("index_status", "bridge_status"):
                ctrl = await self.check(client, name, 4, stale=True)
                self.assertIn("sync_index", ctrl["index_stale_warning"])
            rejected = await client.call_tool("search_references", {"query": "Test"})
            self.assertEqual(rejected.structured_content["control"]["code"], "index-schema-mismatch")
            for name in ("sync_index", "index_status", "bridge_status"):
                await self.check(client, name, 5, stale=False)

    async def test_age_is_distinct_from_schema(self):
        async with Client(self.server) as client:
            await self.check(client, "sync_index", 5, stale=False)
            self.set_meta("indexed_utc", (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat())
            for name in ("index_status", "bridge_status"):
                await self.check(client, name, 5, stale=True)

    async def test_newer_invalid_and_foreign(self):
        async with Client(self.server) as client:
            await self.check(client, "sync_index", 5, stale=False)
            for raw, version in (("6", 6), ("untrusted-version", None), ("05", None)):
                self.set_meta("schema_version", raw)
                for name in ("index_status", "bridge_status"):
                    ctrl = await self.check(client, name, version, stale=True)
                    self.assertNotIn("untrusted-version", str(ctrl))
            self.set_meta("schema_version", "4")
            self.set_meta("connection_identifier", "cloud:foreign")
            result = await client.call_tool("index_status", {})
            self.assertEqual(result.structured_content["control"]["code"], "index-project-mismatch")
            await self.check(client, "bridge_status", None, stale=True, present=False)

    def test_structural_drift_detail_parsed(self):
        import xml.etree.ElementTree as ET
        from citavi_bridge_mcp.write_transport import _parse_drift

        node = ET.fromstring(
            '<drift addedCount="0" removedCount="0" modifiedCount="0">'
            '<changedSection name="Periodicals" addedCount="0" removedCount="0" modifiedCount="0" reason="section-structure">'
            '<detail element="Periodicals" before="" after="extra=&quot;1&quot;" />'
            '</changedSection></drift>'
        )
        parsed = _parse_drift(node, {})
        self.assertEqual(
            parsed["changed_sections"][0]["detail"],
            {"element": "Periodicals", "before": "", "after": 'extra="1"'},
        )
