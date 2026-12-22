"""SDK-free XmlWriter/claim/response interoperability; never opens a Citavi project."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace

from fixtures import Fixture, RID
from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.tools import Tools, invoke


@contextmanager
def responder(*, cloud=False, mode="normal"):
    with tempfile.TemporaryDirectory(prefix="net-mcp-") as folder:
        fixture = Fixture(Path(folder).resolve(), cloud=cloud)
        client = FileClient(replace(fixture.config, timeout_seconds=3))
        directory = Path(__file__).resolve().parent / "net"
        ready, stop, result = (fixture.root / n for n in ("ready", "stop", "result.txt"))
        process = subprocess.Popen(["powershell.exe", "-NoProfile", "-File", str(directory/"run-responder.ps1"),
                    str(directory/"NetResponder.cs"), str(fixture.session), fixture.config.session,
                    fixture.config.project_key, fixture.config.project_path, fixture.config.project_name,
                    fixture.config.project_type, mode, str(stop), str(ready), str(result), "30"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 20
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.03)
            if not ready.exists():
                raise AssertionError("SDK-free .NET fixture did not become ready")
            yield Tools(client), fixture
        finally:
            stop.write_text("stop")
            try:
                stdout, stderr = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()  # Explicit owned synthetic helper only.
                stdout, stderr = process.communicate(timeout=5)
            fixture.close()
            if process.returncode != 0:
                raise AssertionError(stderr.decode(errors="replace"))
            if result.exists() and result.read_text(encoding="utf-8") != "stopped-normally":
                raise AssertionError(result.read_text(encoding="utf-8"))


@unittest.skipUnless(os.name == "nt", "Windows PowerShell 5.1 SDK-free responder")
class DotNetInterop(unittest.TestCase):
    def test_real_xmlwriter_error_child_reaches_python_data(self):
        with responder() as (tools, fixture):
            missing = "18000000-0000-0000-0000-000000000009"
            response = invoke(tools, "get_field", reference_id=missing, field="Title")
            self.assertEqual(response["control"]["outcome"], "failed-or-unknown")
            self.assertEqual(response["data"]["bridge_error"], "Titel-ID nicht im gebundenen Projekt: " + missing)
            # A failed read must not terminate the dispatcher.
            self.assertEqual(invoke(tools, "bridge_status")["control"]["outcome"], "success")

    def test_cloud_xmlwriter_reads_and_raw_cloud_snapshot_id(self):
        with responder(cloud=True) as (tools, fixture):
            status = tools.bridge_status()
            self.assertEqual(status["control"]["readScope"], "cloud-sdk-cache")
            self.assertFalse(status["control"]["remoteVerified"])
            self.assertEqual(tools.get_field(RID, "Title")["data"]["value"], "a\r\nb\rc")
            snapshot = tools.export_snapshot()
            self.assertTrue(Path(snapshot["data"]["path"]).exists())

    def test_bad_list_title_encoded_and_dispatcher_stays_available(self):
        with responder(mode="bad-title") as (tools, fixture):
            references = tools.list_references()["data"]["references"]
            self.assertEqual(references[0]["title"], "Plain title\r\nwith CRLF")
            raw = base64.b64decode(references[1]["title_base64"]).decode("utf-16-le")
            self.assertEqual(raw, "Imported \x01 control")
            self.assertEqual(tools.bridge_status()["control"]["outcome"], "success")


if __name__ == "__main__":
    unittest.main()
