"""1.4.0: a backup that takes longer than five minutes still ends in a finished rebaseline."""
import asyncio
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from mcp import Client

from citavi_bridge_mcp import archive_wait, process_check, write_transport
from test_rebaseline_jobs import Jobs


class LongArchive(Jobs):
    """Citavi writes the backup while the adapter's clock is moved forward."""

    def setUp(self):
        super().setUp()
        self.release.clear()
        self.offset = 0
        test = self

        class Clock:
            def __getattr__(self, name):
                return getattr(time, name)

            def monotonic(self):
                return time.monotonic() + test.offset

            def time(self):
                return time.time() + test.offset

        started = datetime(2020, 1, 1, tzinfo=timezone.utc)
        for patcher in (patch.object(write_transport, "time", Clock()), patch.object(archive_wait, "time", Clock()),
                        patch.object(process_check, "probe_windows_process", lambda pid: ("alive", started))):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def until_archive_runs(self):
        for _ in range(200):
            if "create-archive" in self.ops:
                return
            await asyncio.sleep(.02)
        self.fail("no create-archive")

    async def status(self, client):
        return (await client.call_tool("bridge_status", {})).structured_content

    async def test_more_than_five_minutes_completes_without_help(self):
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            await self.until_archive_runs()
            self.offset = 400
            await asyncio.sleep(.3)
            running = await self.status(client)
            self.assertEqual(running["data"]["rebaseline_job"]["state"], "running")
            self.assertEqual(running["data"]["rebaseline_job"]["phase"], "creating-archive")
            self.assertIn("elapsed_seconds", running["data"]["rebaseline_job"])
            self.release.set()
            _, job = await self.finish(client)
            self.assertEqual(job["state"], "completed", job)

    async def test_late_reply_is_adopted_and_status_never_asks_to_reconnect(self):
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            await self.until_archive_runs()
            self.offset = 1300
            for _ in range(200):
                response = await self.status(client)
                if response["data"]["rebaseline_job"]["state"] != "running":
                    break
                await asyncio.sleep(.03)
            self.assertEqual(response["data"]["rebaseline_job"]["state"], "failed")
            # Citavi is still writing, long after the twenty minutes.
            sent = len(self.ops)
            busy = await self.status(client)
            self.assertEqual(busy["control"]["outcome"], "success", busy)
            self.assertEqual(busy["data"]["archive"]["state"], "running")
            self.assertNotIn("verbinde", busy["control"]["next_step"].lower().replace("nicht neu verbinden", ""))
            self.assertEqual(len(self.ops), sent, "no request may queue behind the backup")
            # A new job waits for the running backup instead of starting a second one.
            await client.call_tool("rebaseline_write_state", {})
            await asyncio.sleep(.6)
            self.assertEqual(self.ops.count("create-archive"), 1, "no second backup behind the running one")
            self.release.set()
            _, job = await self.finish(client)
            self.assertEqual(job["state"], "completed", job)
            self.assertTrue(job["result"]["data"]["archive_reused"])
            self.assertEqual(self.ops.count("create-archive"), 1)

    async def test_a_closed_bridge_window_ends_the_wait(self):
        config = self.fx.config
        archive_wait.remember(config, "c" * 32, "d" * 32)
        folder = config.bridge_root / config.session
        (folder / ("c" * 32 + ".claimed.xml")).write_bytes(b"<command/>")
        self.assertEqual(archive_wait.pending(config)["state"], "running")
        manifest = folder / "manifest.xml"
        manifest.write_bytes(manifest.read_bytes().replace(b'state="open"', b'state="closed"'))
        self.assertEqual(archive_wait.pending(config)["state"], "lost")

    async def test_late_reply_is_not_adopted_after_the_project_changed(self):
        async with Client(self.server()) as client:
            await client.call_tool("rebaseline_write_state", {})
            await self.until_archive_runs()
            self.offset = 1300
            _, job = await self.finish(client)
            self.assertEqual(job["state"], "failed")
            self.offset = 0
            self.release.set()
            await asyncio.sleep(.3)
            self.doc = self.doc.replace(b"<Title>Test</Title>", b"<Title>Changed by hand</Title>")
            await client.call_tool("rebaseline_write_state", {})
            _, job = await self.finish(client)
            self.assertEqual(job["state"], "completed", job)
            self.assertFalse(job["result"]["data"]["archive_reused"])
            self.assertEqual(self.ops.count("create-archive"), 2)


# The inherited cases run in their own module.
for name in [n for n in vars(Jobs) if n.startswith("test_")]:
    setattr(LongArchive, name, None)
del Jobs

if __name__ == "__main__":
    unittest.main()
