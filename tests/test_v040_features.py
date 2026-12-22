"""Tests for v0.4.0 features: verify_archive_evidence (6 fail-closed cases) & prepare_set_reference_series."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from citavi_bridge_mcp.archive_evidence import verify_and_write_archive_evidence
from citavi_bridge_mcp.config import Config
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.write_proposals import build_set_reference_series_proposal
from citavi_bridge_mcp.write_transport import PlanWriteTransport, validate_archive_evidence


class V040ArchiveAndSeriesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="citavi-v040-")
        self.root = Path(self._tmp.name).resolve()
        self.bridge_root = self.root / "bridge-data"
        self.output_root = self.root / "outputs"
        self.inputs_root = self.root / "inputs"
        self.cache_root = self.root / "cache"
        self.session = "0123456789abcdef0123456789abcdef"
        for d in (self.bridge_root / self.session, self.output_root, self.inputs_root, self.cache_root):
            d.mkdir(parents=True, exist_ok=True)
        self.cloud_id = "rh" + ("a" * 38)
        self.project_name = "SyntheticTestProj"
        self.config = Config(
            bridge_root=self.bridge_root,
            session=self.session,
            project_key=self.cloud_id,
            project_name=self.project_name,
            project_type="DesktopCloud",
            project_path=f"cloud:{self.cloud_id}",
            process_id=12345,
            started_utc="2026-12-08T10:00:00Z",
            output_root=self.output_root,
            input_roots=(self.inputs_root,),
        )
        self.ref1 = "11111111-1111-1111-1111-111111111111"
        self.ref2 = "22222222-2222-2222-2222-222222222222"
        self.loc1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.loc_url = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        self.loc_sig = "cccccccc-cccc-cccc-cccc-cccccccccccc"

    def tearDown(self):
        self._tmp.cleanup()

    def _build_fixture(
        self,
        name: str,
        *,
        archive_time: datetime | None = None,
        omit_attachment: bool = False,
        add_extra_attachment: bool = False,
        corrupt_attachment_byte: bool = False,
        mismatch_reference_ids: bool = False,
    ) -> tuple[Path, Path]:
        now = datetime.now(timezone.utc)
        arch_dt = archive_time if archive_time is not None else (now - timedelta(minutes=10))
        att_bytes = b"%PDF-1.4\n%SyntheticTestPDF\n%%EOF\n"
        att_file = self.cache_root / f"{name}.pdf"
        att_file.write_bytes(att_bytes)

        db_path = self.root / f"{name}.ctv6"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("CREATE TABLE Reference (ID BLOB PRIMARY KEY, Title TEXT)")
            conn.execute("CREATE TABLE Location (ID BLOB PRIMARY KEY, ReferenceID BLOB, Address TEXT)")
            conn.execute("INSERT INTO Reference (ID, Title) VALUES (?, ?)", (uuid.UUID(self.ref1).bytes_le, "Title 1"))
            if not mismatch_reference_ids:
                conn.execute("INSERT INTO Reference (ID, Title) VALUES (?, ?)", (uuid.UUID(self.ref2).bytes_le, "Title 2"))
            conn.execute(
                "INSERT INTO Location (ID, ReferenceID, Address) VALUES (?, ?, ?)",
                (
                    uuid.UUID(self.loc1).bytes_le,
                    uuid.UUID(self.ref1).bytes_le,
                    json.dumps({"LinkedResourceType": 1, "UriString": f"{name}.pdf"}),
                ),
            )
            conn.execute(
                "INSERT INTO Location (ID, ReferenceID, Address) VALUES (?, ?, ?)",
                (
                    uuid.UUID(self.loc_url).bytes_le,
                    uuid.UUID(self.ref1).bytes_le,
                    json.dumps({"LinkedResourceType": 5, "UriString": "https://example.org"}),
                ),
            )
            conn.execute(
                "INSERT INTO Location (ID, ReferenceID, Address) VALUES (?, ?, ?)",
                (uuid.UUID(self.loc_sig).bytes_le, uuid.UUID(self.ref1).bytes_le, ""),
            )
            conn.commit()
        finally:
            conn.close()

        archive_path = self.inputs_root / f"{name}.ctv6archive"
        info_bytes = json.dumps(
            {
                "OriginalProjectName": self.project_name,
                "ArchiveDateTime": arch_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            }
        ).encode("utf-8")

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("ArchiveInfo.json", info_bytes)
            zf.writestr(f"{self.project_name}.ctv6", db_path.read_bytes())
            if not omit_attachment:
                zf.writestr(f"Citavi Attachments/{name}.pdf", att_bytes)
            if add_extra_attachment:
                zf.writestr("Citavi Attachments/unlinked-extra.pdf", b"%PDF-1.4\nExtra\n%%EOF\n")
            zf.writestr("Citavi Attachments/Covers/cover1.jpg", b"JPG")
            zf.writestr("Citavi Attachments/RecycleBin/old.pdf", b"OLD")

        if corrupt_attachment_byte:
            raw = bytearray(archive_path.read_bytes())
            marker = b"%SyntheticTestPDF"
            idx = raw.find(marker)
            self.assertGreater(idx, 0)
            raw[idx + 1] ^= 0xFF
            archive_path.write_bytes(bytes(raw))

        snap_addr_1 = json.dumps(
            {"LinkedResourceType": 2, "UriString": self.loc1, "CacheFilePath": str(att_file)}
        )
        snap_addr_url = json.dumps({"LinkedResourceType": 5, "UriString": "https://example.org"})
        snap_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            f'<CitaviExchangeData Version="7.0.0.0" ConnectionIdentifier="{self.cloud_id}">'
            "<References>"
            f'<Reference id="{self.ref1}"><Title>Title 1</Title></Reference>'
            f'<Reference id="{self.ref2}"><Title>Title 2</Title></Reference>'
            "</References>"
            "<Locations>"
            f'<Location id="{self.loc1}"><ReferenceID>{self.ref1}</ReferenceID><Address>{snap_addr_1}</Address></Location>'
            f'<Location id="{self.loc_url}"><ReferenceID>{self.ref1}</ReferenceID><Address>{snap_addr_url}</Address></Location>'
            f'<Location id="{self.loc_sig}"><ReferenceID>{self.ref1}</ReferenceID><Address></Address></Location>'
            "</Locations>"
            "</CitaviExchangeData>"
        )
        snap_path = self.output_root / f"{name}.snapshot.xml"
        snap_path.write_text(snap_xml, encoding="utf-8")
        return archive_path, snap_path

    def test_case1_intact_archive_produces_valid_evidence_and_atomic_overwrite(self):
        arch, snap = self._build_fixture("case1")
        out_path = self.inputs_root / "beleg-case1.xml"
        res1 = verify_and_write_archive_evidence(
            self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
        )
        self.assertTrue(out_path.is_file())
        self.assertTrue(res1["archive_created_utc"].endswith("Z"))
        self.assertTrue(res1["inspected_utc"].endswith("Z"))
        self.assertEqual(res1["reference_count"], 2)
        self.assertEqual(res1["attachments_verified"], 1)
        self.assertEqual(res1["excluded_covers"], 1)
        self.assertEqual(res1["excluded_recycle_bin"], 1)
        self.assertEqual(res1["excluded_library_locations"], 1)
        self.assertEqual(res1["excluded_web_locations"], 1)
        self.assertEqual(res1["crc_entries_verified"], 5)

        # Must pass write_transport.validate_archive_evidence!
        outer = validate_archive_evidence(out_path.read_bytes(), self.config)
        self.assertIn(b'crcVerified="true"', outer)

        # Atomic overwrite of existing evidence file must succeed cleanly
        res2 = verify_and_write_archive_evidence(
            self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
        )
        self.assertEqual(res2["evidence_path"], str(out_path))

    def test_case2_corrupted_attachment_byte_fails_closed(self):
        arch, snap = self._build_fixture("case2", corrupt_attachment_byte=True)
        out_path = self.inputs_root / "beleg-case2.xml"
        with self.assertRaises(BridgeError) as ctx:
            verify_and_write_archive_evidence(
                self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
            )
        self.assertEqual(ctx.exception.code, "archive-zip-crc-mismatch")
        self.assertFalse(out_path.exists())

    def test_case3_missing_attachment_fails_closed(self):
        arch, snap = self._build_fixture("case3", omit_attachment=True)
        out_path = self.inputs_root / "beleg-case3.xml"
        with self.assertRaises(BridgeError) as ctx:
            verify_and_write_archive_evidence(
                self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
            )
        self.assertEqual(ctx.exception.code, "archive-attachment-missing-in-zip")
        self.assertFalse(out_path.exists())

    def test_case4_extra_unclaimed_attachment_fails_closed(self):
        arch, snap = self._build_fixture("case4", add_extra_attachment=True)
        out_path = self.inputs_root / "beleg-case4.xml"
        with self.assertRaises(BridgeError) as ctx:
            verify_and_write_archive_evidence(
                self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
            )
        self.assertEqual(ctx.exception.code, "archive-extra-unclaimed-attachment")
        self.assertFalse(out_path.exists())

    def test_case5_stale_archive_over_24h_fails_closed(self):
        old_time = datetime.now(timezone.utc) - timedelta(hours=25)
        arch, snap = self._build_fixture("case5", archive_time=old_time)
        out_path = self.inputs_root / "beleg-case5.xml"
        with self.assertRaises(BridgeError) as ctx:
            verify_and_write_archive_evidence(
                self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
            )
        self.assertEqual(ctx.exception.code, "archive-evidence-stale")
        self.assertFalse(out_path.exists())

    def test_case6_mismatched_reference_ids_fails_closed(self):
        arch, snap = self._build_fixture("case6", mismatch_reference_ids=True)
        out_path = self.inputs_root / "beleg-case6.xml"
        with self.assertRaises(BridgeError) as ctx:
            verify_and_write_archive_evidence(
                self.config, str(arch), snapshot_or_plan_path=str(snap), output_path=str(out_path)
            )
        self.assertEqual(ctx.exception.code, "archive-reference-ids-mismatch")
        self.assertFalse(out_path.exists())

    def test_set_reference_series_proposal_builder(self):
        xml_by_name = build_set_reference_series_proposal(
            self.ref1, series_title_name="KJS - Kriminalitaet, Justiz und Sanktionen"
        )
        root = ET.fromstring(xml_by_name)
        self.assertEqual(root.get("operation"), "set-reference-series")
        rel = root.find("relations")
        self.assertIsNotNone(rel)
        self.assertEqual(rel.get("referenceId"), self.ref1)
        self.assertEqual(rel.get("seriesTitleName"), "KJS - Kriminalitaet, Justiz und Sanktionen")

        xml_clear = build_set_reference_series_proposal(self.ref1, series_title_id="")
        self.assertEqual(ET.fromstring(xml_clear).find("relations").get("seriesTitleId"), "")

        with self.assertRaises(BridgeError):
            build_set_reference_series_proposal(self.ref1)
        with self.assertRaises(BridgeError):
            build_set_reference_series_proposal(self.ref1, series_title_id="", series_title_name="X")

    def test_plan_write_transport_verify_archive_evidence_wrapper(self):
        arch, snap = self._build_fixture("case_transport")
        transport = PlanWriteTransport(self.config, write_mode="CloudOriginalWrites")
        res = transport.verify_archive_evidence(str(arch), snapshot_or_plan_path=str(snap))
        self.assertEqual(res["control"]["outcome"], "success")
        self.assertFalse(res["control"]["project_mutated"])
        self.assertTrue(Path(res["data"]["evidence_path"]).is_file())

    def test_p1_2_preserves_dotnet_7_digit_fractional_seconds_and_p1_4_rejects_unc(self):
        from citavi_bridge_mcp.archive_evidence import _format_utc_z, _parse_iso_utc_with_ticks, _validate_safe_local_cache_file

        dt, sub = _parse_iso_utc_with_ticks("2026-12-08T14:15:30.1234567+01:00")
        self.assertEqual(sub, "7")
        self.assertEqual(_format_utc_z(dt, sub), "2026-12-08T13:15:30.1234567Z")

        with self.assertRaises(BridgeError):
            _validate_safe_local_cache_file(r"\\attacker\share\evil.pdf")
        with self.assertRaises(BridgeError):
            _validate_safe_local_cache_file(r"\\.\pipe\evil")

    def test_v041_rebaseline_clear_permanent_save_block_argument_validation(self):
        transport = PlanWriteTransport(self.config, write_mode="CloudOriginalWrites")
        with self.assertRaises(BridgeError) as ctx:
            transport.rebaseline_write_state("dummy.xml", clear_permanent_save_block="true")  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, "invalid-boolean-flag")


if __name__ == "__main__":
    unittest.main()
