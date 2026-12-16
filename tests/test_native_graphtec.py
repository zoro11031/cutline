"""Parity and liveness tests for the native Rust GP-GL stream decoder."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from cutline import _native, job, verify


def _decode_both(stream: bytes) -> tuple[verify.Decoded, verify.Decoded]:
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
        native_decoded = verify.decode(stream)
    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
        python_decoded = verify.decode(stream)
    return native_decoded, python_decoded


class NativeGraphtecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            if not _native.available():
                raise unittest.SkipTest("native cutline_core library is not built")

    def test_native_loader_and_disable_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            self.assertTrue(_native.available())
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertFalse(_native.available())

    def test_parity_on_default_registered_job(self):
        built = job.build()
        native_d, python_d = _decode_both(built.stream)
        self.assertEqual(native_d, python_d)
        self.assertEqual(len(native_d.paths), 8)
        self.assertTrue(native_d.preamble_present)
        self.assertEqual(native_d.scan_command, "TB123")

    def test_parity_on_unregistered_and_dialect_variants(self):
        streams = [
            job.build(registration=False).stream,
            job.build(auto_search=False).stream,
            job.build(cutter="Silhouette Cameo 5 Alpha", pattern="four").stream,
            job.build(cutter="Silhouette Cameo 2").stream,
            job.build(cutter="Silhouette Cameo 4", end_position="start", passes=2).stream,
        ]
        for stream in streams:
            native_d, python_d = _decode_both(stream)
            self.assertEqual(native_d, python_d)

    def test_parity_on_protocol_and_edge_cases(self):
        cases = [
            b"",
            b"\x1b\x04",
            b"\x1b",
            b"\x1b\x04\x1b\x05\x03\x03",
            b"TB52,0\x03TB23,1000,2000\x03J2\x03FX15\x03!8\x03TF5\x03TJ2\x03FC18\x03",
            b"TB52,9\x03TB124,100,200,30,40\x03FX10,1\x03!4,2\x03FC1,2,1\x03",
            b"M10,20\x03M30,40\x03D50,60\x03M70,80\x03",
            b"D10,20\x03D30,40\x03",
            b"M-20,40\x03D-40,-60",
            b"FX 12 , 1 \x03! +5 \x03M 10, -20\x03D 30 , 40\x03",
            b"XX\x00YZ\x03TB99\x03M0,0\x03D20,40\x03",
        ]
        for stream in cases:
            native_d, python_d = _decode_both(stream)
            self.assertEqual(native_d, python_d)

        # Verify bytearray input works identically.
        ba = bytearray(b"\x1b\x04TB99\x03FX12,1\x03M0,0\x03D20,40\x03")
        self.assertEqual(verify.decode(ba), verify._decode_python(bytes(ba)))

    def test_malformed_streams_raise_same_error(self):
        malformed = [
            b"FXabc\x03",
            b"!bad\x03",
            b"M100\x03",
            b"M100,200,300\x03",
            b"D10,bad\x03",
            b"TB123,10,bad\x03",
        ]
        for stream in malformed:
            with self.assertRaises(ValueError):
                verify.decode(stream)
            with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                with self.assertRaises(ValueError):
                    verify.decode(stream)

    def test_all_26_liveness_probes_pass_in_native_and_python_modes(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUTLINE_DISABLE_NATIVE", None)
            self.assertTrue(_native.available())
            native_job = job.build()

        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertFalse(_native.available())
            python_job = job.build()

        self.assertFalse(native_job.blocked)
        self.assertFalse(python_job.blocked)
        self.assertEqual(native_job.liveness_failures, [])
        self.assertEqual(python_job.liveness_failures, [])
        self.assertEqual(len(verify.applicable_probes(native_job.rows)), 26)
        self.assertEqual(len(verify.applicable_probes(python_job.rows)), 26)
        self.assertEqual(native_job.rows, python_job.rows)
        self.assertEqual(native_job.stream, python_job.stream)


if __name__ == "__main__":
    unittest.main()
