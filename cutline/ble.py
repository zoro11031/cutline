"""Graphtec cutter GATT transport."""

import asyncio
import concurrent.futures
import threading

from . import debug_log, graphtec
from .bluetooth import Candidate, confirm_firmware, select_candidate
from .transport import MAX_REPLY_BYTES, Transport, TransportError

_log = debug_log.get_logger("ble")

SERVICE = "e2088282-4fde-42f9-bb22-6ec3c7ed8f91"
WRITE = "6d92661d-f429-4d67-929b-28e7a9780912"
READ = "8dcf199a-30e7-4bd4-beb6-beb57dca866c"
CONTROL = "61490654-b5b4-458c-a867-9e15bc1471e0"


def _error_details(exc: BaseException) -> str:
    parts = (
        str(exc),
        getattr(exc, "dbus_error", ""),
        getattr(exc, "dbus_error_details", ""),
    )
    return " ".join(str(part) for part in parts if part).lower()


def _is_not_supported_error(exc: BaseException) -> bool:
    details = _error_details(exc)
    return any(token in details for token in (
        "not supported", "notsupported", "write not permitted",
        "write_not_permitted", "not permitted", "att error: 0x03",
    ))


def _characteristic_properties(client, uuid: str) -> set[str] | None:
    services = getattr(client, "services", None)
    get_service = getattr(services, "get_service", None)
    if get_service is None:
        return None
    service = get_service(SERVICE)
    if service is None:
        return None
    char = service.get_characteristic(uuid)
    props = getattr(char, "properties", None)
    if props is None:
        return None
    if isinstance(props, (set, frozenset, list, tuple)):
        return {str(prop).strip().lower() for prop in props}
    return None


def _bleak():
    try:
        import bleak
    except ImportError as exc:
        raise TransportError("Install Bleak and start the Bluetooth service to use Bluetooth LE.") from exc
    return bleak


async def _scan():
    scanner = _bleak().BleakScanner
    try:
        records = await scanner.discover(timeout=8, return_adv=True)
    except TypeError as exc:
        if "return_adv" not in str(exc):
            raise
        records = await scanner.discover(timeout=8)
    found = {}
    for entry in records.values() if isinstance(records, dict) else records:
        device, adv = entry if isinstance(entry, tuple) else (entry, None)
        name = getattr(adv, "local_name", None) or device.name or ""
        uuids = getattr(adv, "service_uuids", None) or ()
        service = any(uuid.casefold() == SERVICE for uuid in uuids)
        found[device.address.casefold()] = Candidate(device.address, name, service, device)
    return list(found.values())


def discover(include_all=False):
    async def scan():
        return await asyncio.wait_for(_scan(), 19)

    try:
        devices = sorted(asyncio.run(scan()), key=lambda r: (r.name.casefold(), r.identifier))
        return [(r.identifier, r.name) for r in devices if include_all or r.catalog_name or r.service]
    except TransportError:
        raise
    except Exception as exc:
        raise TransportError(f"Bluetooth LE discovery failed. {exc}") from exc


