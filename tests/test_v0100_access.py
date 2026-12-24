"""Session access, packaging and documentation, using only synthetic endpoints."""
import ast
from pathlib import Path
import tempfile
import unittest

from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.hints import hint_for_code
from citavi_bridge_mcp.safety import BridgeError
from citavi_bridge_mcp.tools import Tools
from fixtures import Fixture, RID

ROOT = Path(__file__).resolve().parents[1]


class Access(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fx = Fixture(Path(temp.name).resolve(), cloud=True)
        self.addCleanup(self.fx.close)

    def test_pdf_status_is_distinct_from_write_grant(self):
        values = iter((None, "true", "false", "yes"))

        def status(c):
            r = self.fx.response(c)
            r.attrib.update(name=self.fx.config.project_name, type=self.fx.config.project_type,
                            total="1", writes="True", dirty="False")
            value = next(values)
            if value is not None:
                r.set("pdfReadAllowed", value)
            self.fx.send(c, r)

        self.fx.start(status)
        reader = Tools(FileClient(self.fx.config))
        for available, allowed in ((False, False), (True, True), (True, False), (False, False)):
            result = reader.bridge_status()["control"]
            self.assertIs(result["bridge_writes_enabled"], True)
            self.assertIs(result["pdf_read_allowed"], allowed)
            self.assertIs(result["pdf_read_gate_available"], available)

    def test_write_readiness_requires_current_authority_and_clean_status(self):
        from citavi_bridge_mcp.config import BRIDGE_RELEASE
        from citavi_bridge_mcp.tools import write_guidance
        control = dict(bridge_release=BRIDGE_RELEASE, adapter_release=BRIDGE_RELEASE, write_selected=True,
                       bridge_writes_enabled=True, sdk_dirty=False)
        self.assertTrue(write_guidance(control, False)["write_ready"])
        self.assertFalse(write_guidance(control, True)["write_ready"])
        self.assertFalse(write_guidance(control, False, missing=True)["write_ready"])
        for change in (dict(bridge_release="0.11.0"), dict(write_selected=False), dict(sdk_dirty=True),
                       dict(comparison_required=True), dict(permanent_save_blocked=True), dict(initial_plan_binding=True),
                       dict(save_pending=True), dict(archive_anchor_valid=False), dict(bridge_writes_enabled=False), dict(outcome="failed-or-unknown")):
            value = write_guidance(dict(control, **change), False)
            self.assertFalse(value["write_ready"], change)
            self.assertTrue(value["next_step"])
            if "bridge_release" in change:
                for version in (BRIDGE_RELEASE, "0.11.0"):
                    self.assertIn(version, value["next_step"])
            for key, steps in (("initial_plan_binding", ("prepare_change", "create_archive", "snapshot_or_plan_path=plan_path", "archive_evidence_path", "save_project")),
                               ("archive_anchor_valid", ("rebaseline_write_state ohne archive_evidence_path",))):
                if key in change:
                    places = [value["next_step"].index(step) for step in steps]
                    self.assertEqual(places, sorted(places))

    def test_legacy_macro_cannot_bypass_pdf_switch(self):
        from citavi_bridge_mcp.write_transport import PlanWriteTransport
        reader = FileClient(self.fx.config)
        writer = PlanWriteTransport(self.fx.config, write_mode="CloudTestWrites")
        for version in ("0.9.0", "0.10.0", "0.10.1", "0.19.0", None, "", "1.0.0 "):
            self.fx.manifest.attrib.update(planProtocol="1", cloudMode="CloudTestWrites")
            if version is None:
                self.fx.manifest.attrib.pop("bridgeVersion", None)
            else:
                self.fx.manifest.set("bridgeVersion", version)
            self.fx.write_manifest()
            for op in ("pdf-index-catalog", "pdf-extract-text", "pdf-search-text", "export-attachment",
                       "prepare-write-plan", "apply-write-plan", "create-archive"):
                with self.subTest(operation=op, version=version), self.assertRaises(BridgeError) as ctx:
                    if op in ("pdf-index-catalog", "pdf-extract-text", "pdf-search-text", "export-attachment"):
                        reader._execute_read(op, {})
                    else:
                        writer._execute_write_op(op, {})
                self.assertEqual(ctx.exception.code, "pdf-gate-version-mismatch")
                self.assertFalse(list(self.fx.session.glob("*.request.xml")))

    def test_write_pdf_denial_redacts_text_without_changing_failure_evidence(self):
        import xml.etree.ElementTree as ET
        from citavi_bridge_mcp.safety import format_error_envelope
        from citavi_bridge_mcp.write_transport import PlanWriteTransport

        self.fx.manifest.attrib.update(planProtocol="1", cloudMode="CloudTestWrites")
        self.fx.write_manifest()
        writer = PlanWriteTransport(self.fx.config, write_mode="CloudTestWrites")
        marker = "private synthetic snippet"
        cases = iter([
            ("pdf-read-disabled", False, False),
            ("pdf-read-disabled", True, False),
            ("pdf-read-disabled", False, False),
            ("pdf-read-disabled", True, True),
            ("unrelated-error", False, False),
        ])

        def reject(command):
            code, inner, attempted = next(cases)
            response = self.fx.response(command)
            response.attrib.update(ok="false", errorCode=code, mutationAttempted=str(attempted).lower(),
                                   failurePhase="during-mutation" if attempted else "before-mutation")
            if inner:
                response.set("innerError", marker + " (inner)")
            ET.SubElement(response, "error").text = marker
            self.fx.send(command, response)

        self.fx.start(reject)
        for op in ("create-archive", "prepare-write-plan", "apply-write-plan"):
            with self.assertRaises(BridgeError) as ctx:
                writer._execute_write_op(op, {})
            exc = ctx.exception
            envelope = format_error_envelope(exc, hint_resolver=hint_for_code)
            self.assertEqual(exc.code, "pdf-read-disabled")
            self.assertEqual(exc.outcome, "rejected-before-mutation")
            self.assertIs(exc.details["project_mutated"], False)
            self.assertIs(exc.details["safe_to_retry_after_fix"], True)
            self.assertNotIn("bridge_error", exc.details)
            self.assertNotIn(marker, repr(envelope))
            self.assertIn("Citavi", envelope["control"]["hint"])

        with self.assertRaises(BridgeError) as ctx:
            writer._execute_write_op("apply-write-plan", {})
        self.assertEqual(ctx.exception.outcome, "failed-or-unknown")
        self.assertNotIn(marker, repr(format_error_envelope(ctx.exception)))

        with self.assertRaises(BridgeError) as ctx:
            writer._execute_write_op("prepare-write-plan", {})
        self.assertEqual(ctx.exception.code, "bridge-rejected-before-mutation")
        self.assertEqual(format_error_envelope(ctx.exception)["data"]["bridge_error"], marker)

    def test_native_denial_never_produces_bytes_or_text(self):
        import xml.etree.ElementTree as ET

        def reject(c):
            r = self.fx.response(c)
            r.attrib.update(ok="false", errorCode="pdf-read-disabled", mutationAttempted="false",
                            failurePhase="before-mutation")
            ET.SubElement(r, "error").text = "synthetic private content"
            self.fx.send(c, r)

        self.fx.start(reject)
        reader = FileClient(self.fx.config)
        for call in (lambda: reader.pdf_search_text(RID, RID, "test"),
                     lambda: reader.pdf_extract_text(RID, RID), lambda: reader.export_attachment(RID, RID)):
            with self.assertRaises(BridgeError) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "pdf-read-disabled")
            self.assertEqual(ctx.exception.outcome, "rejected-before-mutation")
            self.assertNotIn("synthetic private content", repr(ctx.exception.details))
            self.assertIn("Citavi", hint_for_code(ctx.exception.code))
        self.assertEqual(list(self.fx.output.iterdir()), [])


