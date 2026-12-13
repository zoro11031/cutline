"""Shared desktop cutter selection and exact endpoint binding."""

import atexit
import sys
import threading

from . import debug_log, graphtec, transport

_log = debug_log.get_logger("cutters")

AUTO = "Auto Detect"
FAMILIES = ("Cameo", "Portrait", "Curio", "Legacy")
LEGACY = {
    "Silhouette Curio": ("Curio", ((0x0B4D, 0x112C),)),
    "Silhouette Curio 2": ("Curio", ()),
    "Silhouette SD": ("Legacy", ((0x0B4D, 0x111C), (0x0B4D, 0x111D))),
    "Original Silhouette": ("Legacy", ()),
    "Craft ROBO CC200-20": ("Legacy", ((0x0B4D, 0x110A),)),
    "Craft ROBO CC300-20": ("Legacy", ((0x0B4D, 0x111A),)),
    **{name: ("Legacy", ()) for name in (
        "Craft ROBO CC100-20", "Craft ROBO CC300L-30", "Craft ROBO CC330L-30",
        "Craft ROBO Lite CC300-30", "Craft ROBO Lite CC330-30", "Graphtec CE Lite-50",
        "Xyron Wishblade")},
}
MODELS = {AUTO: AUTO}
for family in FAMILIES:
    MODELS.update((device.name, f"{family} · {device.name.removeprefix('Silhouette ')}")
                  for device in graphtec.DEVICES if device.name.startswith(f"Silhouette {family}"))
    MODELS.update((name, f"{family} · {name}") for name, (group, _) in LEGACY.items()
                  if group == family)


# With no cutter available, both windows offer a scan in the status row, as
# Silhouette Studio does, and say what to try when it finds nothing.
SCAN_LABEL = "Scan for Cutters"
SCANNING_TEXT = "Scanning for cutters…"
NOT_DETECTED_TEXT = "Cutter did not respond. Turn it on, then scan for cutters again."


def read_status(cutter, *, firmware=False):
    """(device, status line, tool codes, stored calibration or None) from an
    open link. The status line names the cutter and its state, and the
    firmware version when *firmware* is true."""
    from . import calibration
    status, codes = cutter.status_and_tools()
    text = f"{cutter.device.name} · {status}" + (f" · {cutter.firmware_version()}" if firmware else "")
    cal = None
    if cutter.can_read and cutter.device is not None and calibration.can_calibrate(cutter.device):
        try:
            cal = calibration.read(cutter)
        except (transport.TransportError, ValueError):
            cal = None
    return cutter.device, text, codes, cal


def status_failure_text(error):
    """The status line when reading the cutter failed."""
    from . import linux_usb
    if isinstance(error, transport.UsbPermissionError):
        return linux_usb.BLOCKED_STATUS_TEXT
    if isinstance(error, transport.NotFound):
        return NOT_DETECTED_TEXT
    return f"Could not read cutter status. {error}"
# On Linux a scan also finds and pairs Bluetooth cutters; elsewhere they are
# paired in the system's settings first.
NO_CUTTER_TEXT = ("No cutter found. Turn the cutter on and connect it by USB, or turn on its "
                  "Bluetooth and scan again." if sys.platform.startswith("linux") else
                  "No cutter found. Turn the cutter on and connect it by USB, "
                  "or pair it in your system's Bluetooth settings.")


def usb_choices():
    choices = {}
    for model, _, endpoint in transport.usb_endpoints(include_unknown=True):
        if isinstance(model, tuple):
            names = [name for name, (_, ids) in LEGACY.items() if model in ids]
            name = " / ".join(names) or f"Unknown cutter {model[0]:04x}:{model[1]:04x}"
        else:
            name = model.name
        if isinstance(endpoint, tuple) and len(endpoint) == 2:
            choices[endpoint] = f"{name} · USB {endpoint[0]}:{endpoint[1]}"
        else:
            choices[endpoint] = f"{name} · USB"
    return choices


def usb_target(selected=None):
    devices = transport.usb_endpoints()
    if selected is not None:
        return next((item for item in devices if item[2] == selected), None)
    return devices[0] if len(devices) == 1 else None


def usb_refusal(connection, expected, model=AUTO):
    if model in LEGACY:
        return f"{model}: sending unavailable."
    if connection[0] != "auto":
        return ""
    target = usb_target(connection[1])
    if connection[1] is None or target is None:
        return "Select a connected USB cutter." if usb_choices() else "Connect a cutter."
    if target[0] != expected:
        return f"Connected: {target[0].name}. Review the selected cutter."
    return ""


