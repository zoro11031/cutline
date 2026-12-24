"""Getting bytes to the cutter, and reading its answers back.

Three transports, in the order they are tried:

`PyUsbTransport`
    Bulk endpoints over `pyusb`. This is the preferred USB connection for
    reading registration replies. It needs either a udev rule
    or root, and it needs the kernel's `usblp` driver *not* to be holding the
    interface.

`UsbLpTransport`
    `/dev/usb/lp0`.  Writes fine and will read on a device that answers, but
    the kernel driver claims the interface, so a scan that needs a reply may
    time out depending on how `usblp` buffers.  Kept because it needs no
    extra application dependency. Both registration modes need a reply.

`FileTransport`
    Writes the stream to a file and never pretends to read.  This is what
    `--dry-run` uses, and what makes the whole pipeline testable with no
    hardware attached at all.

USB status and firmware queries have been exercised on a Cameo 4.
"""

from __future__ import annotations

import ctypes
import errno
import os
import re
import struct
import sys
import threading
import time

from . import debug_log, graphtec

_log = debug_log.get_logger("transport")

# inkscape-silhouette Graphtec.py safe_write(): keep long path batches
# command-aligned and wait for the cutter before sending more motion.
PATH_BATCH_BYTES = 1024
PATH_READY_TIMEOUT = 120
MAX_REPLY_BYTES = 65536


def take_reply(buffer: bytearray) -> bytes:
    """Remove and return the first ETX-terminated reply in *buffer*, or b""."""
    end = buffer.find(graphtec.CMD_ETX) + 1
    if not end:
        return b""
    reply = bytes(buffer[:end])
    del buffer[:end]
    return reply


class TransportError(RuntimeError):
    pass


def not_ready_reason(state: str) -> str | None:
    """What to tell the user when the cutter's status is not "ready"."""
    if state == "ready":
        return None
    if state == "unloaded":
        return "The cutter says no media is loaded. Load the mat and the sheet first."
    if state == "moving":
        return "The cutter is busy."
    return f"The cutter is not ready ({state})."


def run_when_ready(link, steps, *, control=None, wait_done: bool = False) -> int:
    """Run *steps* after a link that reports status says it is ready.

    A write-only link is not checked and does not wait. With *control*, the
    run waits so it can pause and cancel."""
    if link.can_read:
        reason = not_ready_reason(link.status())
        if reason:
            raise TransportError(reason)
    if control is not None:
        return link.run(steps, wait_done=True, control=control)
    if wait_done and link.can_read:
        return link.run(steps, wait_done=True)
    return link.run(steps)


class RegistrationFailed(TransportError):
    """The cutter rejected the whole scan without a per-mark result."""

    def __init__(self):
        super().__init__("Registration scan failed. The cutter did not report which "
                         "mark it missed. No cut paths were sent.")


class NotFound(TransportError):
    pass


class UsbPermissionError(TransportError):
    """Linux denied access to a detected USB cutter (missing udev rule)."""


class CutCanceled(TransportError):
    pass


class CutControl:
    """Cooperate with the sender at boundaries between command writes."""

    def __init__(self, on_change):
        self._condition = threading.Condition()
        self._state = "running"
        self._on_change = on_change
        self._reason = ""   # why a planned pause stopped the job, shown while paused

    @property
    def state(self):
        with self._condition:
            return self._state

    def pause_here(self, reason):
        """Stop at a planned pause: the job waits in checkpoint() until resumed."""
        with self._condition:
            if self._state in ("running", "pausing"):
                self._reason = reason
                self._set_state("paused")

    def toggle_pause(self):
        with self._condition:
            if self._state == "running":
                self._set_state("pausing")
            elif self._state in ("pausing", "paused"):
                self._reason = ""
                self._set_state("running")

    def cancel(self):
        with self._condition:
            if self._state != "finishing":
                self._set_state("canceling")

    def finishing(self):
        with self._condition:
            self._set_state("finishing")

    @property
    def status_text(self):
        return {"running": "Sending to the cutter…",
                "pausing": "Pausing after the current cutter operation…",
                "paused": f"{self._reason or 'Cut paused.'} Leave the mat loaded to resume.",
                "canceling": "Stopping after the current cutter operation…",
                "finishing": "Waiting for the cutter to finish…"}[self.state]

    @property
    def buttons(self):
        """(pause label, pause enabled, cancel label, cancel enabled) for the
        Pause Cut and Cancel Cut buttons."""
        state = self.state
        pause = {"pausing": "Pausing…", "paused": "Resume Cut"}.get(state, "Pause Cut")
        cancel = "Stopping…" if state == "canceling" else "Cancel Cut"
        return (pause, state in ("running", "pausing", "paused"),
                cancel, state in ("running", "pausing", "paused"))

    def _set_state(self, state):
        self._state = state
        self._condition.notify_all()
        self._on_change()

    def checkpoint(self):
        with self._condition:
            paused = self._state in ("pausing", "paused")
            if self._state == "pausing":
                self._set_state("paused")
            self._condition.wait_for(lambda: self._state != "paused")
            if self._state == "canceling":
                raise CutCanceled("Cut canceled. No more commands were sent.")
            return paused


def pause_refusal(steps, control) -> str:
    """Why a job with a planned pause cannot run here, or "". Only a sender with Pause and Resume can wait at
    a pause; any other would cut straight through it."""
    if control is None and any(step.kind == "pause" for step in steps):
        return ("This job pauses after a layer and can't be sent this way. "
                "Turn off Pause after cutting for that layer.")
    return ""


def check_autoblade(codes):
    if not codes or codes[0] != 2:
        detected = graphtec.tool_name(codes[0]) if codes else "Unavailable"
        raise TransportError(f"Holder 1 reports {detected}. Automatic depth requires an "
                             "AutoBlade. For a manual blade, set its physical depth "
                             "and choose depth -1, then review the job again.")


