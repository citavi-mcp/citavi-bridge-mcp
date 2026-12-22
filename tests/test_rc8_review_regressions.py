"""Regression tests closing all 2 P2 and 1 P3 setup-recovery findings from the RC7 review (mcp-0.3.0-rc8)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import host_adapter as host
import setup
from citavi_bridge_mcp import setup_tx
from citavi_bridge_mcp.safety import BridgeError, ClientLock


def _make_two_kits(base: Path) -> tuple[Path, Path, str, str]:
    from tools.build import regenerate_manifests

    def copy_kit(dest: Path) -> Path:
        dest.mkdir(parents=True)
        for item in ("pyproject.toml", "uv.lock", "host_adapter.py", "bootstrap.py", "setup.py",
                     "macro_addon.cs.in", "README.md", "LICENSE", "NOTICE.md", "PORTABLE.md", ".gitattributes", ".gitignore"):
            shutil.copy2(REPO / item, dest / item)
        for folder in ("src", "docs", "desktop", "bridge"):
            shutil.copytree(REPO / folder, dest / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (dest / "tests").mkdir()
        shutil.copy2(REPO / "tests/test_client.py", dest / "tests/test_client.py")
        regenerate_manifests(dest)
        return dest

    kit_a = copy_kit(base / "kit_a")
    kit_b = copy_kit(base / "kit_b")
    hints_b = kit_b / "src/citavi_bridge_mcp/hints.py"
    hints_b.write_text(hints_b.read_text(encoding="utf-8") + "\n# kit_b rc8 marker\n", encoding="utf-8")
    regenerate_manifests(kit_b)
    id_a = json.loads((kit_a / "kit-files.json").read_text())["kit_id"]
    id_b = json.loads((kit_b / "kit-files.json").read_text())["kit_id"]
    return kit_a, kit_b, id_a, id_b


class Rc8RecoveryRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rc8-rec-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # P2-A: Host startup acquires setup.lock BEFORE inspecting setup-transaction.json,
    #       holds it across reading machine.json, fails closed on lock error, and NEVER
    #       deletes a newer in_progress journal!
    # ------------------------------------------------------------------

    def test_p2_a_concurrent_host_startup_preserves_newer_in_progress_journal_and_fails_closed(self):
        conn = self.root / "conn-race"
        cloud_id = "c" + "8" * 32
        setup.initialize(conn, cloud_id, "RaceTest", sys.executable, root=REPO, sync_envs=False)
        before_machine = (conn / "machine.json").read_bytes()
        before_macro = (conn / "Citavi-Verbinden.cs").read_bytes()

        # 1. Held setup.lock MUST fail closed (never silently bypassed!)
        with ClientLock(conn / setup_tx.TX_LOCK, wait_seconds=0):
            with self.assertRaises(BridgeError) as ctx_lock:
                setup_tx.check_and_read_machine_locked(conn, lock_wait_seconds=0.05)
            self.assertEqual(ctx_lock.exception.code, "interrupted-setup-transaction")

        # 2. Exact RC7 P2-A race:
        #    Create a committed tx waiting for cleanup. Pause host immediately before ClientLock acquisition
        #    while a second process finalizes cleanup, starts a new update, overwrites Citavi-Verbinden.cs,
        #    and hard-exits leaving a NEW in_progress setup-transaction.json!
        old_tx_id = "0" * 32
        old_backup = conn / f".setup-tx-{old_tx_id}"
        (old_backup / "files").mkdir(parents=True)
        (conn / setup_tx.TX_FILE).write_text(json.dumps({
            "schema": 1,
            "tx_id": old_tx_id,
            "operation": "initialize",
            "state": "committed",
            "backup_dir": f".setup-tx-{old_tx_id}",
            "files": [],
            "envs": [],
        }), encoding="utf-8")

        # Preparing the two kits can be slower than the simulated crash on a busy host.
        # Only the actual second process belongs in the critical section.
        _, kit_b, _, _ = _make_two_kits(self.root / "race-kits")
        reached_lock = threading.Event()
        resume_host = threading.Event()
        orig_client_lock = setup_tx.ClientLock

        def pausing_lock(path, wait_seconds=10.0):
            if Path(path).name == setup_tx.TX_LOCK:
                reached_lock.set()
                if not resume_host.wait(120.0):
                    raise AssertionError("test host resumed without crash acknowledgement")
            return orig_client_lock(path, wait_seconds=wait_seconds)

        host_outcome: dict = {}

        def run_host():
            try:
                host.startup_context(conn, root=REPO)
                host_outcome["ok"] = True
            except BridgeError as exc:
                host_outcome["error"] = exc.code

        setup_tx.ClientLock = pausing_lock
        try:
            th = threading.Thread(target=run_host)
            th.start()
            self.assertTrue(reached_lock.wait(5.0))

            # Second process runs while host is paused right before setup.lock:
            # cleans old committed tx, starts new update, mutates Citavi-Verbinden.cs, and hard-exits!
            crash_script = (
                "import os, sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path\n"
                "orig = setup.replace_activation\n"
                "def crash_after_macro(path, data):\n"
                "    orig(path, data)\n"
                "    if path.name == 'Citavi-Verbinden.cs':\n"
                "        os._exit(99)\n"
                "setup.replace_activation = crash_after_macro\n"
                "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=False)\n"
            )
            # Modify macro payload slightly by pointing to a second kit copy so macro actually changes
            crashed = subprocess.run(
                [sys.executable, "-B", "-c", crash_script, str(conn), str(kit_b)],
                cwd=kit_b, capture_output=True, text=True, check=False,
            )
            self.assertEqual(crashed.returncode, 99)
            self.assertTrue((conn / setup_tx.TX_FILE).is_file())
            tx_after_crash = json.loads((conn / setup_tx.TX_FILE).read_text(encoding="utf-8"))
            self.assertEqual(tx_after_crash["state"], "in_progress")
            self.assertNotEqual(tx_after_crash["tx_id"], "oldcommit")
            self.assertNotEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)

            resume_host.set()
            th.join(15.0)
            self.assertFalse(th.is_alive(), "host did not complete its startup check")
        finally:
            resume_host.set()
            setup_tx.ClientLock = orig_client_lock

        # Host MUST fail closed AND preserve the newer in_progress journal untouched!
        self.assertEqual(host_outcome.get("error"), "interrupted-setup-transaction")
        self.assertTrue((conn / setup_tx.TX_FILE).is_file())
        tx_still = json.loads((conn / setup_tx.TX_FILE).read_text(encoding="utf-8"))
        self.assertEqual(tx_still["state"], "in_progress")
        self.assertEqual(tx_still["tx_id"], tx_after_crash["tx_id"])

        # recover restores previous consistent state cleanly and host startup succeeds again!
        rec = setup.recover_transaction(conn)
        self.assertEqual(rec["action"], "rolled-back")
        self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
        self.assertEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)
        self.assertFalse((conn / setup_tx.TX_FILE).exists())
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        host.startup_context(conn, root=REPO)

    # ------------------------------------------------------------------
    # P2-B: Hard crash at EVERY step of rollback & post-rollback cleanup recovers idempotently
    # ------------------------------------------------------------------

    def test_p2_b_crash_during_rollback_and_after_every_cleanup_step_recovers_cleanly(self):
        kit_a, kit_b, id_a, _id_b = _make_two_kits(self.root / "rb-kits")
        cloud_id = "c" + "6" * 32

        for crash_stage in ("during_file_restore", "after_rolled_back_before_rmtree", "after_rmtree_before_tx_unlink"):
            with self.subTest(crash_stage=crash_stage):
                conn = self.root / f"conn-{crash_stage}"
                subprocess.run(
                    [
                        sys.executable, "-B", "-c",
                        "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                        "setup.initialize(Path(sys.argv[1]), sys.argv[2], 'RollbackCrash', Path(sys.argv[3]), "
                        "root=Path(sys.argv[4]), sync_envs=False)",
                        str(conn), cloud_id, sys.executable, str(kit_a),
                    ],
                    cwd=kit_a, check=True,
                )
                # Synthetic env directories with markers to verify both envs roll back cleanly across crashes
                for env_name in setup_tx.ENV_NAMES:
                    (conn / env_name).mkdir()
                    (conn / env_name / "marker.txt").write_text("kit_a", encoding="utf-8")

                before_machine = (conn / "machine.json").read_bytes()
                before_macro = (conn / "Citavi-Verbinden.cs").read_bytes()

                # Crash mid-update (with synthetic env rename to kit_b markers) after overwriting macro & machine.json
                script = (
                    "import os, sys, shutil; sys.path.insert(0, 'src'); import setup; from citavi_bridge_mcp import setup_tx; from pathlib import Path\n"
                    "stage = sys.argv[3]\n"
                    "def fake_sync(conn, kit, uv, *, offline=False):\n"
                    "    for name in setup_tx.ENV_NAMES:\n"
                    "        d = Path(conn) / name; d.mkdir(exist_ok=True); (d / 'marker.txt').write_text('kit_b', encoding='utf-8')\n"
                    "setup.sync_environments = fake_sync\n"
                    "orig_pub = setup.publish_new\n"
                    "def fail_late(path, data, *a, **kw):\n"
                    "    if Path(path).name == 'CLAUDE.md': raise PermissionError('late fail')\n"
                    "    return orig_pub(path, data, *a, **kw)\n"
                    "setup.publish_new = fail_late\n"
                    "orig_atomic = setup_tx.atomic_replace\n"
                    "orig_try_rm = setup_tx._try_remove_tree\n"
                    "def hooked_atomic(path, data):\n"
                    "    orig_atomic(path, data)\n"
                    "    p = Path(path)\n"
                    "    if stage == 'during_file_restore' and p.name == 'machine.json':\n"
                    "        os._exit(91)\n"
                    "    if stage == 'after_rolled_back_before_rmtree' and p.name == setup_tx.TX_FILE and b'\"rolled_back\"' in data:\n"
                    "        os._exit(92)\n"
                    "def hooked_rm(path):\n"
                    "    ok = orig_try_rm(path)\n"
                    "    if stage == 'after_rmtree_before_tx_unlink' and Path(path).name.startswith('.setup-tx-'):\n"
                    "        os._exit(93)\n"
                    "    return ok\n"
                    "setup_tx.atomic_replace = hooked_atomic\n"
                    "setup_tx._try_remove_tree = hooked_rm\n"
                    "(Path(sys.argv[1]) / 'Workspace/CLAUDE.md').unlink()\n"
                    "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=True, offline=True)\n"
                )
                proc = subprocess.run(
                    [sys.executable, "-B", "-c", script, str(conn), str(kit_b), crash_stage],
                    cwd=kit_b, capture_output=True, text=True, check=False,
                )
                self.assertIn(proc.returncode, (91, 92, 93), proc.stderr)
                self.assertTrue((conn / setup_tx.TX_FILE).is_file())

                # Run recover TWICE (must be strictly idempotent!)
                rec1 = setup.recover_transaction(conn)
                self.assertTrue(rec1["recovered"], rec1)
                self.assertEqual(rec1["cleanup_pending"], [])
                rec2 = setup.recover_transaction(conn)
                self.assertEqual(rec2["action"], "none")
                self.assertFalse(rec2["recovered"])

                # Exact kit_a files + BOTH env markers + 0 leftover backups/journals
                self.assertEqual((conn / "machine.json").read_bytes(), before_machine)
                self.assertEqual((conn / "Citavi-Verbinden.cs").read_bytes(), before_macro)
                for env_name in setup_tx.ENV_NAMES:
                    self.assertEqual((conn / env_name / "marker.txt").read_text(encoding="utf-8"), "kit_a")
                self.assertFalse((conn / setup_tx.TX_FILE).exists())
                self.assertEqual(list(conn.glob(".setup-tx-*")), [])
                self.assertEqual(list(conn.glob("*.rollback-*")), [])

                # Subsequent host startup against kit_a succeeds cleanly!
                check_ok = subprocess.run(
                    [
                        sys.executable, "-B", "-c",
                        "import sys; sys.path.insert(0, 'src'); from pathlib import Path; import host_adapter; "
                        "_, cid, m = host_adapter.startup_context(sys.argv[1], root=Path(sys.argv[2])); print(m['kit_id'])",
                        str(conn), str(kit_a),
                    ],
                    cwd=kit_a, capture_output=True, text=True, check=True,
                )
                self.assertEqual(check_ok.stdout.strip().splitlines()[-1], id_a)

    # ------------------------------------------------------------------
    # P3-C: Locked post-commit backup keeps terminal journal retryable (never rolls back
    #       committed kit!), AND pre-WAL preparation failure cleans its staging directory
    # ------------------------------------------------------------------

    def test_p3_c_locked_backup_stays_retryable_and_pre_wal_failure_cleans_staging(self):
        kit_a, kit_b, id_a, id_b = _make_two_kits(self.root / "p3c-kits")
        cloud_id = "c" + "5" * 32
        conn = self.root / "conn-p3c"

        subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                "setup.initialize(Path(sys.argv[1]), sys.argv[2], 'CleanupTest', Path(sys.argv[3]), "
                "root=Path(sys.argv[4]), sync_envs=False)",
                str(conn), cloud_id, sys.executable, str(kit_a),
            ],
            cwd=kit_a, check=True,
        )

        # Part 1: Pre-WAL failure (Citavi-Verbinden.cs exclusively locked while Workspace/CLAUDE.md is copied first)
        # MUST leave 0 orphan .setup-tx-* staging folders!
        with ClientLock(conn / "Citavi-Verbinden.cs", wait_seconds=0):
            fail_prep = subprocess.run(
                [
                    sys.executable, "-B", "-c",
                    "import sys; sys.path.insert(0, 'src'); import setup; from pathlib import Path; "
                    "setup.update(Path(sys.argv[1]), root=Path(sys.argv[2]), sync_envs=False)",
                    str(conn), str(kit_b),
                ],
                cwd=kit_b, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(fail_prep.returncode, 0)
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        self.assertFalse((conn / setup_tx.TX_FILE).exists())
        self.assertEqual(json.loads((conn / "machine.json").read_text())["kit_id"], id_a)

        # Part 2: Locked backup file during post-commit cleanup keeps committed REPO kit intact,
        # reports cleanup_pending, preserves committed setup-transaction.json, and finishes cleanup once unlocked!
        repo_id = host.kit_identity(REPO)
        locked_holder: dict = {}
        orig_try_rm = setup_tx._try_remove_tree

        def hold_lock_on_first_cleanup(path: Path) -> bool:
            p = Path(path)
            if p.name.startswith(".setup-tx-") and "handle" not in locked_holder:
                # Hold a real open file inside the backup dir so Windows rmtree cannot remove it!
                target_bak = next((p / "files").glob("*.bak"))
                locked_holder["handle"] = open(target_bak, "rb")
                locked_holder["dir"] = p
            return orig_try_rm(path)

        setup_tx._try_remove_tree = hold_lock_on_first_cleanup
        try:
            res = setup.update(conn, root=REPO, sync_envs=False)
        finally:
            setup_tx._try_remove_tree = orig_try_rm

        try:
            # Update committed cleanly to REPO, NOT rolled back!
            self.assertEqual(res["machine"]["kit_id"], repo_id)
            self.assertTrue(res.get("cleanup_pending"))
            self.assertTrue((conn / setup_tx.TX_FILE).is_file())
            tx_pending = json.loads((conn / setup_tx.TX_FILE).read_text(encoding="utf-8"))
            self.assertEqual(tx_pending["state"], "committed")
            self.assertTrue(tx_pending["cleanup_pending"])

            # While still locked, recover reports cleanup-pending and keeps REPO intact
            rec_locked = setup.recover_transaction(conn)
            self.assertEqual(rec_locked["action"], "cleanup-pending")
            self.assertEqual(json.loads((conn / "machine.json").read_text())["kit_id"], repo_id)
            # Host startup ALSO still succeeds on committed kit while backup is locked
            host.startup_context(conn, root=REPO)
        finally:
            if "handle" in locked_holder:
                locked_holder["handle"].close()

        # Once unlocked, recover finishes cleanup and removes both .setup-tx-* and setup-transaction.json!
        rec_done = setup.recover_transaction(conn)
        self.assertEqual(rec_done["action"], "finalized-cleanup")
        self.assertEqual(rec_done["cleanup_pending"], [])
        self.assertFalse((conn / setup_tx.TX_FILE).exists())
        self.assertEqual(list(conn.glob(".setup-tx-*")), [])
        self.assertEqual(json.loads((conn / "machine.json").read_text())["kit_id"], repo_id)


if __name__ == "__main__":
    unittest.main()