def open_link(connection, device=None):
    mode, identifier, *channel = connection
    _log.debug("open_link(mode=%r, device=%s)", mode, device.name if device else None)
    if mode == "auto":
        target = usb_target(identifier) if identifier is not None else None
        if target is None:
            raise transport.NotFound("Select a connected USB cutter.")
        if device is not None and target[0] != device:
            raise transport.TransportError(f"Connected cutter is {target[0].name}.")
        return transport.open_transport(mode, device=target[0], usb_endpoint=identifier)
    if not identifier:
        raise transport.NotFound("Select a Bluetooth cutter.")
    channel = channel[0] if channel else None
    if mode in HELD_MODES:
        return _HeldLink((mode, identifier, channel), device)
    return transport.open_transport(mode, device=device, bluetooth_id=identifier,
                                    bluetooth_channel=channel)


# One Bluetooth Classic connection is kept open across actions, as Studio
# 5.0.556.1 does (captured 2026-11-21: one link, status polled about 1 Hz).
# Measured the same day on a Cameo 4: an idle link answered status in ~20 ms
# after 60 s, while a new session took 3-55 s whenever the cutter stalled it.
# LE is not held: nothing is known about how an LE session behaves when kept.
# The one report of LE in use (Cameo 5 Alpha, Windows, 2026-12-12) is of
# sessions opened per action.
HELD_MODES = frozenset({"bluetooth"})
# Release the cutter after a while unused, so Studio or a terminal command
# can reach it; the next action reopens.
IDLE_CLOSE_S = 300

_held_lock = threading.Lock()   # guards _held and its timer
_use_lock = threading.RLock()   # one action on the link at a time
_held = None                    # (key, link)
_idle_timer = None


def refresh_reads(connection, verified):
    """Whether the periodic wireless refresh reads this cutter's status again.

    A cutter that has not answered yet is read. One that has is read again only
    on a held link, where the read is a few bytes on the open connection. LE has
    no held link: each read is a new session, and for as long as it lasts the
    window is busy and refuses to cut. Read from the code, not measured: the
    report it answers is "Connection is busy" about every 30 s with no job
    running (Cameo 5 Alpha, Bluetooth LE, Windows, 2026-12-12).

    So a verified LE cutter is not noticed going away by the timer, nor by Scan
    or Refresh Cutters, which end in the same refresh. Check Status and choosing
    the cutter read it, and every send reads its status first.
    """
    return connection != verified or connection[0] in HELD_MODES


def _answers(link):
    """Whether the link still answers a status query (ESC ENQ) with a known state.
    Only a healthy cutter status ("ready", "moving", or "unloaded") keeps the
    held link; an unknown/desynced reply or transport error drops it."""
    try:
        return link.status() in ("ready", "moving", "unloaded")
    except (transport.TransportError, OSError):
        return False


def _drop_held():
    """Close and forget the held link. Caller holds _held_lock."""
    global _held
    if _held is not None:
        try:
            _held[1].close()
        except Exception as exc:
            _log.warning("closing the held link failed: %s", exc)
        _held = None


def _close_if_idle(link):
    if not _use_lock.acquire(blocking=False):
        return  # lent out; the next release starts a new timer
    try:
        with _held_lock:
            if _held is not None and _held[1] is link:
                _drop_held()
    finally:
        _use_lock.release()


def close_held():
    """Close the held link, if any (application exit, or a test)."""
    global _idle_timer
    with _held_lock:
        if _idle_timer is not None:
            _idle_timer.cancel()
            _idle_timer = None
        _drop_held()


atexit.register(close_held)


class _HeldLink:
    """Lend the held link for one action. A transport failure during the
    action drops it, so the next action opens a fresh one."""

    def __init__(self, key, device):
        self.key, self.device, self.link = key, device, None

    def __enter__(self):
        global _held, _idle_timer
        _use_lock.acquire()
        try:
            with _held_lock:
                if _idle_timer is not None:
                    _idle_timer.cancel()
                    _idle_timer = None
                if _held is not None and _held[0] != self.key:
                    _drop_held()
                candidate = _held[1] if _held is not None else None
            # Check or open outside _held_lock so close_held() at exit is never blocked by slow BT I/O.
            if candidate is not None and not _answers(candidate):
                with _held_lock:
                    if _held is not None and _held[1] is candidate:
                        _drop_held()
                candidate = None
            if candidate is None:
                mode, identifier, channel = self.key
                opened = transport.open_transport(
                    mode, device=self.device, bluetooth_id=identifier, bluetooth_channel=channel)
                with _held_lock:
                    _held = (self.key, opened)
                candidate = opened
            self.link = candidate
            with _nearby_lock:
                _nearby.pop(self.key[1], None)   # opening it paired it
            if self.device is not None and self.link.device != self.device:
                with _held_lock:
                    if _held is not None and _held[1] is self.link:
                        _idle_timer = threading.Timer(IDLE_CLOSE_S, _close_if_idle, (self.link,))
                        _idle_timer.daemon = True
                        _idle_timer.start()
                raise transport.TransportError(f"Connected cutter is {self.link.device.name}.")
            return self.link
        except BaseException:
            _use_lock.release()
            raise

    def __exit__(self, kind, error, trace):
        global _idle_timer
        try:
            drop = isinstance(error, (transport.TransportError, OSError)) and not _answers(self.link)
            with _held_lock:
                if drop:
                    if _held is not None and _held[1] is self.link:
                        _drop_held()
                elif _held is not None and _held[1] is self.link:
                    _idle_timer = threading.Timer(IDLE_CLOSE_S, _close_if_idle, (self.link,))
                    _idle_timer.daemon = True
                    _idle_timer.start()
        finally:
            _use_lock.release()
        return False