class Transport:
    """What every transport has to provide."""

    name = "none"
    can_read = False
    device: graphtec.Device | None = None

    def write(self, data: bytes) -> int:
        raise NotImplementedError

    def read(self, size: int = 64, timeout_ms: int = 10000) -> bytes:
        raise TransportError(f"{self.name} cannot read from the cutter")

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- the shared run loop ----------------------------------------
    def run(self, steps, log=lambda m: None, *, wait_done: bool = False,
            control: CutControl | None = None) -> int:
        """Execute a checked plan, optionally waiting after its final command."""
        if (wait_done or control is not None) and not self.can_read:
            raise TransportError("Waiting for completion requires a readable cutter connection.")
        steps = tuple(steps)
        if refusal := pause_refusal(steps, control):
            raise TransportError(refusal)
        _log.info(
            "Starting job on %s via %s (%d step(s), wait_done=%s, controllable=%s)",
            self.device.name if self.device else "unknown cutter",
            self.name, len(steps), wait_done, control is not None,
        )
        # Query before motion, once for the whole job (including test matrices).
        # A depth command is always a complete ETX-delimited TF command.
        if self.device and self.device.detects_tools and any(
                cmd.startswith(b"TF") for step in steps if step.kind == "write"
                for cmd in step.data.split(graphtec.CMD_ETX)):
            check_autoblade(self.tool_codes())
        sent = 0
        for index, step in enumerate(steps, 1):
            if control is not None and step.kind == "write":
                self._cut_checkpoint(control)
            if step.kind == "write":
                if step.note:
                    log(step.note)
                _log.debug(
                    "Step %d/%d write (%s): %s",
                    index, len(steps), step.note or "unnamed",
                    debug_log.preview_bytes(step.data),
                )
                sent += self._write_paths(step.data, control) if step.pace else self.write(step.data)
                paced_wait = step.pace and (control is not None or len(step.data) > PATH_BATCH_BYTES)
                # A caller that waits for the end waits after each short path write too, as the
                # long ones already do. The last wait is then one write's movement, not the whole
                # job's against PATH_READY_TIMEOUT: a test sheet is a dozen groups, none of them paced.
                if (step.wait_ready or (wait_done and step.pace)) and not paced_wait:
                    self._wait_until_ready()
            elif step.kind == "pause":
                # Let the cutter finish the group, then stop until Resume. checkpoint() before the next write
                # waits, and confirms the cutter is still ready.
                self._wait_until_ready()
                log(step.note)
                control.pause_here(step.note)
            elif step.kind == "expect":
                _log.debug(
                    "Step %d/%d expect (%s, timeout=%dms): want %r",
                    index, len(steps), step.note or "reply", step.timeout_ms, step.expect,
                )
                got = self.read(timeout_ms=step.timeout_ms)
                _log.debug("Step %d/%d received: %r", index, len(steps), got)
                if got != step.expect:
                    if step.expect == graphtec.RESP_REGMARK_OK and got == graphtec.RESP_REGMARK_FAIL:
                        _log.warning("Registration scan failed with reply %r", got)
                        raise RegistrationFailed()
                    raise TransportError(
                        f"{step.note or 'expected reply'}: wanted "
                        f"{step.expect!r}, got {got!r}")
                if step.note:
                    log(f"{step.note}: ok")
        if wait_done:
            if control is not None:
                control.finishing()
            log("Waiting for the cutter to finish")
            try:
                self._wait_until_ready()
            except TransportError as exc:
                raise TransportError("The commands were sent, but cutter completion could not "
                                     f"be confirmed. {exc}") from exc
        _log.info("Job completed on %s via %s (%d bytes sent)",
                  self.device.name if self.device else "unknown cutter", self.name, sent)
        return sent

    def _cut_checkpoint(self, control):
        if control.checkpoint():
            state = self.status()
            if state != "ready":
                raise TransportError(f"The cutter is {state}. The paused cut could not resume.")

    def _write_paths(self, data: bytes, control=None) -> int:
        if len(data) <= PATH_BATCH_BYTES and control is None:
            return self.write(data)
        # Validate framing before the first batch, including truncated input.
        commands = data.split(graphtec.CMD_ETX)
        if commands[-1] or any(len(cmd) >= PATH_BATCH_BYTES for cmd in commands[:-1]):
            raise TransportError("Cannot batch an incomplete or oversized cut command.")

        sent = 0
        etx_m = graphtec.CMD_ETX + b"M"
        while sent < len(data):
            if control is not None:
                self._cut_checkpoint(control)
            limit = min(len(data), sent + PATH_BATCH_BYTES)
            if limit == len(data):
                end = limit
            else:
                # Prefer splitting at a pen-up move boundary so pauses and batches stay between contours.
                move_break = data.rfind(etx_m, sent, limit)
                if move_break != -1:
                    end = move_break + 1
                else:
                    end = data.rfind(graphtec.CMD_ETX, sent, limit) + 1
            written = self.write(data[sent:end])
            if written != end - sent:
                raise TransportError("Incomplete path write. The rest of the job was stopped.")
            sent = end
            self._wait_until_ready()
        return sent

    def _wait_until_ready(self) -> None:
        deadline = time.monotonic() + PATH_READY_TIMEOUT
        while True:
            state = self.status()
            if state == "ready":
                return
            if state != "moving":
                raise TransportError(f"The cutter reported {state} during movement. "
                                     "The rest of the job was stopped.")
            if time.monotonic() >= deadline:
                raise TransportError("The cutter stayed busy after a movement command. "
                                     "The rest of the job was stopped.")
            time.sleep(0.25)

    def query_text(self, command, timeout_ms=5000):
        """Read one ETX-framed reply to a known Graphtec query."""
        _log.debug("%s query %r (timeout=%dms)", self.name, command, timeout_ms)
        self.write(graphtec.frame(command))
        reply = self.read(timeout_ms=timeout_ms)
        _log.debug("%s query %r reply: %r", self.name, command, reply)
        if not reply.endswith(graphtec.CMD_ETX):
            raise TransportError(f"Unexpected reply to {command!r}. {reply!r}")
        return reply[:-1].decode("ascii", errors="replace").strip()

    def firmware_version(self):
        if not getattr(self, "_firmware", None):
            self._firmware = self.query_text(graphtec.QUERY_FIRMWARE_VERSION)
        return self._firmware

    def diagnostics(self):
        """Read the same firmware and raw calibration queries as Graphtec.py."""
        result = [("Firmware", self.firmware_version())]
        if self.device and self.device.cameo3_on:
            for query in ("TB71", "FA"):
                try:
                    value = self.query_text(query, timeout_ms=1000)
                except TransportError as exc:
                    _log.info("%s optional diagnostic %s unavailable: %s", self.name, query, exc)
                    value = "unavailable"
                result.append((query, value))
        if self.device and self.device.product_id == 0x112F:
            try:
                value = self.query_text("TC", timeout_ms=1000)
            except TransportError as exc:
                _log.info("%s optional diagnostic TC unavailable: %s", self.name, exc)
                value = "unavailable"
            result.append(("TC", value))
        return result

    def tool_codes(self) -> tuple[int, ...]:
        """Query the installed holders (inkscape-silhouette Graphtec.py 927–941)."""
        if self.device is None or not self.device.detects_tools:
            return ()
        _log.debug("%s querying tool codes (ESC NAK)", self.name)
        self.write(graphtec.CMD_ESC + graphtec.ESC_NAK)
        reply = self.read(timeout_ms=1000)
        _log.debug("%s tool code reply: %r", self.name, reply)
        fields = [part.strip() for part in reply[:-1].split(b",")]
        if (not reply.endswith(graphtec.CMD_ETX) or len(fields) > 2
                or (self.device.two_tools and len(fields) != 2)
                or not all(f.isdigit() and int(f) <= 255 for f in fields)):
            raise TransportError(f"Unexpected tool detection reply {reply!r}")
        return tuple(int(f) for f in fields)

    def status_with_tools(self) -> str:
        return self.status_and_tools()[0]

    def status_and_tools(self) -> tuple[str, tuple[int, ...] | None]:
        state = self.status()
        if state not in ("ready", "unloaded"):
            return state, None
        try:
            codes = self.tool_codes()
        except TransportError as exc:
            _log.warning("%s tool detection query failed on %s: %s",
                         self.name, self.device.name if self.device else "unknown cutter", exc)
            return f"{state} · tool detection unavailable", None
        if not codes:
            return f"{state} · tool detection unavailable on this model", codes
        holders = [f"Holder {i}: {graphtec.tool_name(code)}"
                   for i, code in enumerate(codes, 1)]
        return " · ".join([state, *holders]), codes

    def status(self) -> str:
        """'ready', 'moving', 'unloaded', or whatever came back."""
        if not self.can_read:
            return "unknown"
        _log.debug("%s status query (ESC ENQ)", self.name)
        self.write(graphtec.CMD_ESC + graphtec.ESC_ENQ)
        resp = self.read(timeout_ms=5000)
        if not resp.endswith(graphtec.CMD_ETX):
            _log.debug("%s status unparsed reply: %r", self.name, resp)
            return f"unparsed: {resp!r}"
        decoded = graphtec.RESP_DECODING.get(resp[:-1], f"unknown: {resp[:-1]!r}")
        _log.debug("%s status reply: %r -> %s", self.name, resp, decoded)
        return decoded


