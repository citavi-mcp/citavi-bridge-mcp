from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
import uuid

from bootstrap import prune_old_sessions


def _set_old_mtime(path: Path, dt: datetime) -> None:
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


class SessionCleanupTests(unittest.TestCase):
    def test_prune_old_sessions_respects_age_state_and_project_binding(self) -> None:
        now = datetime.now(timezone.utc)
        old_dt = now - timedelta(hours=49)
        fresh_dt = now - timedelta(hours=47)
        current_token = uuid.uuid4().hex

        with tempfile.TemporaryDirectory() as tmp:
            conn = Path(tmp)
            (conn / "Sessions").mkdir()
            (conn / "bridge-data").mkdir()
            (conn / "Launches").mkdir()

            def make_session(
                token: str,
                *,
                with_manifest: bool = True,
                state: str = "closed",
                closed_dt: datetime = old_dt,
                file_dt: datetime = old_dt,
                project_key: str = "pk-1",
                project_path: str = "cloud:demo",
            ) -> Path:
                sdir = conn / "Sessions" / token
                odir = sdir / "Outputs"
                odir.mkdir(parents=True)
                (sdir / "binding.json").write_text("{}", encoding="utf-8")
                (sdir / "READY.json").write_text("{}", encoding="utf-8")
                (odir / "snapshot.xml").write_text("<CitaviExchangeData/>", encoding="utf-8")
                for p in (sdir / "binding.json", sdir / "READY.json", odir / "snapshot.xml"):
                    _set_old_mtime(p, file_dt)
                lfile = conn / "Launches" / f"{token}.xml"
                lfile.write_text("<launch/>", encoding="utf-8")
                _set_old_mtime(lfile, file_dt)
                if with_manifest:
                    bdir = conn / "bridge-data" / token
                    bdir.mkdir(parents=True)
                    mpath = bdir / "manifest.xml"
                    mpath.write_text(
                        f"<bridge version='6' state='{state}' session='{token}' "
                        f"projectKey='{project_key}' projectPath='{project_path}' "
                        f"closedUtc='{closed_dt.isoformat().replace('+00:00', 'Z')}' exportsRetirable='true'/>",
                        encoding="utf-8",
                    )
                    _set_old_mtime(mpath, file_dt)
                return sdir

            t_eligible = uuid.uuid4().hex
            t_fresh = uuid.uuid4().hex
            t_open = uuid.uuid4().hex
            t_foreign = uuid.uuid4().hex
            t_orphan_old = uuid.uuid4().hex
            t_orphan_fresh = uuid.uuid4().hex

            make_session(current_token, file_dt=old_dt, closed_dt=old_dt)
            make_session(t_eligible)
            make_session(t_fresh, closed_dt=fresh_dt, file_dt=fresh_dt)
            make_session(t_open, state="open")
            make_session(t_foreign, project_key="pk-other")
            make_session(t_orphan_old, with_manifest=False, file_dt=old_dt)
            make_session(t_orphan_fresh, with_manifest=False, file_dt=fresh_dt)
            non_guid = conn / "Sessions" / "keep-custom"
            non_guid.mkdir()

            removed = prune_old_sessions(
                conn,
                current_token=current_token,
                project_key="pk-1",
                project_path="cloud:demo",
                max_age_hours=48.0,
                now_utc=now,
            )
            self.assertEqual(removed, 6)
            self.assertFalse((conn / "Sessions" / t_eligible).exists())
            self.assertFalse((conn / "Launches" / f"{t_eligible}.xml").exists())

            # Protected sessions must remain untouched.
            self.assertTrue((conn / "Sessions" / current_token).exists())
            self.assertTrue((conn / "Sessions" / t_fresh).exists())
            self.assertTrue((conn / "Sessions" / t_open).exists())
            self.assertTrue((conn / "Sessions" / t_foreign).exists())
            # A missing manifest cannot prove that the exports are expendable (R4).
            self.assertTrue((conn / "Sessions" / t_orphan_old / "Outputs" / "snapshot.xml").exists())
            self.assertTrue((conn / "Launches" / f"{t_orphan_old}.xml").exists())
            self.assertTrue((conn / "Sessions" / t_orphan_fresh).exists())
            self.assertTrue(non_guid.exists())

    def test_rebaseline_archive_pruning_preview_retention_and_audit(self) -> None:
        import json
        import time
        import zipfile
        from unittest.mock import patch
        from fixtures import Fixture
        from citavi_bridge_mcp import rebaseline
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp).resolve()
            fixture = Fixture(tdir, cloud=True)
            fixture.manifest.attrib.update(cloudMode="CloudOriginalWrites", planProtocol="1")
            fixture.write_manifest()
            transport = PlanWriteTransport(fixture.config, write_mode="CloudOriginalWrites")

            def _make_zip(path: Path, project_name: str, mtime: float) -> None:
                with zipfile.ZipFile(path, "w") as zf:
                    zf.writestr("ArchiveInfo.json", json.dumps({"OriginalProjectName": project_name}))
                os.utime(path, (mtime, mtime))

            base_t = 1700000000.0
            a_oldest = fixture.inputs / "ProjA-20261212-080000-11111111.ctv6archive"
            a_prev = fixture.inputs / "ProjA-20261213-080000-22222222.ctv6archive"
            a_new = fixture.inputs / "ProjA-20261214-080000-33333333.ctv6archive"
            manual = fixture.inputs / "Dissertation-Manuell.ctv6archive"
            _make_zip(a_oldest, fixture.config.project_name, base_t - 7200)
            _make_zip(a_prev, fixture.config.project_name, base_t - 3600)
            _make_zip(manual, fixture.config.project_name, base_t - 9000)

            # Default keep_previous=1 previews only a_oldest (keeping a_prev) and never manual.
            self.assertEqual(transport.preview_archives_to_prune(keep_previous=1), [a_oldest.name])
            self.assertEqual(transport.preview_archives_to_prune(keep_previous=0), [a_prev.name, a_oldest.name])

            # Background start exposes preview in running response and filenames in result + audit.
            audit_events: list[tuple[str, dict]] = []

            def fake_invoke(_transport, _name, **kwargs):
                _make_zip(a_new, fixture.config.project_name, base_t)
                pruned = _transport._prune_old_bridge_archives(str(a_new), keep_previous=kwargs["keep_previous_archives"])
                names = [Path(p).name for p in pruned]
                return {
                    "control": {"outcome": "success", "rebaselined": True, "request_id": "a" * 32},
                    "data": {
                        "pruned_old_archives": names,
                        "pruned_old_archives_count": len(names),
                        "keep_previous_archives": kwargs["keep_previous_archives"],
                    },
                }

            with patch.object(rebaseline, "invoke_write", side_effect=fake_invoke):
                started = rebaseline.start(
                    transport,
                    False,
                    audit=lambda ev, **kw: audit_events.append((ev, kw)),
                    keep_previous_archives=1,
                )
                self.assertEqual(started["data"]["state"], "running")
                self.assertEqual(started["data"]["keep_previous_archives"], 1)
                self.assertEqual(started["data"]["archives_to_prune_on_success"], [a_oldest.name])

                deadline = time.monotonic() + 5.0
                st = None
                while time.monotonic() < deadline:
                    st = rebaseline.status(fixture.config)
                    if st and st["state"] != "running":
                        break
                    time.sleep(0.05)

            self.assertIsNotNone(st)
            self.assertEqual(st["state"], "completed")
            self.assertEqual(st["result"]["data"]["pruned_old_archives"], [a_oldest.name])
            self.assertEqual(st["result"]["data"]["pruned_old_archives_count"], 1)
            self.assertFalse(a_oldest.exists())
            self.assertTrue(a_prev.exists())
            self.assertTrue(a_new.exists())
            self.assertTrue(manual.exists())

            res_events = [kw for ev, kw in audit_events if ev == "rebaseline-result"]
            self.assertEqual(len(res_events), 1)
            self.assertEqual(res_events[0]["pruned_old_archives"], [a_oldest.name])
            self.assertEqual(res_events[0]["pruned_old_archives_count"], 1)

    def test_write_guidance_save_pending_without_archive_anchor(self) -> None:
        from citavi_bridge_mcp.tools import write_guidance

        plan = {"pending_plan_sha256": "a" * 64}
        g_missing = write_guidance({"outcome": "success", "save_pending": True, "archive_anchor_valid": False, **plan}, read_only=False)
        self.assertFalse(g_missing["write_ready"])
        self.assertIn("create_archive", g_missing["next_step"])
        self.assertIn("verify_archive_evidence", g_missing["next_step"])
        self.assertIn("archive_evidence_path", g_missing["next_step"])

        g_valid = write_guidance({"outcome": "success", "save_pending": True, "archive_anchor_valid": True, **plan}, read_only=False)
        self.assertFalse(g_valid["write_ready"])
        self.assertIn("save_project", g_valid["next_step"])
        self.assertNotIn("create_archive", g_valid["next_step"])

        # After a failed save the bridge names no plan. Another save_project or archive would only be refused.
        g_failed = write_guidance({"outcome": "success", "save_pending": True, "archive_anchor_valid": False}, read_only=False)
        self.assertFalse(g_failed["write_ready"])
        self.assertIn("nicht mehr an", g_failed["next_step"])
        self.assertNotIn("create_archive", g_failed["next_step"])

        # With different releases no archive can be made, and an older bridge does not tell a failed save from an open plan.
        # Only the person can save then, whatever else is known.
        for known in ({}, {"archive_anchor_valid": False}, {"archive_anchor_valid": True}, plan):
            g_mixed = write_guidance({"outcome": "success", "save_pending": True, "bridge_release": "1.2.0", "adapter_release": "1.3.0", **known},
                                     read_only=False)
            self.assertFalse(g_mixed["write_ready"])
            for part in ("1.2.0", "1.3.0", "selbst zu speichern", "Add-on", "compare_write_state"):
                self.assertIn(part, g_mixed["next_step"])
            for part in ("gescheitert", "save_project", "create_archive"):
                self.assertNotIn(part, g_mixed["next_step"])

        # After restart, comparison_required MUST take priority over save_pending/archive_anchor_valid=False.
        g_restart = write_guidance(
            {"outcome": "success", "comparison_required": True, "initial_plan_binding": False,
             "save_pending": True, "archive_anchor_valid": False},
            read_only=False,
        )
        self.assertFalse(g_restart["write_ready"])
        self.assertIn("compare_write_state", g_restart["next_step"])
        self.assertNotIn("create_archive", g_restart["next_step"])

    def test_export_attributes_drift_details_parsed(self) -> None:
        import xml.etree.ElementTree as ET
        from citavi_bridge_mcp.write_transport import _parse_drift

        drift = ET.fromstring(
            "<drift addedCount='0' removedCount='0' modifiedCount='0'>"
            "<changedSection name='CitaviExchangeData' reason='export-attributes'>"
            "<detail element='@Changeset' before='2430' after='2431'/>"
            "</changedSection></drift>"
        )
        summary = _parse_drift(drift, {})
        self.assertEqual(summary["changed_sections"][0]["reason"], "export-attributes")
        self.assertEqual(
            summary["changed_sections"][0]["details"],
            [{"element": "@Changeset", "before": "2430", "after": "2431"}],
        )
        self.assertIn("@Changeset: '2430' -> '2431'", summary["explanation"])


if __name__ == "__main__":
    unittest.main()
