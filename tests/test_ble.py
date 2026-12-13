import asyncio
import threading
import unittest
from unittest import mock

from cutline import ble, bluetooth, graphtec, transport


class TestBle(unittest.TestCase):
    def setUp(self):
        self.cutter = ble.BleTransport.__new__(ble.BleTransport)
        self.cutter._start_worker()
        self.cutter._ready = asyncio.Event()
        self.cutter._buffer = bytearray()
        self.cutter._client = mock.Mock(is_connected=True)
        self.cutter._client.disconnect = mock.AsyncMock()
        self.cutter._client.write_gatt_char = mock.AsyncMock()
        self.addCleanup(self.cutter.close)

    def notify(self, data):
        self.cutter._runner.call_soon_threadsafe(self.cutter._on_reply, None, data)

    def test_processes_idle_notifications_before_a_read(self):
        delivered = threading.Event()
        self.notify(b"0\x03")
        self.cutter._runner.call_soon_threadsafe(delivered.set)
        self.assertTrue(delivered.wait(1))
        self.assertEqual(self.cutter.read(), b"0\x03")

    def test_fragmented_and_coalesced_replies(self):
        self.notify(b"    ")
        self.notify(b"0\x030\x03")
        self.assertEqual(self.cutter.read(), graphtec.RESP_REGMARK_OK)
        self.assertEqual(self.cutter.read(), b"0\x03")

    def test_missing_reply_times_out(self):
        with self.assertRaisesRegex(transport.TransportError, "timed out"):
            self.cutter.read(timeout_ms=10)

    def test_a_timed_out_read_clears_the_buffer_on_the_event_loop(self):
        cleared_on = []

        class Recording(bytearray):
            def clear(buffer):
                cleared_on.append(threading.current_thread())
                super().clear()

        self.cutter._buffer = Recording(b"partial")
        with self.assertRaises(transport.TransportError):
            self.cutter.read(timeout_ms=10)
        flushed = threading.Event()
        self.cutter._runner.call_soon_threadsafe(flushed.set)
        self.assertTrue(flushed.wait(1))
        self.assertEqual(len(cleared_on), 1)
        self.assertIsNot(cleared_on[0], threading.current_thread())
        self.assertEqual(bytes(self.cutter._buffer), b"")

    def test_disconnected_reply_fails(self):
        self.cutter._client.is_connected = False
        with self.assertRaisesRegex(transport.TransportError, "disconnected"):
            self.cutter.read()

    def test_scan_failure_prevents_path_writes(self):
        self.notify(b"1\x03")
        steps = [graphtec.Step("expect", expect=graphtec.RESP_REGMARK_OK),
                 graphtec.Step("write", b"paths")]
        with self.assertRaises(transport.TransportError):
            self.cutter.run(steps)
        self.assertEqual(self.cutter._client.write_gatt_char.await_count, 0)

    def test_interrupted_write_is_not_replayed(self):
        client = self.cutter._client
        client.write_gatt_char.side_effect = [None, OSError("disconnected")]
        with self.assertRaises(transport.TransportError):
            self.cutter.write(b"x" * 60)
        self.assertEqual(client.write_gatt_char.await_count, 2)

    def test_detects_reference_models_without_confusing_close_names(self):
        for name, pid in (("CAMEO4-ABCD", 0x1137), ("Cameo 4 Plus", 0x1138),
                          ("CAMEO 5 ALPHA-9876", 0x0001), ("Cameo 5 Alpha Plus", 0x0002),
                          ("Portrait4-C250", 0x113F), ("Portrait 2", 0x1132),
                          ("Cameo Pro Mark2", 0x1146), ("Cameo Pro MK-II-AF00", 0x1146)):
            with self.subTest(name=name):
                self.assertEqual(bluetooth.advertised_model(name).product_id, pid)
        self.assertIsNone(bluetooth.advertised_model("CAMEO 40"))

    def test_scan_accepts_advertised_name_or_device_name_and_preserves_address(self):
        matched = mock.Mock(address="ab:cd:ef")
        matched.name = "Cameo 5"
        other = mock.Mock(address="xx:yy:zz")
        other.name = "Speaker"
        bleak = mock.Mock()
        bleak.BleakScanner.discover = mock.AsyncMock(return_value={
            matched.address: (matched, mock.Mock(local_name=None, service_uuids=[])),
            other.address: (other, mock.Mock(local_name="Speaker", service_uuids=[])),
        })
        with mock.patch.object(ble, "_bleak", return_value=bleak):
            self.assertEqual(ble.discover(), [("ab:cd:ef", "Cameo 5")])
            self.assertEqual(ble.discover(include_all=True), [("ab:cd:ef", "Cameo 5"),
                                                            ("xx:yy:zz", "Speaker")])

    def test_retries_only_the_transient_att_error_on_the_same_chunk(self):
        write = self.cutter._client.write_gatt_char
        write.side_effect = [OSError("ATT error: 0x0e"), None, None]
        self.assertEqual(self.cutter.write(bytes(range(32))), 32)
        self.assertEqual([call.args[1] for call in write.await_args_list],
                         [bytes(range(20)), bytes(range(20)), bytes(range(20, 32))])

    def test_model_mismatch_fails_before_connecting(self):
        address = "00:00:00:00:00:00"
        model = graphtec.device_by_name("Silhouette Cameo 4 Plus")
        expected = graphtec.device_by_name("Silhouette Cameo 4")
        with mock.patch.object(ble, "_scan", new_callable=mock.AsyncMock,
                               return_value=[bluetooth.Candidate(address, model.name)]), \
             mock.patch.object(ble, "_bleak") as bleak:
            with self.assertRaisesRegex(transport.TransportError, "advertises.*Cameo 4 Plus"):
                ble.BleTransport(address, expected)
        bleak.assert_not_called()

    def test_firmware_is_checked_against_advertised_model(self):
        model = graphtec.device_by_name("Silhouette Cameo 5 Alpha")
        address = "00:00:00:00:00:00"
        with mock.patch.object(ble.BleTransport, "_connect", new_callable=mock.AsyncMock,
                               return_value=bluetooth.Candidate("local-id", model.name)), \
             mock.patch.object(ble.BleTransport, "write") as write, \
             mock.patch.object(ble.BleTransport, "read", return_value=b"CAMEO 5 ALPHA V1.02\x03"):
            with ble.BleTransport(address) as link:
                self.assertEqual(link.device, model)
                self.assertTrue(link.device.quad_regmarks)
            write.assert_called_once_with(b"FG\x03")

    def test_status_preflight_never_initializes_the_transport(self):
        model = graphtec.device_by_name("Silhouette Cameo 4")
        record = bluetooth.Candidate("local-id", model.name)
        with mock.patch.object(ble.BleTransport, "_connect", new_callable=mock.AsyncMock, return_value=record), \
             mock.patch.object(ble.BleTransport, "_initialize", new_callable=mock.AsyncMock) as initialize, \
             mock.patch.object(ble.BleTransport, "write") as write, \
             mock.patch.object(ble.BleTransport, "read", side_effect=[b"CAMEO 4 V1.20\x03", b"2\x03"]):
            with ble.BleTransport("local-id", model) as link:
                self.assertEqual(link.status(), "unloaded")
            self.assertEqual(write.call_args_list, [mock.call(b"FG\x03"), mock.call(b"\x1b\x05")])
            initialize.assert_not_awaited()

    def test_wrong_firmware_closes_connection(self):
        model = graphtec.device_by_name("Silhouette Cameo 4")
        with mock.patch.object(ble.BleTransport, "_connect", new_callable=mock.AsyncMock,
                               return_value=bluetooth.Candidate("local-id", model.name)), \
             mock.patch.object(ble.BleTransport, "write"), \
             mock.patch.object(ble.BleTransport, "read", return_value=b"CAMEO 4 PLUS V1.05\x03"), \
             mock.patch.object(ble.BleTransport, "close", autospec=True,
                               side_effect=ble.BleTransport.close) as close:
            with self.assertRaisesRegex(transport.TransportError, "Expected Silhouette Cameo 4"):
                ble.BleTransport("00:00:00:00:00:00")
            self.assertEqual(close.call_count, 1)

    def _mock_gatt_service(self, props_by_uuid):
        chars = {uuid: mock.Mock(properties=list(props)) for uuid, props in props_by_uuid.items()}
        service = mock.Mock()
        service.get_characteristic.side_effect = lambda u: chars.get(u)
        services = mock.Mock()
        services.get_service.side_effect = lambda u: service if u == ble.SERVICE else None
        self.cutter._client.services = services

    def test_initialize_skips_non_writable_control_and_read_characteristics(self):
        self._mock_gatt_service({
            ble.CONTROL: ("notify",),
            ble.READ: ("notify",),
            ble.WRITE: ("write",),
        })
        self.cutter._write_with_response = True
        with mock.patch.object(ble.asyncio, "sleep", new_callable=mock.AsyncMock):
            self.cutter._run(self.cutter._initialize(), 5, "initialization")
        self.assertEqual(
            self.cutter._client.write_gatt_char.await_args_list,
            [mock.call(ble.WRITE, graphtec.CMD_ESC + graphtec.ESC_EOT, response=True)],
        )

    def test_initialize_tolerates_not_supported_and_falls_back_to_write_without_response(self):
        self._mock_gatt_service({
            ble.CONTROL: ("write", "notify"),
            ble.READ: ("write", "notify"),
            ble.WRITE: ("write", "write-without-response"),
        })
        self.cutter._write_with_response = True
        write = self.cutter._client.write_gatt_char
        write.side_effect = [
            OSError("org.bluez.Error.NotSupported: Operation is not supported"),
            OSError("org.bluez.Error.NotSupported: Operation is not supported"),
            OSError("org.bluez.Error.NotSupported: Operation is not supported"),
            None,
        ]
        with mock.patch.object(ble.asyncio, "sleep", new_callable=mock.AsyncMock):
            self.cutter._run(self.cutter._initialize(), 5, "initialization")
        self.assertFalse(self.cutter._write_with_response)
        self.assertEqual(write.await_args_list[-1],
                         mock.call(ble.WRITE, graphtec.CMD_ESC + graphtec.ESC_EOT, response=False))

    def test_write_falls_back_to_without_response_on_not_supported(self):
        self.cutter._write_with_response = True
        write = self.cutter._client.write_gatt_char
        write.side_effect = [
            OSError("Operation not supported"),
            None,
            None,
        ]
        self.assertEqual(self.cutter.write(b"a" * 25), 25)
        self.assertFalse(self.cutter._write_with_response)
        self.assertEqual(
            write.await_args_list,
            [
                mock.call(ble.WRITE, b"a" * 20, response=True),
                mock.call(ble.WRITE, b"a" * 20, response=False),
                mock.call(ble.WRITE, b"a" * 5, response=False),
            ],
        )

    def test_connect_continues_when_control_notify_is_not_supported(self):
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        record = bluetooth.Candidate("11:22:33:44:55:66", "CAMEO 3", True, object())
        fake_client = mock.Mock()
        fake_client.connect = mock.AsyncMock()
        fake_client.start_notify = mock.AsyncMock(
            side_effect=[OSError("org.bluez.Error.NotSupported"), None]
        )
        chars = {
            ble.CONTROL: mock.Mock(properties=["notify"]),
            ble.READ: mock.Mock(properties=["notify"]),
            ble.WRITE: mock.Mock(properties=["write-without-response"]),
        }
        service = mock.Mock()
        service.get_characteristic.side_effect = lambda u: chars.get(u)
        fake_client.services = mock.Mock()
        fake_client.services.get_service.return_value = service
        fake_bleak = mock.Mock(BleakClient=mock.Mock(return_value=fake_client))

        with mock.patch.object(ble, "_scan", new_callable=mock.AsyncMock, return_value=[record]), \
             mock.patch.object(ble, "_bleak", return_value=fake_bleak):
            selected = self.cutter._run(self.cutter._connect(record.identifier, None, cameo3), 5, "connect")
        self.assertEqual(selected, record)
        self.assertFalse(self.cutter._write_with_response)
        self.assertEqual(fake_client.start_notify.await_count, 2)
