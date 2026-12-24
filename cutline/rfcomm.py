"""Bluetooth Classic transport using the cutter's RFCOMM serial profile."""

import errno
import re
import socket
import subprocess
import sys
import time

from . import debug_log, graphtec
from .bluetooth import Candidate, confirm_firmware, select_candidate
from .transport import MAX_REPLY_BYTES, NotFound, Transport, TransportError, take_reply

_log = debug_log.get_logger("rfcomm")

DEFAULT_CHANNEL = 1
# Silhouette Studio 5.0.556.1, captured on 2026-11-21: the Cameo 4 took
# 18.35 s to accept the RFCOMM session (SABM to UA), and Windows waited.
CONNECT_TIMEOUT_S = 40
# Captured on Linux the same day: a session opened a few seconds after the
# previous one can complete RFCOMM while the cutter never grants credits, so
# nothing (not even FG) is sent. A healthy first reply took 0.32 s; a stalled
# session is closed and reopened. The cutter frees the stuck link ~20.3 s
# later, and until then a connect is refused with EBUSY (or EHOSTDOWN while
# the link drops), so busy retries must outlast that.
FIRST_REPLY_TIMEOUT_MS = 5000
OPEN_ATTEMPTS = 2
CONNECT_ATTEMPTS = 10
CONNECT_RETRY_DELAY_S = 3
_LINK_STILL_CLOSING = {errno.EBUSY, errno.EHOSTDOWN}
# Measured 2026-11-23 with the cutter switched off (the radio cannot tell that
# from out of range or Bluetooth off): every connect failed with
# EHOSTDOWN after 5.13-5.15 s, the Classic page timeout (5.12 s). An EHOSTDOWN
# that took that long means nothing answered the page, not a closing link.
PAGE_TIMEOUT_S = 4.5
PAGE_ATTEMPTS = 2
LINK_RESET_SETTLE_S = 3


# Studio's search, read from BluetoothIO.dll and seen live on 2026-11-21: a
# Classic inquiry of 10 x 1.28 s = 12.8 s, which also returns paired devices.
INQUIRY_S = 13
# Measured 2026-11-22 on a Cameo 4 with BlueZ 5.88: Device1.Pair bonded it by
# Secure Simple Pairing (Just Works) in about 5 s, with no prompt on either side.
PAIR_TIMEOUT_S = 60


class ReplyTimeout(TransportError):
    """No reply arrived in time."""


class LinkDropped(TransportError):
    """The cutter or BlueZ ended the session."""


_DROPPED = {errno.ECONNABORTED, errno.ECONNRESET, errno.ENOTCONN}
_ADDRESS = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", re.I)
# bluetoothctl colors some lines even when its output is not a terminal.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def available():
    return hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM")


