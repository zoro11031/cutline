import concurrent.futures
import os
import threading
import types
import unittest
from unittest import mock

from cutline import calibration, cli, graphtec, job, transport


class TestUsbTransfers(unittest.TestCase):
    class UsbError(OSError):
        pass

    class UsbTimeout(UsbError):
        pass

    def setUp(self):
        self.cutter = transport.PyUsbTransport.__new__(transport.PyUsbTransport)
        self.cutter._usb = types.SimpleNamespace(USBError=self.UsbError,
                                                  USBTimeoutError=self.UsbTimeout)
        self.cutter._in = mock.Mock()
        self.cutter._out = mock.Mock()
        self.cutter._reply_buffer = bytearray()

    def test_short_write_resumes_at_the_confirmed_byte_across_chunks(self):
        payload = bytes(range(256)) * 21
        accepted = bytearray()

        def write(data, timeout):
            n = min(len(data), 1000)
            accepted.extend(data[:n])
            return n

        self.cutter._out.write.side_effect = write
        self.assertEqual(self.cutter.write(payload), len(payload))
        self.assertEqual(accepted, payload)
        self.assertEqual(len(self.cutter._out.write.call_args_list[0].args[0]), 4096)

    def test_failed_transfer_is_reported_without_replaying_it(self):
        for failure in (0, self.UsbTimeout("timeout"), self.UsbError("disconnected")):
            with self.subTest(failure=failure):
                self.cutter._out.write.reset_mock()
                self.cutter._out.write.side_effect = [3, failure]
                with self.assertRaisesRegex(transport.TransportError, "after 3"):
                    self.cutter.write(b"M100,200\x03")
                self.assertEqual(self.cutter._out.write.call_count, 2)
                self.assertEqual(self.cutter._out.write.call_args.args[0], b"0,200\x03")

    def test_read_preserves_partial_and_coalesced_replies(self):
        self.cutter._in.read.side_effect = [self.UsbTimeout(), b"  ", b"  0\x03" + b"0\x03"]
        self.assertEqual(self.cutter.read(), graphtec.RESP_REGMARK_OK)
        self.assertEqual(self.cutter.read(), b"0\x03")
        self.assertEqual(self.cutter._in.read.call_count, 3)

    def test_read_reports_a_disconnected_usb_device_immediately(self):
        self.cutter._in.read.side_effect = self.UsbError("disconnected")
        with self.assertRaisesRegex(transport.TransportError, "USB read failed: disconnected"):
            self.cutter.read()
        self.cutter._in.read.assert_called_once()


    def test_a_closed_link_refuses_instead_of_claiming_the_cutter_again(self):
        out, reader = self.cutter._out, self.cutter._in
        self.cutter._dev, self.cutter._util, self.cutter._detached_driver = mock.Mock(), mock.Mock(), False
        self.cutter.close()
        self.cutter.close()
        with self.assertRaisesRegex(transport.TransportError, "closed"):
            self.cutter.write(b"SO0\x03")
        with self.assertRaisesRegex(transport.TransportError, "closed"):
            self.cutter.read()
        out.write.assert_not_called()
        reader.read.assert_not_called()


