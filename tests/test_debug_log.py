"""Verify debug logging, troubleshooting reports, CLI flags, and debug build packaging."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import cli, config, debug_log

ROOT = Path(__file__).resolve().parent.parent


class TestDebugLog(unittest.TestCase):
    def setUp(self):
        debug_log.close_handlers()
        debug_log.clear_buffer()

    def tearDown(self):
        debug_log.close_handlers()
        debug_log.clear_buffer()

    def test_ring_buffer_captures_events_without_touching_disk(self):
        log = debug_log.get_logger("transport")
        log.info("cameo 3 probe message")
        lines = debug_log.recent_lines()
        self.assertTrue(any("cameo 3 probe message" in line for line in lines))
        self.assertFalse(debug_log.enabled())
        self.assertIsNone(debug_log.log_path())

    def test_configure_writes_live_log_file_when_debug_is_enabled(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "logs" / "session.log"
            path = debug_log.configure(debug=True, log_file=target, to_stderr=False)
            self.assertEqual(path, target)
            self.assertTrue(debug_log.enabled())
            debug_log.get_logger("transport").debug("tx %s", debug_log.preview_bytes(b"FG\x03"))
            debug_log.close_handlers()
            text = target.read_text(encoding="utf-8")
        self.assertIn("Cutline", text)
        self.assertIn("tx 3B b'FG\\x03'", text)

    def test_is_debug_build_detects_env_and_marker_file(self):
        with mock.patch.dict(os.environ, {"CUTLINE_DEBUG_BUILD": ""}, clear=False), \
             mock.patch.object(debug_log, "_marker_candidates", return_value=()):
            self.assertFalse(debug_log.is_debug_build())

        with mock.patch.dict(os.environ, {"CUTLINE_DEBUG_BUILD": "1"}, clear=False):
            self.assertTrue(debug_log.is_debug_build())

        with TemporaryDirectory() as tmp:
            marker = Path(tmp) / "debug-build.json"
            marker.write_text(json.dumps({"debug": True, "version": "0.4.1"}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"CUTLINE_DEBUG_BUILD": ""}, clear=False), \
                 mock.patch.object(debug_log, "_marker_candidates", return_value=(marker,)):
                self.assertTrue(debug_log.is_debug_build())

    def test_save_report_writes_snapshot_and_redacts_usbprint_serial(self):
        raw = r"\\?\usb#vid_0b4d&pid_112f#SECRET123456#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        sanitized = debug_log._sanitize_usbprint_path(raw)
        self.assertIn("vid_0b4d&pid_112f", sanitized)
        self.assertNotIn("SECRET123456", sanitized)

        debug_log.get_logger("transport").warning("simulated usb error")
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.txt"
            saved = debug_log.save_report(out, extra={"Frontend": "cli", "Selected model": "Silhouette Cameo 3"})
            self.assertEqual(saved, out)
            report = out.read_text(encoding="utf-8")
        self.assertIn("Cutline Debug Report", report)
        self.assertIn("Selected model: Silhouette Cameo 3", report)
        self.assertIn("simulated usb error", report)
        self.assertIn("USB", report)
        self.assertIn("Bluetooth", report)

    def test_preview_bytes_truncates_long_streams(self):
        short = debug_log.preview_bytes(b"FG\x03")
        self.assertEqual(short, "3B b'FG\\x03'")
        long_preview = debug_log.preview_bytes(b"D" * 500, limit=20)
        self.assertIn("500B", long_preview)
        self.assertIn("+480 bytes", long_preview)

    def test_cli_debug_flags_and_debug_log_subcommand_work_offline(self):
        with TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "cli-debug.log"
            report_file = Path(tmp) / "cli-report.txt"
            with mock.patch.object(config, "CONFIG_DIR", Path(tmp)), \
                 mock.patch.object(cli.transport, "find_devices", return_value=[]):
                rc = cli.main(["--debug", "--log-file", str(log_file), "status"])
                self.assertEqual(rc, 0)
                self.assertTrue(log_file.is_file())
                rc2 = cli.main(["debug-log", "--out", str(report_file)])
                self.assertEqual(rc2, 0)
                self.assertTrue(report_file.is_file())
                self.assertIn("Cutline Debug Report", report_file.read_text(encoding="utf-8"))

            stdout = io.StringIO()
            with mock.patch("sys.stdout", stdout):
                rc3 = cli.main(["debug-log", "--stdout"])
            self.assertEqual(rc3, 0)
            self.assertIn("Cutline Debug Report", stdout.getvalue())

    def test_debug_build_packaging_and_workflow_are_wired(self):
        win_builder = (ROOT / "packaging/build-windows.py").read_text(encoding="utf-8")
        app_builder = (ROOT / "packaging/build-appimage.py").read_text(encoding="utf-8")
        win_launcher = (ROOT / "packaging/windows-launcher.py").read_text(encoding="utf-8")
        apprun = (ROOT / "packaging/AppRun").read_text(encoding="utf-8")
        nsi = (ROOT / "packaging/windows-installer.nsi").read_text(encoding="utf-8")
        workflow = (ROOT / ".github/workflows/debug-build.yml").read_text(encoding="utf-8")

        self.assertIn('"--debug"', win_builder)
        self.assertIn("debug-build.json", win_builder)
        self.assertIn("Cutline-Debug.bat", win_builder)
        self.assertIn("-DDEBUG_BUILD=1", win_builder)

        self.assertIn("'--debug'", app_builder)
        self.assertIn("debug-build.json", app_builder)

        self.assertIn("debug-build.json", win_launcher)
        self.assertIn("CUTLINE_DEBUG", win_launcher)
        self.assertIn("debug-build.json", apprun)
        self.assertIn("CUTLINE_DEBUG", apprun)

        self.assertIn("!ifdef DEBUG_BUILD", nsi)
        self.assertIn("Debug Console", nsi)

        self.assertIn("--debug", workflow)
        self.assertIn("cutline-debug-linux", workflow)
        self.assertIn("cutline-debug-windows", workflow)
