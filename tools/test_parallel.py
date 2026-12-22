"""Run the full unittest suite in parallel, with a private source tree per process."""
from __future__ import annotations

import argparse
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
# Start the real environment upgrades and subprocess tests early. This is
# scheduling only: discovery, not this list, determines which tests run.
LONG_RUNNING = (
    "test_rc7_review_regressions", "test_portable_stdio", "test_rc4_review_regressions",
    "test_rc8_review_regressions", "test_review_regressions", "test_server", "test_build",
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


def run_module(name, expected, verbose):
    tests = groups[name]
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
    parser.add_argument("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1))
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

    order = sorted(modules, key=lambda name: (
        LONG_RUNNING.index(name) if name in LONG_RUNNING else len(LONG_RUNNING),
        -len(modules[name]),
    ))
    total = skipped = 0
    ok = True
    with tempfile.TemporaryDirectory(prefix="cb") as directory:
        base = Path(directory).resolve()
        if base.is_relative_to(ROOT):
            parser.error("Set TEMP outside the repository")
        with ProcessPoolExecutor(min(args.jobs, len(order)), mp_context=multiprocessing.get_context("spawn"),
                                 initializer=prepare_worker, initargs=(base,)) as pool:
            pending = {
                pool.submit(run_module, name, [case.id() for case in modules[name]], args.verbose): name
                for name in order
            }
            for future in as_completed(pending):
                seconds, count, skips, passed, output = future.result()
                total += count
                skipped += skips
                ok &= passed
                print(f"{'OK' if passed else 'FAIL'} {pending[future]}  {count} tests, "
                      f"{skips} skipped, {seconds:.2f}s", flush=True)
                if output:
                    print(output, flush=True)
    ok &= total == sum(map(len, modules.values()))
    print(f"{'OK' if ok else 'FAILED'}: {total} tests, {skipped} skipped in {time.perf_counter() - start:.2f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