# Classic cutters the last search heard that BlueZ keeps no key for, by
# address. Listed until paired: BlueZ itself forgets them ~30 s after a search.
_nearby_lock = threading.RLock()
_nearby = {}
# Cutter names heard over LE and searched for over Classic once already.
_searched_le = set()


def forget_nearby():
    with _nearby_lock:
        _nearby.clear()
        _searched_le.clear()


def unpaired(endpoint):
    """Whether choosing this endpoint pairs a cutter first (it was found by a
    search and not yet paired), so the windows can say so."""
    with _nearby_lock:
        return bool(endpoint) and endpoint[0] == "bluetooth" and endpoint[1] in _nearby


def wireless_choices(search=False):
    """Discover wireless candidates without opening a cutter session. Only a
    search runs a Classic inquiry: it takes 13 s and can make Bluetooth audio
    stutter, so the periodic refresh does not."""
    from . import ble, bluetooth, rfcomm

    heard = []
    inquiry = threading.Thread(
        target=lambda: heard.extend(rfcomm.nearby_candidates(fresh=True)), daemon=True)
    if search:
        inquiry.start()
    try:
        records = ble.discover()
    except transport.TransportError:
        records = ()
    paired_records, connected_records = rfcomm.paired_by_connection()
    paired = {record.identifier: record for record in paired_records if record.catalog_name}
    name_key = lambda name: (name or "").strip().casefold()
    le_names = {name_key(name) for _, name in records}
    connected = {record.identifier: record for record in connected_records if record.catalog_name}
    known_names = {name_key(record.name) for record in paired.values()}
    le_cutters = {name_key(name) for _, name in records
                  if bluetooth.advertised_model(name or "") is not None}
    with _nearby_lock:
        nearby_names = {name_key(record.name) for record in _nearby.values()}
        _searched_le.intersection_update(le_cutters)
        if not search and (new := le_cutters - known_names - nearby_names - _searched_le):
            _searched_le.update(new)
            search = True
            inquiry.start()
    if search:
        inquiry.join()
    with _nearby_lock:
        if search:
            _nearby.clear()
            _nearby.update((record.identifier, record) for record in heard)
        else:
            for address, record in tuple(_nearby.items()):
                if name_key(record.name) not in le_names:
                    _nearby.pop(address, None)
        classic = {**_nearby, **connected}
        for address, record in paired.items():
            if name_key(record.name) in le_names:
                classic[address] = record
            _nearby.pop(address, None)
    classic_names = {name_key(record.name) for record in classic.values()}
    choices = {("bluetooth", address): f"{record.name} · Bluetooth Classic · {address}"
               for address, record in classic.items()}
    choices.update({("ble", address): f"{name or 'Unknown Silhouette cutter'} · Bluetooth LE · {address}"
                    for address, name in records if name_key(name) not in classic_names})
    return choices


def discover_desktop(mode):
    if mode == "ble":
        from . import ble
        return ble.discover()
    return [(endpoint[1], label.split(" · ", 1)[0])
            for endpoint, label in wireless_choices(search=True).items()
            if endpoint[0] == mode]


def wireless_endpoint(endpoint):
    from . import bluetooth

    return isinstance(endpoint, tuple) and bool(endpoint) and endpoint[0] in bluetooth.BLUETOOTH_MODES


def wireless_refusal(connection, verified):
    if wireless_endpoint(connection) and connection != verified:
        return "Check the cutter connection first."
    return ""


def auto_model(endpoint, label):
    from . import bluetooth
    if wireless_endpoint(endpoint):
        return bluetooth.advertised_model(label.split(" · ", 1)[0])
    target = usb_target(endpoint) if endpoint else None
    return target[0] if target else None


def detected_choice(choices, preferred):
    """Keep an explicit choice or prefer an unambiguous USB connection."""
    if preferred is not None:
        return preferred if preferred in choices else None
    usb = {endpoint: label for endpoint, label in choices.items()
           if not wireless_endpoint(endpoint)}
    candidates = usb
    if len(candidates) == 1:
        endpoint, label = next(iter(candidates.items()))
        if auto_model(endpoint, label):
            return endpoint
    return None


def startup_wireless_choice(choices, known_wireless, *, preferred=None):
    """Return the sole available previously-used wireless cutter when no USB
    or other cutter is present, else None."""
    if preferred is not None or len(choices) != 1:
        return None
    endpoint = next(iter(choices))
    if not wireless_endpoint(endpoint) or unpaired(endpoint):
        return None
    mode, identifier = endpoint
    known = {(m, i.casefold()) for m, i in known_wireless}
    return endpoint if (mode, identifier.casefold()) in known else None