# --------------------------------------------------------------------------
# pyusb
# --------------------------------------------------------------------------

def _bundled_usb_backend():
    library = os.environ.get("CUTLINE_LIBUSB")
    if not library:
        return None
    from usb.backend.libusb1 import get_backend
    return get_backend(find_library=lambda _name: library)


def _usb_backends() -> list[tuple[str, object | None]]:
    """Return PyUSB backends to try in priority order.

    On Windows, inkscape-silhouette users commonly install libusb-win32
    (libusb0.sys) via Zadig rather than WinUSB (libusb1). Trying libusb0 after
    libusb1 lets Cutline reuse that driver automatically before falling back
    to Windows USB Printing Support (usbprint.sys).
    """
    backends: list[tuple[str, object | None]] = []
    bundled = _bundled_usb_backend()
    if bundled is not None:
        backends.append(("bundled-libusb1", bundled))
    else:
        backends.append(("default", None))
    if sys.platform == "win32":
        try:
            from usb.backend import libusb0
            b0 = libusb0.get_backend()
            if b0 is not None:
                backends.append(("libusb0", b0))
        except Exception as exc:  # noqa: BLE001
            _log.debug("pyusb libusb0 backend unavailable: %s", exc)
    return backends


def _is_usb_permission_error(exc: BaseException) -> bool:
    """Return True when a USB error on Linux indicates missing device permissions."""
    if not sys.platform.startswith("linux"):
        return False
    if isinstance(exc, PermissionError):
        return True
    if getattr(exc, "errno", None) == errno.EACCES:
        return True
    # libusb LIBUSB_ERROR_ACCESS == -3
    if getattr(exc, "backend_error_code", None) == -3:
        return True
    return "access denied" in str(exc).lower()


def _claim_error_message(device: graphtec.Device, exc: BaseException) -> str:
    if _is_usb_permission_error(exc):
        return (
            f"Linux denied USB access to the {device.name}. "
            "Use Help → USB Access… or run 'cutline setup-usb'."
        )
    detail = (
        "Windows USB requires either USB Printing Support or a libusb-compatible driver for the cutter."
        if sys.platform == "win32" else
        "Check USB access (Help → USB Access… or 'cutline setup-usb') or whether usblp owns the interface."
    )
    return f"Could not claim the {device.name}: {exc}. {detail}"


def _claim_error(device: graphtec.Device, exc: BaseException) -> TransportError:
    message = _claim_error_message(device, exc)
    if _is_usb_permission_error(exc):
        return UsbPermissionError(message)
    return TransportError(message)


def _extract_bulk_endpoints(intf, util):
    endpoints = {
        util.endpoint_direction(ep.bEndpointAddress): ep
        for ep in intf
        if util.endpoint_type(ep.bmAttributes) == util.ENDPOINT_TYPE_BULK
    }
    return endpoints.get(util.ENDPOINT_OUT), endpoints.get(util.ENDPOINT_IN)


def _find_bulk_interface(cfg, util):
    try:
        intf = cfg[(0, 0)]
    except (KeyError, IndexError):
        intf = None
    if intf is not None:
        out_ep, in_ep = _extract_bulk_endpoints(intf, util)
        if out_ep is not None and in_ep is not None:
            return intf, out_ep, in_ep
    for cand in cfg:
        out_ep, in_ep = _extract_bulk_endpoints(cand, util)
        if out_ep is not None and in_ep is not None:
            return cand, out_ep, in_ep
    raise TransportError("The cutter needs both USB bulk endpoints.")


def _active_or_first_configuration(dev, usb_core):
    try:
        return dev.get_active_configuration()
    except NotImplementedError:
        # Some backends (e.g. libusb0 on Windows) do not support the
        # GET_CONFIGURATION control transfer even after set_configuration()
        # succeeds; fall back to the first cached configuration descriptor.
        try:
            return dev[0]
        except (TypeError, KeyError, IndexError, usb_core.USBError, NotImplementedError):
            raise


