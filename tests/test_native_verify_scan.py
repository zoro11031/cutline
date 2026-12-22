"""Parity tests for the native verification scan and the faster Python scan.

The native scan replaces per-command and per-point work in
`verify.expectations_met`. Every result it gives must equal the Python one,
on real job streams, on each liveness probe's corrupted stream, and on
hand-written and random edge cases.
"""

from __future__ import annotations

import math
import os
import random
import struct
import unittest
from io import StringIO
from unittest import mock

from cutline import _native, actions, graphtec, importer, job, verify


def _reference_observed_motion_settings(commands):
    """`verify._observed_motion_settings` as it was before the state tuple was cached.

    A repeated pre-motion setup starts a fresh FF pair here too."""
    per_holder = {}
    pending_forces = {}
    pending_corners = {}
    selected = 1
    acceleration = None
    motion = []
    path = None

    fields = {"FX": "force", "!": "speed", "TF": "depth", "FC": "diameter",
              "FE": "lift", "FF": "corners"}
    for index, command in enumerate(commands):
        prefix = command[:1] if command.startswith("!") else command[:2]
        if prefix in fields:
            values = tuple(int(part) for part in command[len(prefix):].split(","))
            value_count = 2 if prefix in ("FC", "FF") and len(values) == 3 else 1
            holder = values[-1] if len(values) > value_count else 1
            value = values[:value_count] if prefix == "FF" else values[0]
            slot = per_holder.setdefault(holder, {})
            if prefix == "FX":
                seen = pending_forces.setdefault(holder, set())
                seen.add(value)
                slot["force"] = value if len(seen) == 1 else None
            elif prefix == "FF":
                seen_ff = pending_corners.setdefault(holder, [])
                seen_ff.append(value)
                if len(seen_ff) == 4 and not motion and verify._in_repeated_initial_setup(commands, index):
                    seen_ff = seen_ff[:2]
                if len(seen_ff) == 1:
                    slot["corners"] = value
                elif len(seen_ff) == 2 and seen_ff[0][1] == 0 and seen_ff[0][0] == seen_ff[1][0]:
                    slot["corners"] = seen_ff[1]
                else:
                    slot["corners"] = None
            else:
                slot[fields[prefix]] = value
        elif command in ("J1", "J2"):
            selected = int(command[1:])
            pending_forces.pop(selected, None)
            pending_corners.pop(selected, None)
        elif command.startswith("TJ"):
            acceleration = int(command[2:])
        elif command == "FY0" or command.startswith(("TB123,", "TB124,", "TB23,")):
            pending_forces.clear()
            pending_corners.clear()
        elif command.startswith("M"):
            path = None
        elif command.startswith("D"):
            tool = per_holder.get(selected, {})
            state = (selected, *(tool.get(k) for k in fields.values()), acceleration)
            if path is None:
                path = len(motion)
                motion.append(state)
                pending_forces.clear()
                pending_corners.clear()
            elif motion[path] != state:
                motion[path] = None
    return motion


_SCAN_PREFIXES = ("TB123,", "TB124,", "TB23,")


def _python_scan_fields(stream):
    """What the native scan reports, computed the way expectations_met did before it."""
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        d = verify.decode(stream)
    commands = d.commands
    xs = [x for p in d.paths for x, _ in p]
    ys = [y for p in d.paths for _, y in p]
    units = [v for p in d.paths for x, y in p for v in (graphtec.su(x), graphtec.su(y))]
    return dict(
        motion=_reference_observed_motion_settings(commands),
        path_lengths=[len(p) for p in d.paths],
        su_points=struct.pack(f"<{len(units)}q", *units),
        extrema=(min(xs), max(xs), min(ys), max(ys)) if xs else None,
        last_y=max((graphtec.su(y) for path in d.paths for _, y in path), default=0),
        n_commands=len(commands),
        first_motion=next((i for i, c in enumerate(commands)
                           if c.startswith((*_SCAN_PREFIXES, "M", "D"))), len(commands)),
        fy0=[i for i, c in enumerate(commands) if c == "FY0"],
        scan_commands=[(i, c.partition(",")[0]) for i, c in enumerate(commands)
                       if c.startswith(_SCAN_PREFIXES)],
        fe_ff=[i for i, c in enumerate(commands) if c.startswith(("FE", "FF"))],
    )