class BleTransport(Transport):
    name = "ble"
    can_read = True

    def __init__(self, identifier=None, device=None, *, name=None, allow_unknown=False):
        self._client = None
        self._buffer = bytearray()
        self._start_worker()
        try:
            selected = self._run(self._connect(identifier, name, device), 30, "connection")
            self.identifier = selected.identifier
            self.device = confirm_firmware(
                self.firmware_version(), device, selected.model, allow_unknown=allow_unknown)
        except BaseException:
            self.close()
            raise

    def _start_worker(self):
        self._runner = asyncio.new_event_loop()
        loop = self._runner

        def run():
            try:
                loop.run_forever()
            finally:
                loop.close()

        self._worker = threading.Thread(target=run, name="silhouette-bluetooth-le", daemon=True)
        self._worker.start()

    def _run(self, operation, seconds, action):
        if self._runner is None:
            operation.close()
            raise TransportError("Bluetooth LE transport is closed.")
        future = asyncio.run_coroutine_threadsafe(operation, self._runner)
        try:
            return future.result(timeout=seconds)
        except TransportError:
            raise
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TransportError(f"Bluetooth {action} timed out.") from exc
        except Exception as exc:
            raise TransportError(f"Bluetooth {action} failed: {exc}") from exc

    async def _connect(self, identifier, name, expected):
        selected = select_candidate(await _scan(), identifier=identifier, name=name, expected=expected)
        _log.info("BLE connecting to %s (%s)", selected.name or "unnamed", selected.identifier)
        self._ready = asyncio.Event()
        self._write_with_response = True
        self._client = _bleak().BleakClient(
            selected.peripheral,
            disconnected_callback=lambda _: self._runner.call_soon_threadsafe(self._ready.set)
            if self._runner is not None and not self._runner.is_closed() else None)
        await self._client.connect()
        service = self._client.services.get_service(SERVICE)
        if service is None or any(service.get_characteristic(uuid) is None
                                  for uuid in (CONTROL, READ, WRITE)):
            raise TransportError("The device lacks the Silhouette Bluetooth GATT service.")
        for label, uuid in (("CONTROL", CONTROL), ("READ", READ), ("WRITE", WRITE)):
            _log.debug("BLE characteristic %s (%s) properties=%s",
                       label, uuid, sorted(_characteristic_properties(self._client, uuid) or ()))
        write_props = _characteristic_properties(self._client, WRITE)
        if write_props is not None and "write" not in write_props and "write-without-response" in write_props:
            self._write_with_response = False
            _log.info("BLE WRITE characteristic only advertises write-without-response; using response=False")
        # Inkscape's GATT transport keeps control notifications out of replies.
        control_props = _characteristic_properties(self._client, CONTROL)
        if control_props is None or bool({"notify", "indicate"} & control_props):
            try:
                await self._client.start_notify(CONTROL, lambda *_: None)
            except Exception as exc:
                if not _is_not_supported_error(exc):
                    raise
                _log.info("BLE start_notify(CONTROL) not supported; continuing without it: %s", exc)
        else:
            _log.debug("BLE CONTROL characteristic is not notifiable; skipping start_notify")
        await self._client.start_notify(READ, self._on_reply)
        return selected

    async def _initialize(self):
        init = graphtec.CMD_ESC + graphtec.ESC_EOT
        for label, uuid in (("CONTROL", CONTROL), ("READ", READ)):
            props = _characteristic_properties(self._client, uuid)
            if props is not None and not ({"write", "write-without-response"} & props):
                _log.debug("BLE skipping init write to non-writable %s characteristic (props=%s)",
                           label, sorted(props))
                continue
            response = props is None or "write" in props
            try:
                _log.debug("BLE init write to %s (response=%s)", label, response)
                await self._client.write_gatt_char(uuid, init, response=response)
            except Exception as exc:
                if not _is_not_supported_error(exc):
                    raise
                _log.info("BLE init write to %s not supported; continuing: %s", label, exc)
        response = getattr(self, "_write_with_response", True)
        try:
            _log.debug("BLE init write to WRITE (response=%s)", response)
            await self._client.write_gatt_char(WRITE, init, response=response)
        except Exception as exc:
            if not (response and _is_not_supported_error(exc)):
                raise
            _log.info("BLE init write to WRITE with response=True not supported; retrying with response=False: %s", exc)
            self._write_with_response = False
            await self._client.write_gatt_char(WRITE, init, response=False)
        await asyncio.sleep(1)
        self._buffer.clear()

    def run(self, steps, *args, **kwargs):
        steps = tuple(steps)
        if steps and steps[0].kind == "write" and self.device is not None and not getattr(self, "_initialized", False):
            self._run(self._initialize(), 10, "initialization")
            self._initialized = True
        return super().run(steps, *args, **kwargs)

    def _on_reply(self, _characteristic, data):
        if len(self._buffer) + len(data) > MAX_REPLY_BYTES:
            self._buffer.clear()
            self._overflowed = True
        else:
            self._buffer.extend(data)
        self._ready.set()

    async def _write(self, data):
        for offset in range(0, len(data), 20):
            chunk = data[offset:offset + 20]
            for attempt in range(4):
                response = getattr(self, "_write_with_response", True)
                try:
                    await self._client.write_gatt_char(WRITE, chunk, response=response)
                    break
                except Exception as exc:
                    if response and _is_not_supported_error(exc):
                        _log.info("BLE write with response=True not supported; switching to response=False: %s", exc)
                        self._write_with_response = False
                        await self._client.write_gatt_char(WRITE, chunk, response=False)
                        break
                    details = _error_details(exc)
                    if attempt == 3 or ("att error: 0x0e" not in details
                                        and "unlikely error" not in details):
                        _log.warning("BLE write failed at offset %d/%d: %s", offset, len(data), exc)
                        raise
                    await asyncio.sleep(0.1 * 2 ** attempt)
        return len(data)

    def write(self, data):
        return self._run(self._write(data), max(60, len(data) // 10), "write")

    async def _read(self):
        self._overflowed = False
        while self._client.is_connected:
            if self._overflowed:
                self._overflowed = False
                raise TransportError("Bluetooth LE cutter sent an oversized reply without ETX.")
            end = self._buffer.find(graphtec.CMD_ETX) + 1
            if end:
                result = bytes(self._buffer[:end])
                del self._buffer[:end]
                return result
            self._ready.clear()
            await self._ready.wait()
        raise TransportError("Bluetooth LE cutter disconnected.")

    def read(self, size=64, timeout_ms=10000):
        try:
            return self._run(self._read(), timeout_ms / 1000, "reply")
        except TransportError:
            # Notifications extend the buffer on the event loop, so clear it there.
            runner = self._runner
            if runner is not None and not runner.is_closed():
                runner.call_soon_threadsafe(self._buffer.clear)
            else:
                self._buffer.clear()
            raise

    async def _shutdown(self):
        try:
            if self._client is not None:
                await self._client.disconnect()
        finally:
            this = asyncio.current_task()
            pending = [task for task in asyncio.all_tasks() if task is not this]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    def close(self):
        if self._runner is None:
            return
        try:
            self._run(self._shutdown(), 5, "disconnect")
        except TransportError:
            pass
        finally:
            self._runner.call_soon_threadsafe(self._runner.stop)
            self._worker.join(timeout=5)
            self._runner = None