class PyUsbTransport(Transport):
    name = "pyusb"
    can_read = True

    def __init__(self, device: graphtec.Device | None = None, *, usb_endpoint=None):
        try:
            import usb.core
            import usb.util
        except ImportError as exc:       # pragma: no cover - env dependent
            raise TransportError(
                "pyusb is not installed, so the cutter cannot be driven "
                "directly over USB. Install PyUSB, use --dry-run, or select Bluetooth.") from exc
        self._usb = usb.core
        self._util = usb.util
        self._dev = None
        self._reply_buffer = bytearray()
        self._detached_driver = False
        self._interface_number = 0
        self._backend_name = ""

        failures: list[TransportError] = []
        for backend_name, backend in _usb_backends():
            try:
                self._open_on_backend(backend_name, backend, device, usb_endpoint)
                return
            except NotFound:
                continue
            except TransportError as exc:
                _log.info("pyusb backend %s failed: %s", backend_name, exc)
                failures.append(exc)

        if len(failures) == 1:
            raise failures[0]
        if failures:
            perm = next((exc for exc in failures if isinstance(exc, UsbPermissionError)), None)
            if perm is not None:
                raise perm
            raise TransportError("; ".join(str(exc) for exc in failures)) from failures[-1]
        raise NotFound(
            "No Silhouette cutter found on USB. Known ids: "
            + ", ".join(sorted({d.usb_id for d in graphtec.DEVICES})))

    def _open_on_backend(self, backend_name: str, backend, device: graphtec.Device | None,
                         usb_endpoint) -> None:
        usb_core = self._usb
        found = None
        try:
            devices = list(usb_core.find(find_all=True, backend=backend))
        except (usb_core.NoBackendError, usb_core.USBError, NotImplementedError, OSError) as exc:
            _log.warning("pyusb[%s] enumeration failed (%s): %s", backend_name, type(exc).__name__, exc)
            raise TransportError(f"Could not enumerate USB devices: {exc}") from exc
        for dev in devices:
            known = graphtec.device_for(dev.idVendor, dev.idProduct)
            if usb_endpoint is not None and (dev.bus, dev.address) != usb_endpoint:
                continue
            if known and (device is None or known == device):
                found = (dev, known)
                break
        if found is None:
            raise NotFound("No Silhouette cutter found on this USB backend.")
        self._dev, self.device = found
        self._reply_buffer = bytearray()
        self._detached_driver = False
        self._interface_number = 0
        self._backend_name = backend_name
        _log.info(
            "pyusb[%s] matched %s (%s) at bus=%s addr=%s",
            backend_name, self.device.name, self.device.usb_id,
            getattr(self._dev, "bus", "?"), getattr(self._dev, "address", "?"),
        )

        self._detach_kernel_driver(0)

        cfg = None
        try:
            cfg = self._dev.get_active_configuration()
            _log.debug("pyusb[%s] active configuration: %s",
                       backend_name, getattr(cfg, "bConfigurationValue", cfg))
        except (usb_core.USBError, NotImplementedError) as exc:
            _log.debug("pyusb[%s] get_active_configuration before set_configuration failed (%s): %s",
                       backend_name, type(exc).__name__, exc)
        cfg_was_active = cfg is not None
        if cfg is None:
            try:
                self._dev.set_configuration()
                cfg = _active_or_first_configuration(self._dev, usb_core)
                _log.debug("pyusb[%s] set_configuration succeeded; active=%s",
                           backend_name, getattr(cfg, "bConfigurationValue", cfg))
            except (usb_core.USBError, NotImplementedError) as exc:
                _log.warning("pyusb[%s] set_configuration failed (%s): %s",
                             backend_name, type(exc).__name__, exc)
                self.close()
                raise _claim_error(self.device, exc) from exc

        try:
            intf, self._out, self._in = _find_bulk_interface(cfg, self._util)
            self._interface_number = getattr(intf, "bInterfaceNumber", 0)
            _log.debug(
                "pyusb[%s] selected interface=%s alt=%s class=%s out=0x%02x in=0x%02x",
                backend_name,
                self._interface_number,
                getattr(intf, "bAlternateSetting", 0),
                getattr(intf, "bInterfaceClass", "?"),
                getattr(self._out, "bEndpointAddress", 0),
                getattr(self._in, "bEndpointAddress", 0),
            )
        except (usb_core.USBError, NotImplementedError, KeyError, IndexError) as exc:
            _log.warning("pyusb[%s] interface lookup failed (%s): %s",
                         backend_name, type(exc).__name__, exc)
            self.close()
            if _is_usb_permission_error(exc):
                raise _claim_error(self.device, exc) from exc
            raise TransportError(f"Could not open the cutter's USB interface: {exc}") from exc
        except TransportError:
            self.close()
            raise

        if self._interface_number != 0:
            self._detach_kernel_driver(self._interface_number)

        try:
            self._util.claim_interface(self._dev, self._interface_number)
        except (usb_core.USBError, NotImplementedError) as exc:
            _log.debug(
                "pyusb[%s] claim_interface(%d) failed (%s): %s",
                backend_name, self._interface_number, type(exc).__name__, exc,
            )
            if cfg_was_active and not isinstance(exc, NotImplementedError) and not _is_usb_permission_error(exc):
                try:
                    self._dev.set_configuration()
                    cfg = _active_or_first_configuration(self._dev, usb_core)
                    intf, self._out, self._in = _find_bulk_interface(cfg, self._util)
                    self._interface_number = getattr(intf, "bInterfaceNumber", 0)
                    self._util.claim_interface(self._dev, self._interface_number)
                except (usb_core.USBError, NotImplementedError, KeyError, IndexError, TransportError) as retry_exc:
                    _log.warning(
                        "pyusb[%s] claim after set_configuration failed (%s): %s",
                        backend_name, type(retry_exc).__name__, retry_exc,
                    )
                    self.close()
                    raise _claim_error(self.device, retry_exc) from retry_exc
            else:
                _log.warning("pyusb[%s] claim_interface failed (%s): %s",
                             backend_name, type(exc).__name__, exc)
                self.close()
                raise _claim_error(self.device, exc) from exc

        _log.info("pyusb[%s] opened %s on interface %d",
                  backend_name, self.device.name, self._interface_number)

    def _detach_kernel_driver(self, interface_number: int) -> None:
        try:
            if self._dev.is_kernel_driver_active(interface_number):
                self._dev.detach_kernel_driver(interface_number)
                self._detached_driver = True
                _log.debug("pyusb detached kernel driver from interface %d", interface_number)
        except (NotImplementedError, self._usb.USBError) as exc:
            # usblp may not be loaded, or we may not be allowed to detach; the
            # claim below will fail with a clearer message either way.
            _log.debug("pyusb detach_kernel_driver(%d) skipped (%s): %s",
                       interface_number, type(exc).__name__, exc)

    def write(self, data: bytes) -> int:
        total = 0
        while total < len(data):
            endpoint = self._out
            if endpoint is None:
                raise TransportError(f"The USB connection closed after {total} confirmed bytes.")
            chunk = data[total:total + 4096]
            try:
                written = endpoint.write(chunk, timeout=30000)
            except (self._usb.USBError, NotImplementedError) as exc:
                # A timeout can occur after bytes have reached the cutter.
                # Do not replay a transfer whose accepted length is unknown.
                _log.warning("pyusb write failed after %d/%d bytes (%s): %s",
                             total, len(data), type(exc).__name__, exc)
                raise TransportError(f"USB write failed after {total} confirmed bytes: {exc}") from exc
            if not 0 < written <= len(chunk):
                raise TransportError(f"USB write made no valid progress after {total} bytes.")
            total += written
        return total

    def read(self, size: int = 64, timeout_ms: int = 10000) -> bytes:
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            reply = take_reply(self._reply_buffer)
            if reply:
                return reply
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                partial = bytes(self._reply_buffer)
                self._reply_buffer.clear()
                _log.warning("pyusb read timed out after %d ms (partial=%r)", timeout_ms, partial)
                raise TransportError(f"The cutter did not answer within {timeout_ms} ms "
                                     f"(got {partial!r})")
            endpoint = self._in
            if endpoint is None:
                raise TransportError("The USB connection is closed.")
            try:
                chunk = endpoint.read(size, timeout=max(1, min(1000, int(remaining * 1000))))
            except self._usb.USBTimeoutError:
                continue
            except (self._usb.USBError, NotImplementedError) as exc:
                _log.warning("pyusb read failed (%s): %s", type(exc).__name__, exc)
                raise TransportError(f"USB read failed: {exc}") from exc
            self._reply_buffer.extend(chunk)
            if len(self._reply_buffer) > MAX_REPLY_BYTES:
                self._reply_buffer.clear()
                raise TransportError("The cutter sent an oversized reply without ETX.")

    def close(self) -> None:
        dev = getattr(self, "_dev", None)
        if dev is None:
            return
        errors = (NotImplementedError, self._usb.USBError)
        try:
            try:
                self._util.dispose_resources(dev)
            except errors as exc:
                _log.warning("releasing the USB device failed: %s", exc)
            if self._detached_driver:
                try:
                    dev.attach_kernel_driver(getattr(self, "_interface_number", 0))
                except errors as exc:
                    _log.warning("reattaching the printer driver failed: %s", exc)
        finally:
            self._detached_driver = False
            self._dev = None
            # PyUSB claims the interface again when a released endpoint is used.
            self._out = self._in = None