def _native_scan(stream):
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
        return verify._scan_native(stream)


def _curves_svg(count):
    paths = []
    for k in range(count):
        cx, cy = 20 + (k % 10) * 18, 20 + (k // 10) * 18
        d = f"M {cx} {cy} " + " ".join(
            f"C {cx + 3 * math.cos(a):.3f} {cy + 3 * math.sin(a):.3f} "
            f"{cx + 4 * math.cos(a + .2):.3f} {cy + 4 * math.sin(a + .2):.3f} "
            f"{cx + 3 * math.cos(a + .4):.3f} {cy + 3 * math.sin(a + .4):.3f}"
            for a in [i * .4 for i in range(16)]) + " Z"
        paths.append(f'<path d="{d}" fill="none" stroke="red"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="215.9mm" height="279.4mm" '
            f'viewBox="0 0 215.9 279.4">{"".join(paths)}</svg>')


_GROUPED_ART = """<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm"
    viewBox="0 0 279.4 215.9">
  <path d="M 55,50 L 85,50" style="stroke: blue; fill: none"/>
  <rect x="35" y="35" width="50" height="30" style="stroke: red; fill: none"/>
</svg>"""


_PORTRAIT_ART = """<svg xmlns="http://www.w3.org/2000/svg" width="180mm" height="200mm" viewBox="0 0 180 200">
  <rect x="40" y="40" width="50" height="30" style="stroke: red; fill: none"/>
</svg>"""


def _portrait_repeated_setup():
    """A Portrait has no J1, and with no scan or Track Enhancing nothing separates its two setups."""
    return dict(cutter="Silhouette Portrait 3", imported=importer.load_svg(StringIO(_PORTRAIT_ART)),
                use_document_page=True, registration=False, passes=2, depth=6,
                blade_options={"light_passes": 1, "light_force": 5, "sharpen_corners": True,
                               "corner_start_mm": 0.3, "corner_end_mm": 0.7, "track_enhancing": False})


def _job_cases():
    return [
        ("default", dict()),
        ("unregistered", dict(registration=False)),
        ("manual search", dict(auto_search=False)),
        ("four marks", dict(cutter="Silhouette Cameo 5 Alpha", pattern="four")),
        ("cameo 2", dict(cutter="Silhouette Cameo 2")),
        ("cameo 2 cut window", dict(cutter="Silhouette Cameo 2", registration=False,
                                    start_offset_mm=(3, 5), min_start_y_mm=25)),
        ("cut start offset", dict(registration=False, start_offset_mm=(3, 5), offset_mm=(0.35, -0.45))),
        ("scan start offset", dict(scan_offset_mm=(3, -2))),
        ("light pass at the minimum height", dict(
            registration=False, start_offset_mm=(3, 5), min_start_y_mm=30, offset_mm=(1, 2), passes=2, depth=6,
            blade_options={"light_passes": 1, "light_depth": 2})),
        ("return to start", dict(cutter="Silhouette Cameo 4", end_position="start", passes=2)),
        ("portrait repeated setup", _portrait_repeated_setup()),
        ("holder 2", dict(cutter="Silhouette Cameo 4", blade_options={"holder": 2}, depth=None)),
        ("sharpen corners", dict(blade_options={"sharpen_corners": True})),
        ("imported curves", dict(imported=importer.load_svg(StringIO(_curves_svg(30))))),
        ("imported unregistered", dict(imported=importer.load_svg(StringIO(_curves_svg(12))),
                                       registration=False)),
        ("grouped holders", dict(imported=importer.load_svg(StringIO(_GROUPED_ART)), send_mode="line",
                                 assignments=(actions.Assignment("#0000ff", "Pen, no blade", 2),
                                              actions.Assignment("#ff0000", "Plain paper test")),
                                 offset_mm=(0, 0))),
    ]


def _build_capturing(options):
    """Build a job and keep the arguments its verification was called with."""
    calls = []
    real = verify.expectations_met

    def capture(*args, **kwargs):
        calls.append((args[1:], kwargs))
        return real(*args, **kwargs)

    with mock.patch.object(verify, "expectations_met", capture):
        built = job.build(**options)
    return built, calls[0]


def _random_stream(rng):
    def num():
        return str(rng.choice((0, 0, 1, 2, 3, 5, -1, 10)))

    commands = []
    for _ in range(rng.randint(0, 40)):
        kind = rng.randrange(14)
        if kind == 0:
            commands.append("FX" + ",".join(num() for _ in range(rng.randint(1, 3))))
        elif kind == 1:
            commands.append("!" + ",".join(num() for _ in range(rng.randint(1, 2))))
        elif kind == 2:
            commands.append("TF" + ",".join(num() for _ in range(rng.randint(1, 2))))
        elif kind == 3:
            commands.append("FC" + ",".join(num() for _ in range(rng.choice((1, 2, 3, 4)))))
        elif kind == 4:
            commands.append("FE" + ",".join(num() for _ in range(rng.randint(1, 2))))
        elif kind == 5:
            commands.append("FF" + ",".join(num() for _ in range(rng.choice((2, 3, 3, 4)))))
        elif kind == 6:
            commands.append(rng.choice(("J1", "J2")))
        elif kind == 7:
            commands.append("TJ" + num())
        elif kind == 8:
            commands.append(rng.choice(("FY0", "TB123,1,2,3,4", "TB124,5,6,7,8", "TB23,9,10")))
        elif kind == 9:
            commands.append(f"M{rng.randint(-50, 400)},{rng.randint(-50, 400)}")
        elif kind == 10:
            commands.append(rng.choice(("TB99", "TB52,2", "SO0", "H", "")))
        else:
            commands.append(f"D{rng.randint(-50, 400)},{rng.randint(-50, 400)}")
    head = rng.choice((b"", b"\x1b\x04", b"\x1b\x04\x1b\x05"))
    return head + "".join(c + "\x03" for c in commands).encode("latin-1")


def _outcome(function, *args):
    try:
        return function(*args)
    except Exception as exc:  # noqa: BLE001
        return type(exc)


class PythonScanTests(unittest.TestCase):
    """The faster Python code must agree with the code it replaced."""

    def test_motion_settings_match_the_reference_on_random_streams(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        rng = random.Random(1031)
        for _ in range(300):
            stream = _random_stream(rng)
            commands = verify._decode_python(stream).commands
            try:
                expected = _reference_observed_motion_settings(commands)
            except IndexError:
                with self.assertRaises(IndexError):
                    verify._observed_motion_settings(commands)
                continue
            self.assertEqual(verify._observed_motion_settings(commands), expected, stream)

    def test_probes_edit_canonical_streams_as_the_command_list_does(self):
        # An ETX before the first command makes a stream non-canonical, so the
        # probes split it into a command list and rejoin it; on the canonical
        # stream they edit the bytes in place. Both must give the same bytes.
        rng = random.Random(2203)
        streams = [job.build(**options).stream for _, options in _job_cases()]
        streams += [_random_stream(rng) for _ in range(200)]
        probes = [corrupt for _, corrupt in verify.PROBES + verify.IMPORTED_PROBES]
        for stream in streams:
            head, body = verify._head_body(stream)
            listed = head + b"\x03" + body
            self.assertEqual(verify._split(stream), verify._split(listed))
            for corrupt in probes:
                self.assertEqual(_outcome(corrupt, stream), _outcome(corrupt, listed),
                                 (corrupt, stream))

    def test_python_decode_and_verification_match_on_job_streams(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        for name, options in _job_cases():
            with self.subTest(job=name), mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                built = job.build(**options)
                self.assertTrue(built.ok, built.rows)
                self.assertEqual(built.liveness_failures, [])
                commands = verify.decode(built.stream).commands
                self.assertEqual(verify._observed_motion_settings(commands),
                                 _reference_observed_motion_settings(commands))


class NativeVerifyScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            if not _native.available() or verify._native_scanners()[0] is None:
                raise unittest.SkipTest("native cutline_core library is not built")

    def setUp(self):
        # The native side runs even when the suite runs with CUTLINE_DISABLE_NATIVE=1.
        environ = mock.patch.dict(os.environ, {}, clear=False)
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)

    def assert_scan_parity(self, stream, *, required=True, expected=None):
        native = _native_scan(stream)
        if native is None:
            self.assertFalse(required, "the native scan refused a stream Python reads")
            return
        if expected is None:
            expected = _python_scan_fields(stream)
        for field, value in expected.items():
            self.assertEqual(getattr(native, field), value, field)

    def test_scan_matches_python_on_jobs_and_every_probe(self):
        for name, options in _job_cases():
            with self.subTest(job=name):
                built, (args, kwargs) = _build_capturing(options)
                self.assertTrue(built.ok, built.rows)
                self.assertEqual(built.liveness_failures, [])
                streams = [built.stream]
                for label, corrupt in verify.applicable_probes(built.rows):
                    broken = corrupt(built.stream)
                    if broken is not None:
                        streams.append(broken)
                self.assertGreater(len(streams), 3)
                for stream in streams:
                    self.assert_scan_parity(stream)
                    with mock.patch.dict(os.environ, {}, clear=False):
                        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
                        native = verify.expectations_met(stream, *args, **kwargs)
                    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                        python = verify.expectations_met(stream, *args, **kwargs)
                    self.assertEqual(native, python)
                with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                    self.assertEqual(verify.liveness_failures(built.stream, *args, **kwargs), [])

    def test_a_repeated_setup_keeps_its_corner_settings(self):
        built = job.build(**_portrait_repeated_setup())
        commands = verify.decode(built.stream).commands
        self.assertTrue(any(command.startswith("FF") and verify._in_repeated_initial_setup(commands, index)
                            for index, command in enumerate(commands)), "the job no longer repeats its setup")
        self.assertEqual([state[6] for state in _native_scan(built.stream).motion], [(3, 7), (3, 7)])
        self.assertTrue(built.ok, built.rows)

    def test_scan_matches_python_on_edge_cases(self):
        block = (b"FX10,1\x03TJ3\x03!5,1\x03FC18,1\x03FE1,1\x03FF3,0,1\x03FF3,7,1\x03"
                 b"FX10,1\x03TJ3\x03FC18,1\x03")
        move = b"M0,0\x03D1,1\x03"
        cases = [
            # The setup repeated exactly, with and without a depth, then every way it is not a repeat.
            block * 2 + move,
            b"TG1\x03" + (block + b"TF3,1\x03") * 2 + move,
            block + block.replace(b"!5", b"!4") + move,
            b"TF9,1\x03" + block * 2 + move,
            block * 3 + move,
            block.replace(b"FF3,0", b"FF4,0") * 2 + move,
            block * 2 + move + block * 2 + move,
            b"",
            b"\x1b",
            b"\x1b\x04\x03\x03",
            b"D10,20\x03D30,40\x03",
            b"M10,20\x03M30,40\x03D50,60\x03M70,80\x03",
            b"FX 12 , 1 \x03! +5 \x03M 10, -20\x03D 30 , 40\x03",
            b"J2\x03FX10,2\x03FX12,2\x03M0,0\x03D1,1\x03",
            b"FX10\x03FY0\x03FX12\x03M0,0\x03D1,1\x03",
            b"FX10\x03TB123,1,2,3,4\x03FX12\x03M0,0\x03D1,1\x03",
            b"FX10\x03M0,0\x03D1,1\x03!5\x03D2,2\x03D3,3\x03M4,4\x03D5,5\x03",
            b"TJ3\x03M0,0\x03D1,1\x03TJ2\x03D2,2\x03",
            b"FF5,0,1\x03FF5,7,1\x03M0,0\x03D1,1\x03",
            b"FF5,0,1\x03FF6,7,1\x03M0,0\x03D1,1\x03",
            b"FF0,3,1\x03FF0,7,1\x03M0,0\x03D1,1\x03",
            b"FF5,0,1\x03FF5\x03FF5,7,1\x03M0,0\x03D1,1\x03",
            b"FF5,2\x03J2\x03M0,0\x03D1,1\x03FF5,0,1,2\x03M0,0\x03D1,1\x03",
            b"FC18\x03FC1,2,1\x03FC3,4,2\x03J1\x03M0,0\x03D1,1\x03J2\x03M0,0\x03D1,1\x03",
            b"FE1,1\x03FE0\x03FE1,0\x03M0,0\x03D1,1\x03",
            b"M-20,40\x03D-40,-60\x03M2147483647,-2147483648\x03D0,0\x03",
            b"XX\x00YZ\x03TB99\x03M0,0\x03D20,40\x03",
            (b"TG1\x03FN0\x03"
             b"FX15,1\x03TJ3\x03!5,1\x03FC18,0,1\x03FE1,1\x03FF3,0,1\x03FF3,7,1\x03FX15,1\x03TJ3\x03FC18,0,1\x03TF3,1\x03"
             b"FX15,1\x03TJ3\x03!5,1\x03FC18,0,1\x03FE1,1\x03FF3,0,1\x03FF3,7,1\x03FX15,1\x03TJ3\x03FC18,0,1\x03TF3,1\x03"
             b"M0,0\x03D20,40\x03"),
            (b"TF10,1\x03"
             b"FX15,1\x03TJ3\x03!5,1\x03FC18,0,1\x03FE1,1\x03FF3,0,1\x03FF3,7,1\x03FX15,1\x03TJ3\x03FC18,0,1\x03TF3,1\x03"
             b"FX15,1\x03TJ3\x03!5,1\x03FC18,0,1\x03FE1,1\x03FF3,0,1\x03FF3,7,1\x03FX15,1\x03TJ3\x03FC18,0,1\x03TF3,1\x03"
             b"M0,0\x03D20,40\x03"),
        ]
        for stream in cases:
            with self.subTest(stream=stream):
                self.assert_scan_parity(stream)

    def test_streams_python_reads_differently_are_left_to_python(self):
        cases = [
            b"FF5\x03FF5\x03M0,0\x03D1,1\x03",      # Python raises IndexError
            b"FF5,2\x03FF5,0,1,2\x03M0,0\x03D1,1\x03",  # here too, for holder 2
            b"FX1_0\x03M0,0\x03D1,1\x03",           # int() accepts underscores
            b"FX\xa012\x03M0,0\x03D1,1\x03",        # and non-ASCII spaces
            b"FX\x03M0,0\x03D1,1\x03",
            b"TJ1,2\x03M0,0\x03D1,1\x03",
            b"M0,0\x03Dx,1\x03",
            b"FX99999999999999999999\x03M0,0\x03D1,1\x03",
        ]
        for stream in cases:
            with self.subTest(stream=stream):
                self.assertIsNone(_native_scan(stream))

    def test_scan_matches_python_on_random_streams(self):
        # High-volume fuzzing runs in Rust (verify_scan::tests); keep a focused
        # Python/Rust FFI parity check here without scanning each stream twice.
        rng = random.Random(20261217)
        for _ in range(300):
            stream = _random_stream(rng)
            try:
                expected = _python_scan_fields(stream)
            except IndexError:
                self.assertIsNone(_native_scan(stream))
                continue
            self.assert_scan_parity(stream, expected=expected)

    def test_wire_paths_match_python_and_the_cache_follows_changes(self):
        rng = random.Random(7)
        scheduled = [(i, tuple((rng.uniform(-5, 300), rng.uniform(-5, 300)) for _ in range(rng.randint(1, 20))))
                     for i in range(40)]
        scheduled.append((40, ((0.025, 0.075), (1, 2), (-0.025, 0.125))))
        for ox, oy in ((0.0, 0.0), (10.25, -3.5), (0.5, 0.5)):
            native = verify._wire_paths_native(scheduled, ox, oy)
            python = [[(graphtec.su(x - ox), graphtec.su(y - oy)) for x, y in points]
                      for _, points in scheduled]
            units = [v for path in python for point in path for v in point]
            self.assertEqual(native, ([len(p) for p in python], struct.pack(f"<{len(units)}q", *units)))
            self.assertEqual(verify._wire_paths_python(scheduled, ox, oy), python)
        # Replacing, adding or removing an entry is a different schedule.
        before = verify._wire_paths_native(scheduled, 0.0, 0.0)
        scheduled[3] = (3, ((1.0, 1.0), (2.0, 2.0)))
        after = verify._wire_paths_native(scheduled, 0.0, 0.0)
        self.assertNotEqual(after, before)
        self.assertEqual(after[0][3], 2)
        scheduled.append((41, ((5.0, 5.0),)))
        self.assertEqual(len(verify._wire_paths_native(scheduled, 0.0, 0.0)[0]), len(scheduled))
        self.assertEqual(len(verify._wire_paths_python(scheduled, 0.0, 0.0)), len(scheduled))
        # Coordinates of other types, and non-float offsets, go to Python.
        self.assertIsNone(verify._wire_paths_native([(0, ((True, 1.0),))], 0.0, 0.0))
        self.assertIsNone(verify._wire_paths_native([(0, ((1.0, 1.0),))], 0, 0.0))
        self.assertIsNone(verify._wire_paths_native([(0, ((math.nan, 1.0),))], 0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