class Distribution(unittest.TestCase):
    def test_licenses(self):
        for name in ("LICENSE", "NOTICE.md", "bridge/CitaviBridge.cs.in"):
            content = (ROOT / name).read_text(encoding="utf-8-sig")
            self.assertIn("Permission is hereby granted", content)
            self.assertIn("THE SOFTWARE IS PROVIDED", content)
            if name != "LICENSE":
                self.assertIn("Copyright (c) 2026 Dennis Hertell", content)
                self.assertIn("Copyright (c) 2026 citavi-file-bridge contributors", content)

    def test_tools_documented(self):
        import re
        names = set()
        for module in ("server", "guided_setup"):
            source = (ROOT / "src/citavi_bridge_mcp" / (module + ".py")).read_text(encoding="utf-8-sig")
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.AsyncFunctionDef) and node.decorator_list:
                    if any(isinstance(d, ast.Call) and ast.unparse(d.func) in ("register", "server.tool")
                           for d in node.decorator_list):
                        names.add(node.name)
        tables = (ROOT / "docs/WERKZEUGE.md").read_text(encoding="utf8")
        listed = re.findall(r"^\| `([a-z_]+)` \|", tables, re.M)
        self.assertEqual(sorted(names), sorted(listed))
        self.assertEqual(len(names), 88)
