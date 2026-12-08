"""Offline tests for Linux USB permission (udev) rules, detection, and setup."""

import errno
import importlib.util
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import cli, cutters, graphtec, linux_usb, transport

ROOT = Path(__file__).resolve().parent.parent


class TestLinuxUsbRules(unittest.TestCase):
    def test_udev_rules_cover_all_devices_and_legacy_ids(self):
        rules = linux_usb.udev_rules_text()
        lines = [line for line in rules.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn('SUBSYSTEM=="usb"', line)
            self.assertIn('ENV{DEVTYPE}=="usb_device"', line)
            self.assertIn('TAG+="uaccess"', line)
        for device in graphtec.DEVICES:
            self.assertIn(f'ATTR{{idVendor}}=="{device.vendor_id:04x}"', rules)
            self.assertIn(f"{device.product_id:04x}", rules)
        for _, ids in cutters.LEGACY.values():
            for vendor_id, product_id in ids:
                self.assertIn(f'ATTR{{idVendor}}=="{vendor_id:04x}"', rules)
                self.assertIn(f"{product_id:04x}", rules)

    def test_manual_setup_command_is_self_contained(self):
        cmd = linux_usb.manual_setup_command()
        self.assertIn(f"sudo tee {linux_usb.SYSTEM_RULES_PATH}", cmd)
        self.assertIn("udevadm control --reload-rules", cmd)
        self.assertIn("idVendor=0b4d", cmd)
        self.assertIn("idVendor=3844", cmd)
        self.assertIn(linux_usb.udev_rules_text().strip(), cmd)

    def test_capability_and_action_label_reflect_flatpak_and_pkexec(self):
        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "in_flatpak", return_value=False), \
                mock.patch.object(linux_usb.shutil, "which", return_value="/usr/bin/pkexec"):
            self.assertTrue(linux_usb.can_install_via_pkexec())
            self.assertEqual(linux_usb.action_label(), "Grant USB Access…")

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "in_flatpak", return_value=True), \
                mock.patch.object(linux_usb.shutil, "which", return_value="/usr/bin/pkexec"):
            self.assertFalse(linux_usb.can_install_via_pkexec())
            self.assertEqual(linux_usb.action_label(), "Set Up USB Access…")

        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "in_flatpak", return_value=False), \
                mock.patch.object(linux_usb.shutil, "which", return_value=None):
            self.assertFalse(linux_usb.can_install_via_pkexec())
            self.assertEqual(linux_usb.action_label(), "Set Up USB Access…")

    def test_install_udev_rules_handles_pkexec_success_cancel_and_error(self):
        expected_bytes = linux_usb.udev_rules_text().encode("utf-8")
        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "in_flatpak", return_value=False), \
                mock.patch.object(linux_usb.os, "geteuid", return_value=1000), \
                mock.patch.object(linux_usb.shutil, "which", return_value="/usr/bin/pkexec"):
            completed = mock.Mock(returncode=0, stderr=b"")
            with mock.patch.object(linux_usb.subprocess, "run", return_value=completed) as run:
                res = linux_usb.install_udev_rules(method="pkexec")
            self.assertEqual(res.status, "installed")
            self.assertEqual(run.call_args.args[0][0], "pkexec")
            self.assertEqual(run.call_args.kwargs["input"], expected_bytes)

            cancelled = mock.Mock(returncode=126, stderr=b"Error executing command")
            with mock.patch.object(linux_usb.subprocess, "run", return_value=cancelled):
                res = linux_usb.install_udev_rules(method="pkexec")
            self.assertEqual(res.status, "cancelled")

            failed = mock.Mock(returncode=1, stderr=b"permission denied")
            with mock.patch.object(linux_usb.subprocess, "run", return_value=failed):
                res = linux_usb.install_udev_rules(method="pkexec")
            self.assertEqual(res.status, "error")
            self.assertIn("permission denied", res.message)

    def test_install_udev_rules_refuses_inside_flatpak(self):
        with mock.patch.object(linux_usb, "is_linux", return_value=True), \
                mock.patch.object(linux_usb, "in_flatpak", return_value=True):
            res = linux_usb.install_udev_rules(method="pkexec")
        self.assertEqual(res.status, "error")
        self.assertIn("Flatpak", res.message)

    def test_transport_raises_usb_permission_error_on_linux_eacces(self):
        class FakeUSBError(Exception):
            def __init__(self, msg, *, err=None, backend_code=None):
                super().__init__(msg)
                self.errno = err
                self.backend_error_code = backend_code

        device = graphtec.device_by_name("Silhouette Cameo 4")
        with mock.patch.object(transport.sys, "platform", "linux"):
            err = transport._claim_error(device, FakeUSBError("Access denied", err=errno.EACCES))
            self.assertIsInstance(err, transport.UsbPermissionError)
            self.assertIn("cutline setup-usb", str(err))

            err_code = transport._claim_error(device, FakeUSBError("failed", backend_code=-3))
            self.assertIsInstance(err_code, transport.UsbPermissionError)

            other = transport._claim_error(device, FakeUSBError("Resource busy", err=errno.EBUSY))
            self.assertNotIsInstance(other, transport.UsbPermissionError)
            self.assertIsInstance(other, transport.TransportError)

        with mock.patch.object(transport.sys, "platform", "win32"):
            win_err = transport._claim_error(device, FakeUSBError("Access denied", err=errno.EACCES))
            self.assertNotIsInstance(win_err, transport.UsbPermissionError)

    def test_open_transport_auto_preserves_usb_permission_error(self):
        with mock.patch.object(transport.sys, "platform", "linux"), \
                mock.patch.object(transport, "PyUsbTransport",
                                  side_effect=transport.UsbPermissionError("denied")), \
                mock.patch.object(transport, "UsbLpTransport",
                                  side_effect=transport.NotFound("no lp")):
            with self.assertRaises(transport.UsbPermissionError):
                transport.open_transport("auto")

    def test_cli_setup_usb_print_modes(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            rc = cli.main(["setup-usb", "--print-rules"])
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue(), linux_usb.udev_rules_text())

        out_cmd = io.StringIO()
        with mock.patch("sys.stdout", out_cmd):
            rc_cmd = cli.main(["setup-usb", "--print-command"])
        self.assertEqual(rc_cmd, 0)
        self.assertIn("sudo tee /etc/udev/rules.d/70-cutline.rules", out_cmd.getvalue())

    def test_packaging_install_stages_udev_rules(self):
        spec = importlib.util.spec_from_file_location("cutline_pkg_install", ROOT / "packaging/install.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with TemporaryDirectory() as tmp:
            module.install(tmp)
            staged = Path(tmp) / "usr/lib/udev/rules.d/70-cutline.rules"
            self.assertTrue(staged.is_file())
            self.assertEqual(staged.read_text(encoding="utf-8"), linux_usb.udev_rules_text())