class TestPathBatches(unittest.TestCase):
    def setUp(self):
        self.cutter = transport.Transport()
        self.cutter.write = mock.Mock(side_effect=len)
        self.cutter.status = mock.Mock(return_value="ready")
        self.data = graphtec.frame("D123,456") * 250
        self.steps = [graphtec.Step("write", self.data, pace=True),
                      graphtec.Step("write", graphtec.frame("SO0"))]

    def test_splits_only_at_command_ends_and_waits_before_the_next_write(self):
        operations = []
        self.cutter.write.side_effect = lambda data: operations.append(data) or len(data)
        states = iter(("moving", "ready", "ready", "ready"))

        def status():
            state = next(states)
            operations.append(state)
            return state

        self.cutter.status.side_effect = status
        with mock.patch.object(transport.time, "sleep"):
            sent = self.cutter.run(self.steps)
        first, moving, ready, second, ready2, third, ready3, park = operations
        self.assertEqual((moving, ready, ready2, ready3), ("moving", "ready", "ready", "ready"))
        self.assertEqual(first + second + third, self.data)
        self.assertTrue(all(part.endswith(b"\x03") and len(part) <= 1024
                            for part in (first, second, third)))
        self.assertEqual(park, b"SO0\x03")
        self.assertEqual(sent, len(self.data) + len(park))

    def test_wait_done_checks_status_after_the_park_command(self):
        events = []
        self.cutter.can_read = True
        park = graphtec.frame("SO0")
        self.cutter.write.side_effect = lambda data: events.append(data) or len(data)
        self.cutter.status.side_effect = lambda: events.append("status") or "ready"
        self.assertEqual(self.cutter.run([graphtec.Step("write", park)], wait_done=True), len(park))
        self.assertEqual(events, [park, "status"])

    def test_wait_done_waits_after_each_short_path_write_before_the_next(self):
        # A test sheet is a dozen short groups. Waited for only at the end, that one wait had to
        # cover the whole sheet's cutting inside PATH_READY_TIMEOUT.
        events = []
        self.cutter.can_read = True
        setup, park = graphtec.frame("FX10"), graphtec.frame("SO0")
        paths = graphtec.frame("M0,0") + graphtec.frame("D10,10")
        steps = [graphtec.Step("write", setup), graphtec.Step("write", paths, pace=True),
                 graphtec.Step("write", setup), graphtec.Step("write", paths, pace=True),
                 graphtec.Step("write", park)]
        self.cutter.write.side_effect = lambda data: events.append(data) or len(data)
        self.cutter.status.side_effect = lambda: events.append("status") or "ready"
        self.assertEqual(self.cutter.run(steps, wait_done=True), 2 * len(setup + paths) + len(park))
        self.assertEqual(events, [setup, paths, "status", setup, paths, "status", park, "status"])
        events.clear()
        self.cutter.can_read = False
        self.cutter.run(steps)                               # sent without waiting, nothing is read
        self.assertEqual(events, [setup, paths, setup, paths, park])
        self.cutter.can_read = False
        with self.assertRaisesRegex(transport.TransportError, "readable"):
            self.cutter.run([graphtec.Step("write", park)], wait_done=True)
        self.assertEqual(events, [park, "status"])

    def test_wait_done_waits_after_each_short_path_write_before_the_next(self):
        # A test sheet is a dozen short groups. Waited for only at the end, that one wait had to
        # cover the whole sheet's cutting inside PATH_READY_TIMEOUT.
        events = []
        self.cutter.can_read = True
        setup, park = graphtec.frame("FX10"), graphtec.frame("SO0")
        paths = graphtec.frame("M0,0") + graphtec.frame("D10,10")
        steps = [graphtec.Step("write", setup), graphtec.Step("write", paths, pace=True),
                 graphtec.Step("write", setup), graphtec.Step("write", paths, pace=True),
                 graphtec.Step("write", park)]
        self.cutter.write.side_effect = lambda data: events.append(data) or len(data)
        self.cutter.status.side_effect = lambda: events.append("status") or "ready"
        self.assertEqual(self.cutter.run(steps, wait_done=True), 2 * len(setup + paths) + len(park))
        self.assertEqual(events, [setup, paths, "status", setup, paths, "status", park, "status"])
        events.clear()
        self.cutter.can_read = False
        self.cutter.run(steps)                               # sent without waiting, nothing is read
        self.assertEqual(events, [setup, paths, setup, paths, park])

    def test_paused_path_batches_resume_without_replay_or_cancel_without_more_writes(self):
        for resume in (True, False):
            with self.subTest(resume=resume):
                paused = threading.Event()
                control = transport.CutControl(lambda: (
                    paused.set() if control.state == "paused" else None))
                self.cutter.can_read = True
                self.cutter.write.reset_mock()
                self.cutter.status.side_effect = None
                self.cutter.write.side_effect = lambda data: (
                    control.toggle_pause() if self.cutter.write.call_count == 1 else None) or len(data)
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
                    future = worker.submit(self.cutter.run, self.steps, wait_done=True, control=control)
                    try:
                        self.assertTrue(paused.wait(2))
                        self.assertEqual(control.state, "paused")
                        self.cutter.write.assert_called_once()
                        self.cutter.status.assert_called()
                        if resume:
                            control.toggle_pause()
                            self.assertEqual(future.result(timeout=2), len(self.data) + 4)
                            self.assertEqual(b"".join(call.args[0] for call in self.cutter.write.call_args_list),
                                             self.data + graphtec.frame("SO0"))
                        else:
                            control.cancel()
                            with self.assertRaises(transport.CutCanceled):
                                future.result(timeout=2)
                            self.cutter.write.assert_called_once()
                    finally:
                        control.cancel()

    def test_track_enhancing_waits_for_ready_before_sending_a_scan(self):
        roller = graphtec.Step("write", graphtec.frame("FY0"), wait_ready=True)
        scan = graphtec.Step("write", graphtec.frame("TB123,100,100,0,0"))
        self.cutter.status.return_value = "unloaded"
        with self.assertRaisesRegex(transport.TransportError, "unloaded"):
            self.cutter.run([roller, scan])
        self.cutter.write.assert_called_once_with(roller.data)
        self.cutter.write.reset_mock()
        self.cutter.status.return_value = "ready"
        self.assertEqual(self.cutter.run([roller, scan]), len(roller.data) + len(scan.data))
        self.assertEqual(self.cutter.write.call_args_list, [mock.call(roller.data), mock.call(scan.data)])

    def test_letter_track_enhancing_blocks_cut_writes_until_registration_succeeds(self):
        checked = job.build(sheet="Letter", portrait=False, offset_mm=(0, 0),
                            blade_options={"track_enhancing": True})
        self.assertFalse(checked.blocked)
        prefix = checked.registration_steps()
        roller = graphtec.frame("FY0")
        clip = graphtec.frame((r"\0,0", "Z3918,5188"))
        for result in (graphtec.RESP_REGMARK_FAIL, graphtec.RESP_REGMARK_OK):
            with self.subTest(result=result):
                events = []
                states = iter(("moving", "ready"))
                self.cutter.write.side_effect = lambda data: events.append(data) or len(data)

                def status():
                    state = next(states, "ready")
                    events.append(state)
                    return state

                self.cutter.status.side_effect = status
                self.cutter.read = mock.Mock(side_effect=lambda **_: events.append("scan reply") or result)
                with mock.patch.object(transport.time, "sleep"):
                    if result == graphtec.RESP_REGMARK_FAIL:
                        with self.assertRaises(transport.RegistrationFailed):
                            self.cutter.run(checked.steps)
                    else:
                        self.assertEqual(self.cutter.run(checked.steps), len(checked.stream))

                roll_at = events.index(roller)
                self.assertEqual(events[roll_at + 1:roll_at + 3], ["moving", "ready"])
                self.assertEqual([e for e in events[:events.index("scan reply")] if isinstance(e, bytes)],
                                 [step.data for step in prefix if step.kind == "write"])
                if result == graphtec.RESP_REGMARK_FAIL:
                    self.assertEqual(events[-1], "scan reply")
                else:
                    self.assertEqual(events[events.index("scan reply") + 1], clip)

    def test_unloaded_status_stops_the_later_batches_and_park(self):
        self.cutter.status.return_value = "unloaded"
        with self.assertRaisesRegex(transport.TransportError, "unloaded"):
            self.cutter.run(self.steps)
        self.cutter.write.assert_called_once_with(self.data[:1024 - (1024 % 9)])
        self.cutter.status.assert_called_once()

    def test_moving_has_a_bounded_wait(self):
        self.cutter.status.return_value = "moving"
        with mock.patch.object(transport.time, "monotonic", side_effect=(0, 120)):
            with self.assertRaisesRegex(transport.TransportError, "stayed busy"):
                self.cutter.run(self.steps)
        self.cutter.write.assert_called_once()

    def test_malformed_long_block_is_rejected_before_writing_any_batch(self):
        with self.assertRaisesRegex(transport.TransportError, "incomplete"):
            self.cutter.run([graphtec.Step("write", self.data[:-1], pace=True)])
        self.cutter.write.assert_not_called()