# --------------------------------------------------------------------------
# usblp
# --------------------------------------------------------------------------

class UsbLpTransport(Transport):
    name = "usblp"
    can_read = True

    def __init__(self, path: str | None = None, device=None, *, usb_endpoint=None):
        discovered = (find_devices() if usb_endpoint is None else
                      [(known, node) for known, node, endpoint in usb_endpoints()
                       if endpoint == usb_endpoint])
        candidates = [(known, node) for known, node in discovered
                      if node.startswith("/dev/usb/lp")
                      and (path is None or path == node)
                      and (device is None or device == known)]
        denied_device = None
        for known, cand in candidates:
            if os.path.exists(cand):
                try:
                    self._fd = os.open(cand, os.O_RDWR | os.O_NONBLOCK)
                except OSError as exc:
                    _log.debug("usblp open %s failed: %s", cand, exc)
                    if _is_usb_permission_error(exc):
                        denied_device = (known, exc)
                    continue
                if usb_endpoint is not None and not any(
                        entry == (known, cand, usb_endpoint) for entry in usb_endpoints()):
                    self.close()
                    raise NotFound("The selected USB cutter disconnected.")
                self.path = cand
                self.device = known
                self._reply_buffer = bytearray()
                _log.info("usblp opened %s on %s", known.name, cand)
                return
        if denied_device is not None:
            raise _claim_error(*denied_device) from denied_device[1]
        raise NotFound(
            "No writable /dev/usb/lp* device. Either the cutter is not "
            "attached or the usblp driver did not bind to it.")

    def write(self, data: bytes) -> int:
        total = 0
        deadline = time.monotonic() + 30
        while total < len(data):
            try:
                written = os.write(self._fd, data[total:total + 4096])
            except BlockingIOError:
                written = 0
            except OSError as exc:
                raise TransportError(f"Write to {self.path} failed after {total} bytes: {exc}") from exc
            if written:
                total += written
                deadline = time.monotonic() + 30
            elif time.monotonic() >= deadline:
                raise TransportError(f"No write progress on {self.path} after {total} bytes.")
            else:
                time.sleep(0.01)
        return total

    def read(self, size: int = 64, timeout_ms: int = 10000) -> bytes:
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            reply = take_reply(self._reply_buffer)
            if reply:
                return reply
            if time.monotonic() >= deadline:
                break
            try:
                chunk = os.read(self._fd, size)
            except BlockingIOError:
                time.sleep(0.02)
                continue
            except OSError as exc:
                raise TransportError(f"Read from {self.path} failed: {exc}") from exc
            if chunk:
                self._reply_buffer.extend(chunk)
                if len(self._reply_buffer) > MAX_REPLY_BYTES:
                    self._reply_buffer.clear()
                    raise TransportError(f"Oversized reply on {self.path} without ETX.")
            else:
                time.sleep(0.02)
        partial = bytes(self._reply_buffer)
        self._reply_buffer.clear()
        raise TransportError(
            f"No answer on {self.path} within {timeout_ms} ms (got {partial!r}). "
            f"usblp buffers replies unhelpfully; for a registered cut use "
            f"pyusb.")

    def close(self) -> None:
        # Forget the number first: once closed, it can name another open file.
        fd, self._fd = self._fd, -1
        if fd < 0:
            return
        try:
            os.close(fd)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Windows usbprint.sys (USB Printing Support)
# --------------------------------------------------------------------------

_USBPRINT_VID_PID = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)


def _parse_usbprint_vid_pid(path: str) -> tuple[int, int] | None:
    match = _USBPRINT_VID_PID.search(path)
    if not match:
        return None
    return int(match.group(1), 16), int(match.group(2), 16)


