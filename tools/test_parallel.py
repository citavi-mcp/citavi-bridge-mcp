"""Run the full unittest suite in parallel, with a private source tree per process."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import io
import multiprocessing
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

from pruefe_privatdaten import SKIP, scan

ROOT = Path(__file__).resolve().parents[1]
# Start the real environment upgrades and subprocess tests early and spread
# their tests over the workers. This is scheduling only: discovery, not this
# list, determines which tests run.
LONG_RUNNING = (
    "test_rc8_review_regressions", "test_rc7_review_regressions", "test_portable_stdio", "test_portable",
    "test_rc18_rebind_and_compare", "test_client", "test_rc4_review_regressions", "test_rc3_review_regressions",
    "test_review_regressions", "test_server", "test_build",
)


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def discover(root):
    sys.path[:0] = [str(root), str(root / "src"), str(root / "tests")]
    loader = unittest.TestLoader()
    suite = loader.discover(str(root / "tests"))
    if loader.errors:
        raise RuntimeError("\n".join(loader.errors))
    groups = {}
    for case in cases(suite):
        groups.setdefault(type(case).__module__, []).append(case)
    if not groups:
        raise RuntimeError("No tests discovered")
    return groups


def prepare_worker(base):
    global groups
    # Some tests overwrite manifests and copy the whole checkout. Keep them
    # away from other workers, Git history and the developer's virtualenv.
    work = base / str(os.getpid())
    shutil.copytree(ROOT, work, symlinks=True, ignore=shutil.ignore_patterns(*SKIP))
    os.chdir(work)
    if os.environ.get("UV_TOOL_DIR"):
        os.environ["UV_TOOL_DIR"] = str(base / f"t{os.getpid()}")
        os.environ["UV_TOOL_BIN_DIR"] = str(base / f"b{os.getpid()}")
    groups = discover(work)


def units(modules):
    """One unit per test of a long module, one per module otherwise. Every test is in exactly one unit."""
    for name in sorted(modules, key=lambda name: (
        LONG_RUNNING.index(name) if name in LONG_RUNNING else len(LONG_RUNNING), -len(modules[name]),
    )):
        ids = [case.id() for case in modules[name]]
        yield from ((name, [test]) for test in ids) if name in LONG_RUNNING else ((name, ids),)


def run_unit(name, expected, verbose):
    tests = [case for case in groups[name] if case.id() in set(expected)]
    if [case.id() for case in tests] != expected:
        raise RuntimeError(f"Discovery changed for {name}")
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2 if verbose else 0)
    start = time.perf_counter()
    result = runner.run(unittest.TestSuite(tests))
    passed = result.wasSuccessful() and result.testsRun == len(expected)
    return (time.perf_counter() - start, result.testsRun, len(result.skipped),
            passed, stream.getvalue() if verbose or not passed else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j", "--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 12:
        parser.error("use 1 to 12 jobs")
    start = time.perf_counter()
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if scan(ROOT)["findings"]:
        parser.error("Check the source tree with tools/pruefe_privatdaten.py first")
    modules = discover(ROOT)
    # The build test normally also checks the sibling Git checkout, when
    # present. Do this once against the real tag before isolating the workers.
    sibling = ROOT.parent / "citavi-file-bridge"
    if (sibling / ".git").exists():
        from tools.build import verify_bridge_binding
        verify_bridge_binding(ROOT, bridge_repo=sibling)

    order = list(units(modules))
    open_units = Counter(name for name, _ in order)
    seconds, count, skips = Counter(), Counter(), Counter()
    failed = set()
    with tempfile.TemporaryDirectory(prefix="cb") as directory:
        base = Path(directory).resolve()
        if base.is_relative_to(ROOT):
            parser.error("Set TEMP outside the repository")
        with ProcessPoolExecutor(min(args.jobs, len(order)), mp_context=multiprocessing.get_context("spawn"),
                                 initializer=prepare_worker, initargs=(base,)) as pool:
            pending = {
                pool.submit(run_unit, name, tests, args.verbose): name
                for name, tests in order
            }
            for future in as_completed(pending):
                name = pending[future]
                taken, ran, left_out, passed, output = future.result()
                seconds[name] += taken
                count[name] += ran
                skips[name] += left_out
                open_units[name] -= 1
                if not passed:
                    failed.add(name)
                if output:
                    print(output, flush=True)
                if not open_units[name]:
                    print(f"{'FAIL' if name in failed else 'OK'} {name}  {count[name]} tests, "
                          f"{skips[name]} skipped, {seconds[name]:.2f}s", flush=True)
    total = count.total()
    ok = not failed and total == sum(map(len, modules.values()))
    print(f"{'OK' if ok else 'FAILED'}: {total} tests, {skips.total()} skipped in {time.perf_counter() - start:.2f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