class TestUsbLpReplies(unittest.TestCase):
    def test_closing_twice_leaves_a_reused_file_number_open(self):
        cutter = transport.UsbLpTransport.__new__(transport.UsbLpTransport)
        cutter.path, cutter._reply_buffer = "/dev/usb/lp0", bytearray()
        reader, cutter._fd = os.pipe()
        self.addCleanup(os.close, reader)
        cutter.close()
        reused = os.open(os.devnull, os.O_RDONLY)
        cutter.close()
        os.fstat(reused)
        os.close(reused)
        with self.assertRaises(transport.TransportError):
            cutter.write(b"SO0\x03")

    def test_lp_preserves_frames_across_fragmented_and_coalesced_reads(self):
        cutter = transport.UsbLpTransport.__new__(transport.UsbLpTransport)
        cutter._fd = 5
        cutter.path = "/dev/usb/lp0"
        cutter._reply_buffer = bytearray()
        with mock.patch.object(transport.os, "read", side_effect=[b"  ", b"  0\x03" + b"0\x03"]) as read:
            self.assertEqual(cutter.read(), graphtec.RESP_REGMARK_OK)
            self.assertEqual(cutter.read(), b"0\x03")
        self.assertEqual(read.call_count, 2)


class TestPyUsbInitAndCameo3(unittest.TestCase):
    class UsbError(OSError):
        pass

    class UsbTimeout(UsbError):
        pass

    class NoBackendError(ValueError):
        pass

    def _fake_usb_modules(self, device_obj, *, claim_side_effect=None):
        fake_core = types.SimpleNamespace(
            USBError=self.UsbError,
            USBTimeoutError=self.UsbTimeout,
            NoBackendError=self.NoBackendError,
            find=mock.Mock(return_value=[device_obj]),
        )
        fake_util = types.SimpleNamespace(
            ENDPOINT_TYPE_BULK=2,
            ENDPOINT_OUT=0x00,
            ENDPOINT_IN=0x80,
            endpoint_direction=lambda addr: addr & 0x80,
            endpoint_type=lambda attr: attr & 0x03,
            claim_interface=mock.Mock(side_effect=claim_side_effect),
            dispose_resources=mock.Mock(),
        )
        fake_usb = types.SimpleNamespace(core=fake_core, util=fake_util)
        return fake_usb, fake_core, fake_util

    def _fake_cameo3_device(self, *, active_cfg_side_effect=None, set_cfg_side_effect=None):
        out_ep = mock.Mock(bEndpointAddress=0x01, bmAttributes=0x02)
        in_ep = mock.Mock(bEndpointAddress=0x82, bmAttributes=0x02)

        class FakeIntf(list):
            bInterfaceNumber = 0
            bAlternateSetting = 0
            bInterfaceClass = 7

        intf = FakeIntf([out_ep, in_ep])

        class FakeCfg(list):
            bConfigurationValue = 1

            def __getitem__(self, key):
                if key == (0, 0):
                    return intf
                return super().__getitem__(key)

        cfg = FakeCfg([intf])
        dev = mock.Mock(idVendor=0x0B4D, idProduct=0x112F, bus=1, address=7)
        dev.is_kernel_driver_active.return_value = False
        if active_cfg_side_effect is not None:
            dev.get_active_configuration.side_effect = active_cfg_side_effect
        else:
            dev.get_active_configuration.return_value = cfg
        if set_cfg_side_effect is not None:
            dev.set_configuration.side_effect = set_cfg_side_effect
        return dev, cfg, out_ep, in_ep

    def test_close_reattaches_the_printer_driver_after_a_failed_release(self):
        dev, _cfg, _out, _in = self._fake_cameo3_device()
        fake_usb, fake_core, fake_util = self._fake_usb_modules(dev)
        fake_util.dispose_resources.side_effect = self.UsbError("busy")
        cutter = transport.PyUsbTransport.__new__(transport.PyUsbTransport)
        cutter._usb, cutter._util, cutter._dev = fake_core, fake_util, dev
        cutter._detached_driver, cutter._interface_number = True, 0
        with self.assertLogs("cutline.transport", "WARNING"):
            cutter.close()
        dev.attach_kernel_driver.assert_called_once_with(0)
        self.assertIsNone(cutter._dev)

    def test_cameo3_reuses_active_configuration_without_redundant_set_configuration(self):
        dev, _cfg, _out, _in = self._fake_cameo3_device()
        fake_usb, fake_core, fake_util = self._fake_usb_modules(dev)
        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            cutter = transport.PyUsbTransport(graphtec.device_by_name("Silhouette Cameo 3"))
        self.assertEqual(cutter.device.product_id, 0x112F)
        dev.set_configuration.assert_not_called()
        fake_util.claim_interface.assert_called_once_with(dev, 0)

    def test_not_implemented_error_from_libusb_becomes_transport_error_and_disposes(self):
        dev, _cfg, _out, _in = self._fake_cameo3_device(
            active_cfg_side_effect=NotImplementedError("Operation not supported or unimplemented on this platform"),
            set_cfg_side_effect=NotImplementedError("Operation not supported or unimplemented on this platform"),
        )
        fake_usb, fake_core, fake_util = self._fake_usb_modules(dev)
        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            with self.assertRaisesRegex(transport.TransportError, "Operation not supported"):
                transport.PyUsbTransport(graphtec.device_by_name("Silhouette Cameo 3"))
        fake_util.dispose_resources.assert_called_once_with(dev)

    def test_not_implemented_on_claim_write_and_read_becomes_transport_error(self):
        dev, _cfg, out_ep, in_ep = self._fake_cameo3_device()
        fake_usb, fake_core, fake_util = self._fake_usb_modules(
            dev, claim_side_effect=NotImplementedError("Operation not supported or unimplemented on this platform"),
        )
        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            with self.assertRaisesRegex(transport.TransportError, "Operation not supported"):
                transport.PyUsbTransport(graphtec.device_by_name("Silhouette Cameo 3"))
        fake_util.dispose_resources.assert_called_once_with(dev)

        cutter = transport.PyUsbTransport.__new__(transport.PyUsbTransport)
        cutter._usb = fake_core
        cutter._out = out_ep
        cutter._in = in_ep
        cutter._reply_buffer = bytearray()
        out_ep.write.side_effect = NotImplementedError("Operation not supported or unimplemented on this platform")
        with self.assertRaisesRegex(transport.TransportError, "USB write failed"):
            cutter.write(b"FG\x03")
        in_ep.read.side_effect = NotImplementedError("Operation not supported or unimplemented on this platform")
        with self.assertRaisesRegex(transport.TransportError, "USB read failed"):
            cutter.read()

    def test_claim_usberror_retries_after_set_configuration(self):
        dev, _cfg, _out, _in = self._fake_cameo3_device()
        fake_usb, fake_core, fake_util = self._fake_usb_modules(
            dev, claim_side_effect=[self.UsbError("not configured"), None],
        )
        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            cutter = transport.PyUsbTransport(graphtec.device_by_name("Silhouette Cameo 3"))
        self.assertEqual(cutter.device.product_id, 0x112F)
        dev.set_configuration.assert_called_once()
        self.assertEqual(fake_util.claim_interface.call_count, 2)

    def test_falls_back_to_first_configuration_when_get_active_is_not_implemented(self):
        dev, cfg, _out, _in = self._fake_cameo3_device(
            active_cfg_side_effect=NotImplementedError("GET_CONFIGURATION unsupported"),
        )
        dev.__getitem__ = mock.Mock(return_value=cfg)
        fake_usb, fake_core, fake_util = self._fake_usb_modules(dev)
        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            cutter = transport.PyUsbTransport(graphtec.device_by_name("Silhouette Cameo 3"))
        self.assertEqual(cutter.device.product_id, 0x112F)
        dev.set_configuration.assert_called_once()
        fake_util.claim_interface.assert_called_once_with(dev, 0)

    def test_auto_falls_back_to_usblp_when_pyusb_reports_not_supported(self):
        dev, _cfg, _out, _in = self._fake_cameo3_device(
            active_cfg_side_effect=NotImplementedError("Operation not supported"),
            set_cfg_side_effect=NotImplementedError("Operation not supported"),
        )
        fake_usb, fake_core, fake_util = self._fake_usb_modules(dev)
        fake_lp = mock.Mock(name="usblp_link")
        with mock.patch.object(transport.sys, "platform", "linux"), \
             mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None), \
             mock.patch.object(transport, "UsbLpTransport", return_value=fake_lp) as lp_cls:
            opened = transport.open_transport("auto", device=graphtec.device_by_name("Silhouette Cameo 3"))
        self.assertIs(opened, fake_lp)
        lp_cls.assert_called_once()