def _windows_usbprint_paths() -> list[str]:
    """Enumerate active Windows USBPRINT device interface paths via SetupAPI."""
    if sys.platform != "win32":
        return []
    try:
        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    except OSError as exc:
        _log.debug("setupapi.dll unavailable: %s", exc)
        return []

    class _Guid(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _SpDeviceInterfaceData(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("InterfaceClassGuid", _Guid),
            ("Flags", ctypes.c_uint32),
            ("Reserved", ctypes.c_size_t),
        ]

    # GUID_DEVINTERFACE_USBPRINT = {28d78fad-5a12-11d1-ae5b-0000f803a8c2}
    guid = _Guid(
        0x28D78FAD, 0x5A12, 0x11D1,
        (ctypes.c_ubyte * 8)(0xAE, 0x5B, 0x00, 0x00, 0xF8, 0x03, 0xA8, 0xC2),
    )
    digcf_present_interface = 0x00000002 | 0x00000010
    invalid_handle = ctypes.c_void_p(-1).value
    error_no_more_items = 259
    error_insufficient_buffer = 122

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(_Guid), ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32,
    ]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_Guid),
        ctypes.c_uint32, ctypes.POINTER(_SpDeviceInterfaceData),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = ctypes.c_int
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_SpDeviceInterfaceData),
        ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = ctypes.c_int
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.restype = ctypes.c_int

    hdevinfo = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, digcf_present_interface,
    )
    if not hdevinfo or hdevinfo == invalid_handle:
        _log.debug("SetupDiGetClassDevsW failed (err=%d)", ctypes.get_last_error())
        return []

    paths: list[str] = []
    detail_cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    try:
        index = 0
        while True:
            iface_data = _SpDeviceInterfaceData()
            iface_data.cbSize = ctypes.sizeof(_SpDeviceInterfaceData)
            ok = setupapi.SetupDiEnumDeviceInterfaces(
                hdevinfo, None, ctypes.byref(guid), index, ctypes.byref(iface_data),
            )
            if not ok:
                err = ctypes.get_last_error()
                if err != error_no_more_items:
                    _log.debug("SetupDiEnumDeviceInterfaces stopped at %d (err=%d)", index, err)
                break
            index += 1
            required = ctypes.c_uint32(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdevinfo, ctypes.byref(iface_data), None, 0, ctypes.byref(required), None,
            )
            err = ctypes.get_last_error()
            if err != error_insufficient_buffer or required.value <= 4:
                continue
            buf = ctypes.create_string_buffer(required.value)
            struct.pack_into("<I", buf, 0, detail_cb_size)
            if setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdevinfo, ctypes.byref(iface_data), buf, required.value, None, None,
            ):
                raw_path = buf.raw[4:required.value].decode("utf-16-le", errors="ignore")
                path = raw_path.split("\x00", 1)[0]
                if path:
                    paths.append(path)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdevinfo)
    return paths


def _windows_usbprint_devices(include_unknown: bool = False) -> list[tuple[graphtec.Device | tuple[int, int], str]]:
    out: list[tuple[graphtec.Device | tuple[int, int], str]] = []
    for path in _windows_usbprint_paths():
        ids = _parse_usbprint_vid_pid(path)
        if ids is None:
            continue
        vid, pid = ids
        model = graphtec.device_for(vid, pid)
        if model is None and include_unknown and vid in (graphtec.VENDOR_GRAPHTEC, graphtec.VENDOR_CAMEO5ALPHA):
            model = (vid, pid)
        if model is not None:
            out.append((model, path))
    return out


class _Win32OverlappedHandle:
    """Overlapped ReadFile/WriteFile wrapper around a Windows usbprint handle.

    Opens the USBPRINT interface exclusively (share mode 0) with
    FILE_FLAG_OVERLAPPED so a persistent background reader can keep a pending
    ReadFile active while foreground writes run concurrently.
    """

    def __init__(self, path: str):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", ctypes.c_uint32),
                ("OffsetHigh", ctypes.c_uint32),
                ("hEvent", ctypes.c_void_p),
            ]

        self._kernel32 = kernel32
        self._overlapped_cls = _Overlapped
        self._invalid_handle = ctypes.c_void_p(-1).value
        self._error_io_pending = 997
        self._error_operation_aborted = 995
        self._wait_object_0 = 0
        self._wait_timeout = 258
        self._infinite = 0xFFFFFFFF

        kernel32.CreateFileW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.WriteFile.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_Overlapped),
        ]
        kernel32.WriteFile.restype = ctypes.c_int
        kernel32.ReadFile.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_Overlapped),
        ]
        kernel32.ReadFile.restype = ctypes.c_int
        kernel32.CreateEventW.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p,
        ]
        kernel32.CreateEventW.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.GetOverlappedResult.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_Overlapped),
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_int,
        ]
        kernel32.GetOverlappedResult.restype = ctypes.c_int
        kernel32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Overlapped)]
        kernel32.CancelIoEx.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        generic_rw = 0x80000000 | 0x40000000
        share_exclusive = 0
        open_existing = 3
        file_flag_overlapped = 0x40000000
        handle = kernel32.CreateFileW(
            path, generic_rw, share_exclusive, None, open_existing, file_flag_overlapped, None,
        )
        if not handle or handle == self._invalid_handle:
            err = ctypes.get_last_error()
            raise OSError(err, ctypes.FormatError(err))
        self._handle = handle

    def _run_io(self, io_fn, buf, length: int, timeout_ms: int | None) -> int:
        handle = self._handle
        if not handle:
            raise OSError("Windows usbprint handle is closed.")
        event = self._kernel32.CreateEventW(None, 1, 0, None)
        if not event:
            err = ctypes.get_last_error()
            raise OSError(err, ctypes.FormatError(err))
        ov = self._overlapped_cls()
        ov.hEvent = event
        transferred = ctypes.c_uint32(0)
        try:
            ok = io_fn(handle, buf, length, ctypes.byref(transferred), ctypes.byref(ov))
            if ok:
                return int(transferred.value)
            err = ctypes.get_last_error()
            if err != self._error_io_pending:
                raise OSError(err, ctypes.FormatError(err))
            wait_ms = self._infinite if timeout_ms is None else max(1, int(timeout_ms))
            wait = self._kernel32.WaitForSingleObject(event, wait_ms)
            if wait == self._wait_object_0:
                if not self._kernel32.GetOverlappedResult(
                    handle, ctypes.byref(ov), ctypes.byref(transferred), 1,
                ):
                    err = ctypes.get_last_error()
                    raise OSError(err, ctypes.FormatError(err))
                return int(transferred.value)
            # Cancel pending I/O and wait for completion before freeing buf/ov.
            self._kernel32.CancelIoEx(handle, ctypes.byref(ov))
            done = self._kernel32.GetOverlappedResult(
                handle, ctypes.byref(ov), ctypes.byref(transferred), 1,
            )
            if done and transferred.value > 0:
                return int(transferred.value)
            if wait == self._wait_timeout:
                raise TimeoutError("Windows usbprint I/O timed out.")
            err = ctypes.get_last_error()
            raise OSError(err, ctypes.FormatError(err))
        finally:
            self._kernel32.CloseHandle(event)

    def write(self, data: bytes, timeout_ms: int = 30000) -> int:
        buf = ctypes.create_string_buffer(data, len(data))
        return self._run_io(self._kernel32.WriteFile, buf, len(data), timeout_ms)

    def read(self, size: int = 64, timeout_ms: int = 1000) -> bytes:
        buf = ctypes.create_string_buffer(size)
        count = self._run_io(self._kernel32.ReadFile, buf, size, timeout_ms)
        return buf.raw[:count]

    def read_blocking(self, size: int = 64) -> bytes:
        """Keep one overlapped ReadFile pending until data arrives or cancel_io() runs."""
        buf = ctypes.create_string_buffer(size)
        try:
            count = self._run_io(self._kernel32.ReadFile, buf, size, None)
        except OSError as exc:
            if self._error_operation_aborted in (exc.errno, getattr(exc, "winerror", None)):
                return b""
            raise
        return buf.raw[:count]

    def cancel_io(self) -> None:
        handle = self._handle
        if handle:
            try:
                self._kernel32.CancelIoEx(handle, None)
            except OSError:
                pass

    def close(self) -> None:
        handle = self._handle
        if handle:
            self._handle = None
            try:
                self._kernel32.CancelIoEx(handle, None)
            except OSError:
                pass
            try:
                self._kernel32.CloseHandle(handle)
            except OSError:
                pass


