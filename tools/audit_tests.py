#!/usr/bin/env python3
"""Find tests that pass without asserting anything.

An earlier audit of print options reported four as broken and two
of them were not: its test input was a single-page PDF, so the page-range
and page-set checks could not have had an effect either way. A green that
covers no path — the same failure as a probe that never fires, arriving
from the fixture rather than from the code.

The general case is hard to detect automatically. The degenerate case is
not: a test that reaches its end without evaluating a single assertion
passes unconditionally, and the usual cause is a loop it was built around
iterating zero times.

This runs the suite once, with every `assert*` on `TestCase` counted per
test, and reports any test that made none. tools/run-tests.sh runs the suite
through it, so the tests and the audit share one pass. It lives outside the
suite on purpose: as a test it would discover itself, run the suite inside
the suite, and recurse.

    tools/audit_tests.py              run the suite and audit it (parallel)
    tools/audit_tests.py -k PATTERN   only the tests matching PATTERN
    tools/audit_tests.py -j N         number of worker processes (default: CPU count, max 12)
    tools/audit_tests.py --fast       skip GUI and discrimination suites
    tools/audit_tests.py --self-test  prove the auditor can fail

Exit codes: 0 clean, 1 a test failed or asserted nothing, 2 the audit did
not run.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import contextlib
import io
import multiprocessing
import os
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Enough tests that an empty or broken discovery is obvious rather than
# reported as a clean run.
MINIMUM_EXPECTED = 50

# Modules skipped by --fast for rapid inner-loop iteration.
FAST_EXCLUDES = frozenset({
    "test_gui",
    "test_qt_frontend",
    "test_stencilcraft_gtk",
    "test_stencilcraft_qt",
    "test_discrimination",
})

# Modules scheduled first (largest-first LPT) so slow shards do not sit at the tail.
HEAVY_MODULES = frozenset({
    "test_discrimination",
    "test_gui",
    "test_qt_frontend",
    "test_stencilcraft_gtk",
    "test_stencilcraft_qt",
    "test_studio3",
    "test_native_verify_scan",
    "test_pixscan",
})

SHARD_SIZE = 20
SMALL_BATCH_SIZE = 40


def _instrument():
    """Replace every assert* with a counting wrapper. Returns (counts, undo).

    Only names beginning with `assert`. An earlier version also took
    anything starting with `fail`, which swallowed `failureException` —
    a class, not a method — and turned every assertion failure into a
    TypeError deep inside unittest.
    """
    counts: dict[str, int] = {}
    current: list[str | None] = [None]
    saved = []
    for name in dir(unittest.TestCase):
        if not name.startswith("assert"):
            continue
        fn = getattr(unittest.TestCase, name)
        if not callable(fn) or isinstance(fn, type):
            continue
        saved.append((name, fn))

        def make(f):
            def wrapper(self, *args, **kwargs):
                if current[0]:
                    counts[current[0]] = counts.get(current[0], 0) + 1
                return f(self, *args, **kwargs)
            return wrapper
        setattr(unittest.TestCase, name, make(fn))

    def undo():
        for name, fn in saved:
            setattr(unittest.TestCase, name, fn)

    return counts, current, undo


def _result_class(counts, current):
    class Watch(unittest.TextTestResult):
        def startTest(self, test):
            current[0] = test.id()
            counts.setdefault(current[0], 0)
            super().startTest(test)

        def addSkip(self, test, reason):
            counts.pop(test.id(), None)
            super().addSkip(test, reason)
    return Watch


def audit(suite, stream=None, verbosity=1):
    """Run `suite`, counting assertions per test. Returns (counts, result)."""
    counts, current, undo = _instrument()
    try:
        result = unittest.TextTestRunner(
            stream=stream or io.StringIO(), verbosity=verbosity,
            resultclass=_result_class(counts, current)).run(suite)
    finally:
        undo()
    return counts, result


def _iter_test_ids(suite):
    """Yield dotted test IDs from a possibly nested TestSuite."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_test_ids(item)
        else:
            yield item.id()


def _module_of(test_id: str) -> str:
    parts = test_id.split(".")
    if len(parts) >= 2 and parts[0] == "tests":
        return parts[1]
    return parts[0]


