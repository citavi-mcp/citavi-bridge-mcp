"""1.4.0: a reply that is briefly locked is read again. The order itself is never sent twice."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from citavi_bridge_mcp import client as client_module
from citavi_bridge_mcp import write_transport
from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.safety import BridgeError, read_bytes
from fixtures import Fixture


class LockedReply(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mcp-reply-")
        self.addCleanup(temp.cleanup)
        self.fixture = Fixture(Path(temp.name).resolve(), cloud=True)
        self.fixture.manifest.set("planProtocol", "1")
        self.fixture.manifest.set("cloudMode", "CloudTestWrites")
        self.fixture.write_manifest()
        self.addCleanup(self.fixture.close)
        self.reads = 0

    def locked(self, times, error):
        def read(path, limit):
            if path.name.endswith(".response.xml"):
                self.reads += 1
                if self.reads <= times:
                    if error == "half":
                        return read_bytes(path, limit)[:20]
                    raise PermissionError("locked")
            return read_bytes(path, limit)
        return mock.patch.multiple(client_module, read_bytes=read), mock.patch.multiple(write_transport, read_bytes=read)

    def run_locked(self, call, times, error="locked"):
        first, second = self.locked(times, error)
        with first, second:
            return call()

    def read_call(self):
        return FileClient(self.fixture.config).list_references(0, 10)

    def write_call(self):
        writer = write_transport.PlanWriteTransport(self.fixture.config, write_mode="CloudTestWrites",
                                                    now_fn=lambda: datetime.now(timezone.utc))
        return writer._execute_write_op("save", {}, ())

    def test_read_and_write_reply_survive_a_short_lock(self):
        self.fixture.start()
        for name, call, callback in (("read", self.read_call, self.fixture.normal),
                                     ("write", self.write_call,
                                      lambda c: self.fixture.send(c, self.fixture.response(c)))):
            for error in ("locked", "half"):
                with self.subTest(name=name, error=error):
                    self.fixture.callback = callback
                    self.reads, sent = 0, len(self.fixture.requests)
                    self.run_locked(call, 3, error)
                    self.assertEqual(len(self.fixture.requests), sent + 1)
                    self.assertEqual(self.reads, 4)

    def test_lasting_error_stays_failed_or_unknown(self):
        self.fixture.start()
        with mock.patch.object(client_module, "REPLY_REREAD_SECONDS", .3, create=True), \
                self.assertRaises(BridgeError) as caught:
            self.run_locked(self.read_call, 10_000)
        self.assertEqual(caught.exception.outcome, "failed-or-unknown")
        self.assertEqual(caught.exception.code, "response-io-or-format-error")
        self.assertGreater(self.reads, 2)
        self.assertEqual(len(self.fixture.requests), 1)


if __name__ == "__main__":
    unittest.main()