def _has_explicit_attr(obj, name: str) -> bool:
    return hasattr(type(obj), name) or name in getattr(obj, "__dict__", {})


class WinUsbPrintTransport(Transport):
    """Windows USB Printing Support (`usbprint.sys`) transport.

    Used automatically on Windows when the cutter uses the default Windows
    printer driver instead of WinUSB or libusb-win32. Keeps one overlapped
    ReadFile pending on a background thread so short read timeouts never
    cancel in-flight USB IN transfers.
    """

    name = "usbprint"
    can_read = True

    def __init__(self, path: str | None = None, device: graphtec.Device | None = None, *,
                 usb_endpoint=None, _open_handle=_Win32OverlappedHandle):
        candidates = [
            (known, cand_path)
            for known, cand_path in _windows_usbprint_devices()
            if (path is None or path == cand_path)
            and (device is None or device == known)
            and (not isinstance(usb_endpoint, str) or usb_endpoint == cand_path)
        ]
        if not candidates:
            raise NotFound(
                "No Silhouette cutter found on Windows USB Printing Support (usbprint.sys)."
            )
        if len(candidates) > 1 and path is None and not isinstance(usb_endpoint, str):
            raise TransportError(
                "More than one matching cutter is using Windows USB Printing Support. "
                "Disconnect the other cutter or use a WinUSB driver to select by USB port."
            )
        known, cand_path = candidates[0]
        try:
            self._io = _open_handle(cand_path)
        except OSError as exc:
            _log.warning("usbprint open failed for %s: %s", known.name, exc)
            raise TransportError(
                f"Could not open the {known.name} via Windows USB Printing Support: {exc}. "
                "Close Silhouette Studio or any other app using the cutter and try again."
            ) from exc
        self.path = cand_path
        self.device = known
        self._cond = threading.Condition()
        self._reply_buffer = bytearray()
        self._read_error: OSError | None = None
        self._overflowed = False
        self._closing = False
        self._reader = threading.Thread(
            target=self._reader_loop, name="cutline-usbprint-reader", daemon=True,
        )
        self._reader.start()
        _log.info("usbprint opened %s (%s)", known.name, known.usb_id)

    def _reader_loop(self) -> None:
        use_blocking = _has_explicit_attr(self._io, "read_blocking")
        while not self._closing:
            try:
                chunk = (self._io.read_blocking(64) if use_blocking
                         else self._io.read(64, timeout_ms=200))
            except TimeoutError:
                continue
            except StopIteration:
                break
            except OSError as exc:
                if self._closing:
                    break
                _log.warning("usbprint background reader failed: %s", exc)
                with self._cond:
                    self._read_error = exc
                    self._cond.notify_all()
                break
            if not chunk:
                if self._closing:
                    break
                continue
            with self._cond:
                if len(self._reply_buffer) + len(chunk) > MAX_REPLY_BYTES:
                    self._reply_buffer.clear()
                    self._overflowed = True
                else:
                    self._reply_buffer.extend(chunk)
                self._cond.notify_all()

    def write(self, data: bytes) -> int:
        total = 0
        while total < len(data):
            io_handle = self._io
            if io_handle is None:
                raise TransportError(f"The USB connection closed after {total} confirmed bytes.")
            chunk = data[total:total + 4096]
            try:
                written = io_handle.write(chunk, timeout_ms=30000)
            except (TimeoutError, OSError) as exc:
                _log.warning("usbprint write failed after %d/%d bytes: %s", total, len(data), exc)
                raise TransportError(
                    f"Windows USB write failed after {total} confirmed bytes: {exc}"
                ) from exc
            if not 0 < written <= len(chunk):
                raise TransportError(f"Windows USB write made no valid progress after {total} bytes.")
            total += written
        return total

    def read(self, size: int = 64, timeout_ms: int = 10000) -> bytes:
        deadline = time.monotonic() + timeout_ms / 1000.0
        with self._cond:
            while True:
                if self._overflowed:
                    self._overflowed = False
                    raise TransportError("The cutter sent an oversized reply without ETX.")
                reply = take_reply(self._reply_buffer)
                if reply:
                    return reply
                if self._read_error is not None:
                    raise TransportError(f"Windows USB read failed: {self._read_error}") from self._read_error
                if self._closing:
                    raise TransportError("Windows USB transport is closed.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    partial = bytes(self._reply_buffer)
                    self._reply_buffer.clear()
                    _log.warning("usbprint read timed out after %d ms (partial=%r)", timeout_ms, partial)
                    raise TransportError(
                        f"The cutter did not answer within {timeout_ms} ms (got {partial!r})"
                    )
                self._cond.wait(timeout=remaining)

    def close(self) -> None:
        io_handle = getattr(self, "_io", None)
        if io_handle is None:
            return
        with self._cond:
            self._closing = True
            self._cond.notify_all()
        if _has_explicit_attr(io_handle, "cancel_io"):
            try:
                io_handle.cancel_io()
            except OSError:
                pass
        reader = getattr(self, "_reader", None)
        if reader is not None and reader.is_alive() and reader is not threading.current_thread():
            reader.join(timeout=0.2)
            if reader.is_alive() and _has_explicit_attr(io_handle, "cancel_io"):
                try:
                    io_handle.cancel_io()
                except OSError:
                    pass
                reader.join(timeout=1.8)
        self._io = None
        try:
            io_handle.close()
        except OSError:
            pass


# --------------------------------------------------------------------------
# file
# --------------------------------------------------------------------------

class FileTransport(Transport):
    """Capture the stream instead of sending it."""

    name = "file"
    can_read = False

    def __init__(self, path, device: graphtec.Device | None = None):
        self.path = str(path)
        self.device = device
        self._fh = open(self.path, "wb")

    def write(self, data: bytes) -> int:
        return self._fh.write(data)

    def close(self) -> None:
        self._fh.close()

    def run(self, steps, log=lambda m: None, *, wait_done: bool = False, control=None) -> int:
        """Write everything and report, rather than check, each expectation."""
        sent = 0
        for step in steps:
            if step.kind == "write":
                if step.note:
                    log(step.note)
                sent += self.write(step.data)
            elif step.kind == "pause":
                log(f"{step.note} (dry run; the job would wait for Resume here)")
            elif step.kind == "expect":
                log(f"{step.note or 'reply'}: not checked (dry run; the "
                    f"cutter would answer {step.expect!r})")
        return sent


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

def _windows_usb_endpoints(include_unknown):
    out = []
    seen = set()
    usbprint_devices = _windows_usbprint_devices(include_unknown)
    usbprint_models = {model for model, _ in usbprint_devices}
    try:
        import usb.core
    except ImportError:
        usb = None
    else:
        for backend_name, backend in _usb_backends():
            try:
                for dev in usb.core.find(find_all=True, backend=backend):
                    vid, pid = dev.idVendor, dev.idProduct
                    model = graphtec.device_for(vid, pid)
                    if model is None and include_unknown and vid in (graphtec.VENDOR_GRAPHTEC,
                                                                     graphtec.VENDOR_CAMEO5ALPHA):
                        model = (vid, pid)
                    if model is None:
                        continue
                    endpoint = (dev.bus, dev.address)
                    if (model, endpoint) in seen:
                        continue
                    seen.add((model, endpoint))
                    how = "USB Printing Support" if model in usbprint_models else "bulk endpoints only"
                    out.append((model, how, endpoint))
            except (OSError, usb.core.NoBackendError, usb.core.USBError, NotImplementedError) as exc:
                _log.debug("Windows pyusb[%s] discovery failed (%s): %s",
                           backend_name, type(exc).__name__, exc)

    if not out and usbprint_devices:
        for model, path in usbprint_devices:
            out.append((model, "USB Printing Support", path))
    return out


def usb_endpoints(*, include_unknown=False):
    """Return model, printer node, and this enumeration's bus/address."""
    if sys.platform == "win32":
        return _windows_usb_endpoints(include_unknown)
    out: list[tuple[graphtec.Device, str]] = []
    root = "/sys/bus/usb/devices"
    if not os.path.isdir(root):
        return out
    for entry in sorted(os.listdir(root)):
        base = os.path.join(root, entry)
        try:
            with open(os.path.join(base, "idVendor")) as fh:
                vid = int(fh.read().strip(), 16)
            with open(os.path.join(base, "idProduct")) as fh:
                pid = int(fh.read().strip(), 16)
        except (OSError, ValueError):
            continue
        dev = graphtec.device_for(vid, pid)
        if dev is None:
            if not include_unknown or vid not in (graphtec.VENDOR_GRAPHTEC, graphtec.VENDOR_CAMEO5ALPHA):
                continue
            dev = (vid, pid)
        try:
            with open(os.path.join(base, "busnum")) as fh:
                bus = int(fh.read())
            with open(os.path.join(base, "devnum")) as fh:
                address = int(fh.read())
            children = sorted(os.listdir(base))
        except (OSError, ValueError):
            continue
        lp = ""
        for sub in children:
            cand = os.path.join(base, sub, "usbmisc")
            if os.path.isdir(cand):
                try:
                    names = os.listdir(cand)
                except OSError:
                    continue
                if names:
                    lp = f"/dev/usb/{names[0]}"
        out.append((dev, lp or "bulk endpoints only", (bus, address)))
    return out


def find_devices() -> list[tuple[graphtec.Device, str]]:
    return [(device, node) for device, node, _ in usb_endpoints()]


def open_transport(prefer: str = "auto", dump_to=None,
                   device: graphtec.Device | None = None,
                   bluetooth_id: str | None = None, *, bluetooth_name: str | None = None,
                   bluetooth_channel: int | None = None, allow_unknown_firmware: bool = False,
                   usb_endpoint=None) -> Transport:
    """Open the best available transport.

    Automatic selection tries USB. Bluetooth Classic and LE are explicit
    choices so the job is sent to the intended cutter.
    """
    _log.info(
        "open_transport(prefer=%r, device=%s, endpoint=%r, bt_id=%s)",
        prefer, device.name if device else None, usb_endpoint, bool(bluetooth_id),
    )
    if prefer == "file" or dump_to is not None:
        if dump_to is None:
            raise TransportError("the file transport needs a path to write to")
        return FileTransport(dump_to, device)
    if prefer == "ble":
        from .ble import BleTransport
        return BleTransport(bluetooth_id, device, name=bluetooth_name,
                            allow_unknown=allow_unknown_firmware)
    if prefer == "bluetooth":
        from .rfcomm import ClassicTransport
        return ClassicTransport(bluetooth_id, device, name=bluetooth_name,
                                channel=bluetooth_channel, allow_unknown=allow_unknown_firmware)
    errors = []
    permission_error: UsbPermissionError | None = None
    auto_order = ("pyusb", "usbprint") if sys.platform == "win32" else ("pyusb", "usblp")
    order = {"auto": auto_order,
             "pyusb": ("pyusb",), "usblp": ("usblp",), "usbprint": ("usbprint",)}.get(prefer)
    if order is None:
        raise TransportError(f"unknown transport {prefer!r}")
    for kind in order:
        try:
            _log.debug("Trying transport %s", kind)
            if kind == "pyusb":
                if isinstance(usb_endpoint, str):
                    raise NotFound("Selected endpoint uses Windows USB Printing Support.")
                return PyUsbTransport(device, usb_endpoint=usb_endpoint) if usb_endpoint else PyUsbTransport(device)
            if kind == "usbprint":
                return (WinUsbPrintTransport(device=device, usb_endpoint=usb_endpoint)
                        if usb_endpoint else WinUsbPrintTransport(device=device))
            if usb_endpoint:
                return UsbLpTransport(device=device, usb_endpoint=usb_endpoint)
            return UsbLpTransport(device=device)
        except TransportError as exc:
            _log.info("Transport %s unavailable: %s", kind, exc)
            if isinstance(exc, UsbPermissionError) and permission_error is None:
                permission_error = exc
            errors.append(f"{kind}: {exc}")
    if permission_error is not None:
        raise permission_error
    raise NotFound("No usable transport to the cutter.\n  "
                   + "\n  ".join(errors))