def _partition_tests(test_ids: list[str]) -> list[list[str]]:
    """Group test IDs into balanced shards, scheduling heavy modules first."""
    by_class: dict[tuple[str, str], list[str]] = defaultdict(list)
    for tid in test_ids:
        parts = tid.rsplit(".", 2)
        if len(parts) == 3:
            key = (parts[0], parts[1])
        else:
            key = (parts[0], "")
        by_class[key].append(tid)

    heavy_chunks: list[list[str]] = []
    small_ids: list[str] = []
    for (mod_path, _cls_name), ids in sorted(by_class.items()):
        mod_name = mod_path.rsplit(".", 1)[-1]
        if mod_name == "test_discrimination":
            heavy_chunks.append(ids)
        elif mod_name in HEAVY_MODULES or len(ids) > SHARD_SIZE + 5:
            for i in range(0, len(ids), SHARD_SIZE):
                heavy_chunks.append(ids[i:i + SHARD_SIZE])
        else:
            small_ids.extend(ids)

    small_chunks: list[list[str]] = [
        small_ids[i:i + SMALL_BATCH_SIZE]
        for i in range(0, len(small_ids), SMALL_BATCH_SIZE)
    ]

    # Put discrimination first (runs as one chunk), then heavy shards largest-first, then small batches.
    heavy_chunks.sort(
        key=lambda chunk: (
            0 if _module_of(chunk[0]) == "test_discrimination" else 1,
            -len(chunk),
        )
    )
    return heavy_chunks + small_chunks


def _run_chunk(chunk_ids: list[str]):
    """Run one shard in a clean worker process with isolated config/templates dirs."""
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["CUTLINE_CONFIG"] = os.path.join(scratch, "config")
        os.environ["CUTLINE_TEMPLATES"] = os.path.join(scratch, "templates")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if os.environ.get("DISPLAY"):
            os.environ.setdefault("GDK_BACKEND", "x11")
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromNames(chunk_ids)
        buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            counts, result = audit(suite, stream=buf, verbosity=1)
        ok = result.wasSuccessful()
        return counts, result.testsRun, len(result.skipped), ok, buf.getvalue()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("-k", dest="patterns", action="append", default=[])
    parser.add_argument("-j", "--jobs", dest="jobs", type=int, default=None)
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        print(f"unknown arguments: {' '.join(unknown)}", file=sys.stderr)
        return 2

    if args.self_test:
        # Prove the auditor notices a silent test, since it is itself a
        # check that has only ever agreed.
        class Silent(unittest.TestCase):
            def test_asserts_nothing(self):
                for _ in []:                      # never runs
                    self.fail("unreachable")

            def test_asserts_something(self):
                self.assertTrue(True)

        counts, _ = audit(unittest.TestLoader().loadTestsFromTestCase(Silent))
        silent = [t for t, n in counts.items() if n == 0]
        ok = len(silent) == 1 and silent[0].endswith("test_asserts_nothing")
        print("self-test:", "the auditor sees a silent test" if ok
              else f"BROKEN - counted {counts}")
        return 0 if ok else 2

    t0 = time.perf_counter()
    loader = unittest.TestLoader()
    if args.patterns:
        loader.testNamePatterns = [p if "*" in p else f"*{p}*" for p in args.patterns]
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    all_ids = [
        tid for tid in _iter_test_ids(suite)
        if not (args.fast and _module_of(tid) in FAST_EXCLUDES)
    ]

    default_jobs = min(os.cpu_count() or 1, 12)
    jobs = default_jobs if args.jobs is None else max(1, args.jobs)

    if jobs == 1 or len(all_ids) <= 30:
        if args.fast:
            suite = loader.loadTestsFromNames(all_ids)
        counts, result = audit(suite, stream=sys.stderr, verbosity=2)
        if not result.wasSuccessful():
            return 1
        tests_run = result.testsRun
        skipped = len(result.skipped)
    else:
        chunks = _partition_tests(all_ids)
        worker_count = min(jobs, len(chunks))
        counts = {}
        tests_run = 0
        skipped = 0
        all_ok = True
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=worker_count, mp_context=ctx) as pool:
            futures = [pool.submit(_run_chunk, chunk) for chunk in chunks]
            for fut in as_completed(futures):
                c_counts, c_run, c_skip, c_ok, c_output = fut.result()
                counts.update(c_counts)
                tests_run += c_run
                skipped += c_skip
                if not c_ok:
                    all_ok = False
                    print(c_output, file=sys.stderr)
        elapsed = time.perf_counter() - t0
        print(
            f"Ran {tests_run} tests in {elapsed:.1f}s "
            f"({worker_count} workers, {len(chunks)} shards, {skipped} skipped)",
            file=sys.stderr,
        )
        if not all_ok:
            return 1

    if not args.patterns and not args.fast and len(counts) < MINIMUM_EXPECTED:
        print(f"only {len(counts)} tests discovered; the audit did not run",
              file=sys.stderr)
        return 2

    silent = sorted(t for t, n in counts.items() if n == 0)
    one = sum(1 for n in counts.values() if n == 1)
    print(f"{len(counts)} tests, {len(silent)} asserting nothing, "
          f"{one} asserting once")
    if silent:
        print("\nThese pass unconditionally:", file=sys.stderr)
        for t in silent:
            print(f"  {t}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