def _run(args):
    try:
        options = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
        return _ANSI.sub("", subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=5, **options).stdout)
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _call(args, timeout):
    """Run a slow BlueZ command (an inquiry, a pairing): (status, stdout, stderr)."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
        return done.returncode, _ANSI.sub("", done.stdout), _ANSI.sub("", done.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "", str(exc)


def _info(address):
    return _run(["bluetoothctl", "info", address]).lower().replace("br/edr.", "bredr.")


def _flag(details, name):
    for key in (f"bredr.{name}", name):
        if found := re.search(rf"^\s*{re.escape(key)}:\s*(yes|no)\b", details, re.M):
            return found[1] == "yes"
    return None


def _bonded(details):
    """BlueZ 5.66+ reports Bonded apart from Paired: a plain RFCOMM connect to
    an unpaired Cameo 4 pairs it but keeps no key (seen 2026-11-22)."""
    if "not available" in details.split("\n", 1)[0]:
        return False
    found = _flag(details, "bonded")
    return _flag(details, "paired") if found is None else found


def bonded(address):
    """Whether BlueZ keeps a key for this device: True, False, or None when
    that cannot be told (no BlueZ, or not Linux)."""
    if not sys.platform.startswith("linux"):
        return None
    details = _info(address)
    return _bonded(details) if details.strip() else None


def _devices(output):
    """(address, name) for each "Device <address> <name>" line bluetoothctl prints."""
    for line in output.splitlines():
        tag, _, rest = line.strip().partition(" ")
        address, _, name = rest.partition(" ")
        if tag == "Device" and _ADDRESS.fullmatch(address) and name:
            yield address, name.strip()


def _paired_classic():
    """(Candidate, Classic link connected) for each paired Classic device (Linux)."""
    # BlueZ has used both paired-device commands across releases.
    # Device details distinguish Classic profiles from LE-only records.
    for args in (("devices", "Paired"), ("paired-devices",)):
        for address, name in _devices(_run(["bluetoothctl", *args])):
            details = _info(address)
            if "00001101-0000-1000-8000-00805f9b34fb" in details or "bredr.paired: yes" in details:
                yield Candidate(address.upper(), name), "bredr.connected: yes" in details


def paired_by_connection():
    """(paired, connected): paired Classic cutters, and those with a link
    open now, read in one pass of bluetoothctl."""
    if sys.platform.startswith("linux"):
        records = list(_paired_classic())
        return [r for r, _ in records], [r for r, connected in records if connected]
    return list(paired_candidates()), []


def paired_candidates(*, connected=False):
    if sys.platform.startswith("linux"):
        for record, is_connected in _paired_classic():
            if is_connected or not connected:
                yield record
    elif sys.platform == "win32" and not connected:
        command = ("Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
                   "ForEach-Object { $_.FriendlyName + '|' + $_.InstanceId }")
        for line in _run(["powershell", "-NoProfile", "-Command", command]).splitlines():
            name, _, instance = line.partition("|")
            match = re.search(r"BTHENUM\\DEV_([0-9a-f]{12})", instance, re.I)
            if match and name:
                mac = match[1].upper()
                yield Candidate(":".join(mac[i:i + 2] for i in range(0, 12, 2)), name.strip())


def nearby_candidates(*, fresh=False):
    """Cutters a Classic inquiry hears that BlueZ keeps no key for (Linux).
    BlueZ forgets such a device about 30 s after the search ends."""
    if not sys.platform.startswith("linux"):
        return []
    _, output, _ = _call(["bluetoothctl", "--timeout", str(INQUIRY_S), "scan", "bredr"], INQUIRY_S + 10)
    heard = {address.upper() for address in re.findall(
        r"\[NEW\] Device (" + _ADDRESS.pattern + r")", output, re.I)}
    heard.update(address.upper() for address in re.findall(
        r"\[CHG\] Device (" + _ADDRESS.pattern + r") RSSI: *(?!nil)\S+", output, re.I))
    found = []
    for address, name in _devices(_run(["bluetoothctl", "devices"])):
        record = Candidate(address.upper(), name)
        if fresh and record.identifier not in heard:
            continue
        if record.catalog_name is None:
            continue
        details = _info(address)
        # The cutter's LE record shares its name; it has a random address and
        # no Class of Device, which only a Classic inquiry reports.
        if "(random)" in details.split("\n", 1)[0] or "class:" not in details:
            continue
        if fresh or _bonded(details) is False:
            found.append(record)
    return found


def _device_path(address):
    suffix = "/dev_" + address.upper().replace(":", "_")
    return next((line.strip() for line in _run(["busctl", "--list", "tree", "org.bluez"]).splitlines()
                 if line.strip().endswith(suffix)), None)


def pair(address):
    """Bond with a cutter through BlueZ, as Windows did when Studio selected
    one (Secure Simple Pairing, Just Works). Linux only."""
    address = address.upper()
    if not sys.platform.startswith("linux"):
        raise TransportError(f"{address} is not paired. Pair it in the system's Bluetooth settings, "
                             "then try again.")
    path = _device_path(address)
    if path is None:
        nearby_candidates()   # forgotten since the search, or never heard: listen again
        path = _device_path(address)
    if path is None:
        raise NotFound(f"No cutter detected at {address}.")
    status, _, error = _call(["busctl", f"--timeout={PAIR_TIMEOUT_S}", "call", "org.bluez", path,
                              "org.bluez.Device1", "Pair"], PAIR_TIMEOUT_S + 5)
    reason = error.strip().removeprefix("Call failed:").strip()
    if status == 0 or reason.replace(" ", "") == "AlreadyExists":
        return
    if reason.replace(" ", "").lower() == "pagetimeout":   # nothing answered
        raise NotFound(f"No cutter detected at {address}.")
    raise TransportError(f"Could not pair with {address}. {reason or 'BlueZ did not answer.'}")


def _inquiry():
    if sys.platform.startswith("linux"):
        return nearby_candidates()
    try:
        import bluetooth as pybluez
        return [Candidate(address.upper(), name or "") for address, name in
                pybluez.discover_devices(duration=8, lookup_names=True) if _ADDRESS.fullmatch(address)]
    except (ImportError, OSError, AttributeError):
        return []


def _candidates(include_all=False):
    seen = {}
    for record in paired_candidates():
        if record.model is not None or record.identifier not in seen:
            seen[record.identifier] = record
    if not any(record.model is not None for record in seen.values()):
        for record in _inquiry():
            if record.model is not None or record.identifier not in seen:
                seen[record.identifier] = record
    return sorted((r for r in seen.values() if include_all or r.model is not None),
                  key=lambda r: (r.name.casefold(), r.identifier))


def discover(include_all=False):
    return [(r.identifier, r.name) for r in _candidates(include_all)]


class ClassicTransport(Transport):
    name = "bluetooth"
    can_read = True

    def __init__(self, identifier=None, device=None, *, name=None, channel=None, allow_unknown=False):
        if not available():
            raise TransportError("This Python build has no Bluetooth Classic RFCOMM socket support.")
        if identifier and name:
            raise TransportError("Select a Bluetooth cutter by identifier or name.")
        channel = DEFAULT_CHANNEL if channel is None else channel
        if not 1 <= channel <= 30:
            raise TransportError("The RFCOMM channel must be between 1 and 30.")
        if identifier and not _ADDRESS.fullmatch(identifier):
            raise TransportError("Bluetooth Classic requires a MAC address such as AA:BB:CC:DD:EE:FF.")
        known = select_candidate(_candidates(include_all=bool(name)), name=name, expected=device) if not identifier else None
        self.identifier = identifier.upper() if identifier else known.identifier
        self._socket = None
        self._buffer = bytearray()
        try:
            _log.info("RFCOMM opening %s on channel %d", self.identifier, channel)
            if bonded(self.identifier) is False:
                _log.info("RFCOMM %s is not bonded; pairing first", self.identifier)
                pair(self.identifier)
            version = self._open_session(channel)
            _log.info("RFCOMM %s firmware: %r", self.identifier, version)
            self.device = confirm_firmware(version, device, known.model if known else None,
                                           allow_unknown=allow_unknown)
        except OSError as exc:
            _log.warning("RFCOMM connect to %s ch %d failed (errno=%s): %s",
                         self.identifier, channel, exc.errno, exc)
            self.close()
            if exc.errno == errno.EHOSTDOWN:
                # Nothing answered: the cutter may be off, out of range, or have
                # its Bluetooth off. Say what was seen, not a guess at why.
                raise NotFound(f"No cutter detected at {self.identifier}.") from exc
            if exc.errno == errno.EBUSY:
                # Still busy after every retry: another connection holds the
                # cutter. A Cutline window keeps its link open between actions.
                raise TransportError(
                    f"{self.identifier} is in use by another Bluetooth connection, such as a Cutline "
                    "window or Silhouette Studio. Close it, or wait a few minutes, then try again.") from exc
            raise TransportError(f"Could not connect to {self.identifier} on RFCOMM channel {channel}. "
                                 f"Check that the cutter is paired. {exc}") from exc
        except BaseException:
            self.close()
            raise

    def _open_session(self, channel):
        """Connect and read the firmware, reopening a session that stalls."""
        for session in range(1, OPEN_ATTEMPTS + 1):
            self._connect(channel)
            try:
                self._firmware = self.query_text(graphtec.QUERY_FIRMWARE_VERSION,
                                                 timeout_ms=FIRST_REPLY_TIMEOUT_MS)
                return self._firmware
            except LinkDropped:
                # Seen 2026-11-22 just after pairing: BlueZ drops the ACL it
                # paired on a few seconds later, taking a new session with it.
                self.close()
                self._buffer.clear()
                if session == OPEN_ATTEMPTS:
                    raise TransportError(
                        f"{self.identifier} dropped the Bluetooth connection as it opened. "
                        "Try again.") from None
                time.sleep(LINK_RESET_SETTLE_S)
            except ReplyTimeout:
                self.close()
                self._buffer.clear()
                if session == OPEN_ATTEMPTS:
                    raise TransportError(
                        f"{self.identifier} accepted the Bluetooth connection but did not answer. "
                        "Turn the cutter off and on, then try again.") from None
                # This session was the cutter's only connection (another one
                # would have refused ours with EBUSY), so drop the stalled
                # link rather than wait ~20 s for the cutter to free it.
                self._reset_link()

    def _connect(self, channel):
        """Open the RFCOMM link, retrying only while a previous link closes.
        Each attempt uses a new socket: a socket whose connect failed cannot
        be connected again."""
        reset = False
        unanswered = 0
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            self._socket = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            self._socket.settimeout(CONNECT_TIMEOUT_S)
            started = time.monotonic()
            try:
                self._socket.connect((self.identifier, channel))
                _log.debug("RFCOMM connect attempt %d succeeded in %.2fs",
                           attempt, time.monotonic() - started)
                return
            except OSError as exc:
                elapsed = time.monotonic() - started
                _log.debug("RFCOMM connect attempt %d failed after %.2fs (errno=%s): %s",
                           attempt, elapsed, exc.errno, exc)
                self.close()
                timed_out = isinstance(exc, TimeoutError) or exc.errno == errno.ETIMEDOUT
                # Nothing answered the page: retrying for the ~30 s a closing
                # link needs would only keep the window waiting.
                if exc.errno == errno.EHOSTDOWN and time.monotonic() - started >= PAGE_TIMEOUT_S:
                    unanswered += 1
                    if unanswered == PAGE_ATTEMPTS:
                        raise
                # A timeout with nothing sent is an orphaned kernel session;
                # one reset clears it. EBUSY is never reset: it can be another
                # program's live connection, perhaps mid-cut.
                if timed_out and not reset and self._reset_link():
                    reset = True
                    continue
                if exc.errno not in _LINK_STILL_CLOSING or attempt == CONNECT_ATTEMPTS:
                    raise
                time.sleep(CONNECT_RETRY_DELAY_S)

    def _reset_link(self):
        """Drop the classic link through BlueZ, which ends any RFCOMM session
        left on it. Captured 2026-11-21: an orphaned session blocked every
        connect for minutes and `bluetoothctl disconnect` cleared it."""
        if not sys.platform.startswith("linux"):
            return False
        _run(["bluetoothctl", "disconnect", self.identifier])
        time.sleep(LINK_RESET_SETTLE_S)
        return True

    def write(self, data):
        if self._socket is None:
            raise TransportError("Bluetooth Classic transport is closed.")
        try:
            self._socket.settimeout(30)
            self._socket.sendall(data)
        except OSError as exc:
            kind = LinkDropped if exc.errno in _DROPPED else TransportError
            raise kind(f"Bluetooth Classic write failed. {exc}") from exc
        return len(data)

    def read(self, size=64, timeout_ms=10000):
        if self._socket is None:
            raise TransportError("Bluetooth Classic transport is closed.")
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            reply = take_reply(self._buffer)
            if reply:
                return reply
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._buffer.clear()
                raise ReplyTimeout("Bluetooth Classic reply timed out.")
            try:
                self._socket.settimeout(remaining)
                chunk = self._socket.recv(size)
            except TimeoutError as exc:
                self._buffer.clear()
                raise ReplyTimeout("Bluetooth Classic reply timed out.") from exc
            except OSError as exc:
                kind = LinkDropped if exc.errno in _DROPPED else TransportError
                raise kind(f"Bluetooth Classic read failed. {exc}") from exc
            if not chunk:
                raise LinkDropped("Bluetooth Classic cutter disconnected.")
            self._buffer.extend(chunk)
            if len(self._buffer) > MAX_REPLY_BYTES:
                self._buffer.clear()
                raise TransportError("Bluetooth Classic cutter sent an oversized reply without ETX.")

    def close(self):
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