class TestWinUsbPrintTransport(unittest.TestCase):
    def test_a_write_after_close_is_a_transport_error(self):
        cutter = transport.WinUsbPrintTransport.__new__(transport.WinUsbPrintTransport)
        cutter._io = None
        with self.assertRaisesRegex(transport.TransportError, "closed"):
            cutter.write(b"SO0\x03")

    def test_parse_usbprint_vid_pid_matches_cameo3(self):
        path = r"\\?\usb#vid_0b4d&pid_112f#12345678#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        self.assertEqual(transport._parse_usbprint_vid_pid(path), (0x0B4D, 0x112F))
        self.assertIsNone(transport._parse_usbprint_vid_pid(r"\\?\usb#other_device"))

    def test_usbprint_handles_cameo3_registration_and_cut_stream(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        path = r"\\?\usb#vid_0b4d&pid_112f#serial#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        written = bytearray()

        fake_io = mock.Mock()
        fake_io.write.side_effect = lambda chunk, timeout_ms=30000: written.extend(chunk) or len(chunk)
        fake_io.read.side_effect = [TimeoutError(), b"  ", b"  0\x03", b"0\x03"]

        plan = job.build(cutter="Silhouette Cameo 3", preset_name="Plain paper test")
        self.assertFalse(plan.blocked)
        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[(cameo3, path)]):
            with transport.WinUsbPrintTransport(device=cameo3, _open_handle=lambda _p: fake_io) as cutter:
                sent = cutter.run(plan.registration_steps())
                self.assertEqual(cutter.status(), "ready")
        self.assertEqual(sent, sum(len(s.data) for s in plan.registration_steps() if s.kind == "write"))
        self.assertIn(b"TB123,", bytes(written))
        fake_io.close.assert_called_once()

    def test_windows_auto_falls_back_from_pyusb_to_usbprint(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        fake_win = mock.Mock(name="win_usbprint")
        with mock.patch.object(transport.sys, "platform", "win32"), \
             mock.patch.object(transport, "PyUsbTransport",
                               side_effect=transport.TransportError("Operation not supported")), \
             mock.patch.object(transport, "WinUsbPrintTransport", return_value=fake_win) as win_cls:
            opened = transport.open_transport("auto", device=cameo3, usb_endpoint=(1, 7))
        self.assertIs(opened, fake_win)
        win_cls.assert_called_once_with(device=cameo3, usb_endpoint=(1, 7))

    def test_usbprint_refuses_ambiguous_duplicate_models_without_explicit_path(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        p1 = r"\\?\usb#vid_0b4d&pid_112f#one#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        p2 = r"\\?\usb#vid_0b4d&pid_112f#two#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[(cameo3, p1), (cameo3, p2)]):
            with self.assertRaisesRegex(transport.TransportError, "More than one matching cutter"):
                transport.WinUsbPrintTransport(device=cameo3)

    def test_windows_usb_endpoints_falls_back_to_usbprint_when_pyusb_finds_nothing(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        p1 = r"\\?\usb#vid_0b4d&pid_112f#one#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        fake_core = types.SimpleNamespace(
            NoBackendError=RuntimeError, USBError=OSError,
            find=mock.Mock(return_value=[]),
        )
        fake_usb = types.SimpleNamespace(core=fake_core)
        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[(cameo3, p1)]), \
             mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core}), \
             mock.patch.object(transport, "_bundled_usb_backend", return_value=None):
            found = transport._windows_usb_endpoints(include_unknown=False)
        self.assertEqual(found, [(cameo3, "USB Printing Support", p1)])

    def test_windows_pyusb_falls_back_from_libusb1_to_libusb0(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        b1 = object()
        b0 = object()

        out_ep = mock.Mock(bEndpointAddress=0x01, bmAttributes=0x02)
        in_ep = mock.Mock(bEndpointAddress=0x82, bmAttributes=0x02)

        class FakeIntf(list):
            bInterfaceNumber = 0
            bAlternateSetting = 0
            bInterfaceClass = 7

        intf = FakeIntf([out_ep, in_ep])

        class FakeCfg(list):
            bConfigurationValue = 1

            def __getitem__(self, key):
                return intf if key == (0, 0) else super().__getitem__(key)

        cfg = FakeCfg([intf])

        dev_b1 = mock.Mock(idVendor=0x0B4D, idProduct=0x112F, bus=1, address=4)
        dev_b1.is_kernel_driver_active.return_value = False
        dev_b1.get_active_configuration.side_effect = NotImplementedError("Operation not supported")
        dev_b1.set_configuration.side_effect = NotImplementedError("Operation not supported")

        dev_b0 = mock.Mock(idVendor=0x0B4D, idProduct=0x112F, bus=1, address=4)
        dev_b0.is_kernel_driver_active.return_value = False
        dev_b0.get_active_configuration.return_value = cfg

        fake_core = types.SimpleNamespace(
            USBError=OSError,
            USBTimeoutError=TimeoutError,
            NoBackendError=RuntimeError,
            find=mock.Mock(side_effect=lambda find_all=True, backend=None: [dev_b1] if backend is b1 else [dev_b0]),
        )
        fake_util = types.SimpleNamespace(
            ENDPOINT_TYPE_BULK=2,
            ENDPOINT_OUT=0x00,
            ENDPOINT_IN=0x80,
            endpoint_direction=lambda addr: addr & 0x80,
            endpoint_type=lambda attr: attr & 0x03,
            claim_interface=mock.Mock(),
            dispose_resources=mock.Mock(),
        )
        fake_usb = types.SimpleNamespace(core=fake_core, util=fake_util)

        with mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core, "usb.util": fake_util}), \
             mock.patch.object(transport, "_usb_backends", return_value=[("bundled-libusb1", b1), ("libusb0", b0)]):
            cutter = transport.PyUsbTransport(cameo3)

        self.assertEqual(cutter.device, cameo3)
        self.assertEqual(cutter._backend_name, "libusb0")
        fake_util.dispose_resources.assert_called_once_with(dev_b1)
        fake_util.claim_interface.assert_called_once_with(dev_b0, 0)

    def test_windows_usb_endpoints_discovers_libusb0_and_deduplicates(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        b1 = object()
        b0 = object()
        dev_b0 = mock.Mock(idVendor=0x0B4D, idProduct=0x112F, bus=2, address=5)
        fake_core = types.SimpleNamespace(
            NoBackendError=RuntimeError, USBError=OSError,
            find=mock.Mock(side_effect=lambda find_all=True, backend=None: [] if backend is b1 else [dev_b0, dev_b0]),
        )
        fake_usb = types.SimpleNamespace(core=fake_core)
        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[]), \
             mock.patch.dict("sys.modules", {"usb": fake_usb, "usb.core": fake_core}), \
             mock.patch.object(transport, "_usb_backends", return_value=[("bundled-libusb1", b1), ("libusb0", b0)]):
            found = transport._windows_usb_endpoints(include_unknown=False)
        self.assertEqual(found, [(cameo3, "bulk endpoints only", (2, 5))])

    def test_usbprint_persistent_reader_does_not_cancel_on_short_timeout(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        path = r"\\?\usb#vid_0b4d&pid_112f#serial#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"

        class BlockingHandle:
            def __init__(self):
                self._cond = threading.Condition()
                self._chunks: list[bytes] = []
                self._canceled = False
                self.read_calls = 0
                self.cancel_calls = 0
                self.closed = False

            def push(self, chunk: bytes):
                with self._cond:
                    self._chunks.append(chunk)
                    self._cond.notify_all()

            def read_blocking(self, size: int = 64) -> bytes:
                with self._cond:
                    self.read_calls += 1
                    while not self._chunks and not self._canceled:
                        self._cond.wait(timeout=1.0)
                    if self._canceled:
                        return b""
                    return self._chunks.pop(0)

            def write(self, data: bytes, timeout_ms: int = 30000) -> int:
                return len(data)

            def cancel_io(self):
                with self._cond:
                    self.cancel_calls += 1
                    self._canceled = True
                    self._cond.notify_all()

            def close(self):
                self.closed = True

        handle = BlockingHandle()
        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[(cameo3, path)]):
            with transport.WinUsbPrintTransport(device=cameo3, _open_handle=lambda _p: handle) as cutter:
                # Short timeout must NOT cancel the pending ReadFile.
                with self.assertRaisesRegex(transport.TransportError, "did not answer"):
                    cutter.read(timeout_ms=30)
                self.assertEqual(handle.cancel_calls, 0)
                self.assertEqual(handle.read_calls, 1)

                # Early fragmented + coalesced replies arriving before read() are preserved.
                handle.push(b"  ")
                handle.push(b"  0\x030\x03")
                self.assertEqual(cutter.read(timeout_ms=1000), graphtec.RESP_REGMARK_OK)
                self.assertEqual(cutter.read(timeout_ms=1000), b"0\x03")

        self.assertEqual(handle.cancel_calls, 1)
        self.assertTrue(handle.closed)

    def test_usbprint_propagates_background_reader_oserror(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        path = r"\\?\usb#vid_0b4d&pid_112f#serial#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"

        class FailingHandle:
            def read_blocking(self, size: int = 64) -> bytes:
                raise OSError("device disconnected")

            def write(self, data: bytes, timeout_ms: int = 30000) -> int:
                return len(data)

            def cancel_io(self):
                pass

            def close(self):
                pass

        with mock.patch.object(transport, "_windows_usbprint_devices", return_value=[(cameo3, path)]):
            with transport.WinUsbPrintTransport(device=cameo3, _open_handle=lambda _p: FailingHandle()) as cutter:
                with self.assertRaisesRegex(transport.TransportError, "Windows USB read failed: device disconnected"):
                    cutter.read(timeout_ms=1000)

    def test_pause_and_cancel_status_codes_are_preserved_and_stop_motion(self):
        for raw, expected in ((b"3\x03", "unknown: b'3'"), (b"4\x03", "unknown: b'4'")):
            with self.subTest(raw=raw):
                cutter = transport.Transport()
                cutter.can_read = True
                cutter.write = mock.Mock(side_effect=len)
                cutter.read = mock.Mock(return_value=raw)
                self.assertEqual(cutter.status(), expected)
                with self.assertRaisesRegex(transport.TransportError, "unknown:"):
                    cutter._wait_until_ready()


class TestCutControlButtons(unittest.TestCase):
    def test_labels_and_enabled_states_follow_the_cut(self):
        control = transport.CutControl(lambda: None)
        expected = {
            "running": ("Pause Cut", True, "Cancel Cut", True),
            "pausing": ("Pausing…", True, "Cancel Cut", True),
            "paused": ("Resume Cut", True, "Cancel Cut", True),
            "canceling": ("Pause Cut", False, "Stopping…", False),
            "finishing": ("Pause Cut", False, "Cancel Cut", False),
        }
        for state, buttons in expected.items():
            with self.subTest(state=state):
                control._state = state
                self.assertEqual(control.buttons, buttons)


class TestCliWaitDone(unittest.TestCase):
    def test_cut_and_testcut_wait_on_a_readable_link(self):
        model = graphtec.device_by_name("Silhouette Cameo 4 Plus")
        for command in (["cut"], ["testcut", "--cutter", model.name]):
            for can_read in (True, False):
                with self.subTest(command=command[0], can_read=can_read):
                    cutter = mock.MagicMock(device=model, identifier="local-id", can_read=can_read)
                    cutter.__enter__.return_value = cutter
                    cutter.status.return_value = "ready"
                    cutter.run.return_value = 99
                    with mock.patch.object(transport, "open_transport", return_value=cutter), \
                         mock.patch.object(cli, "say"):
                        self.assertEqual(
                            cli.main([*command, "--transport", "ble", "--bluetooth-id", "local-id", "-y"]), 0)
                    self.assertEqual(cutter.run.call_count, 1)
                    self.assertIs(cutter.run.call_args.kwargs.get("wait_done"), can_read)

    def test_calibrate_distance_cut_waits_for_completion(self):
        model = graphtec.device_by_name("Silhouette Cameo 4")
        cutter = mock.MagicMock(device=model, can_read=True)
        cutter.__enter__.return_value = cutter
        cutter.status.return_value = "ready"
        cutter.run.return_value = 99
        with mock.patch.object(transport, "open_transport", return_value=cutter), \
             mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["calibrate", "distance-cut", "--sheet", "A4", "-y"]), 0)
        self.assertEqual(cutter.run.call_count, 1)
        self.assertIs(cutter.run.call_args.kwargs.get("wait_done"), True)

    def test_calibrate_noop_relative_values_hint_to_add_absolute(self):
        model = graphtec.device_by_name("Silhouette Cameo 4")
        cutter = mock.MagicMock(device=model, can_read=True)
        cutter.__enter__.return_value = cutter
        cases = (
            (calibration.MachineCalibration(10, 0, -50, 0), ["calibrate", "offset", "--x", "0", "--y", "0", "-y"], True),
            (calibration.MachineCalibration(10, 0, -50, 0), ["calibrate", "distance", "--across", "200", "--along", "200", "-y"], True),
            (calibration.MachineCalibration(0, 0, -50, 0), ["calibrate", "offset", "--x", "0", "-y"], False),
            (calibration.MachineCalibration(0, 0, -50, 0), ["calibrate", "distance", "--across", "201", "--absolute", "-y"], False),
        )
        for stored, args, expect_hint in cases:
            with self.subTest(args=args):
                messages = []
                with mock.patch.object(transport, "open_transport", return_value=cutter), \
                     mock.patch.object(calibration, "read", return_value=stored), \
                     mock.patch.object(cli, "say", side_effect=lambda msg="", **_: messages.append(msg)):
                    self.assertEqual(cli.main(args), 0)
                output = "\n".join(messages)
                self.assertIn("Nothing to change.", output)
                if expect_hint:
                    self.assertIn("add --absolute", output)
                else:
                    self.assertNotIn("--absolute", output)
