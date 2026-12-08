"""Troubleshooting logs and debug build support.

Every transport, discovery, and send step logs into the ``cutline`` logger
hierarchy. A bounded in-memory ring buffer stays active in normal runs so
Help -> Save Debug Log... always has recent events without touching disk.
When debug mode is active (``--debug``, ``CUTLINE_DEBUG=1``, ``--log-file``,
or a debug build carrying ``debug-build.json``), logs also stream to a
rotating file under ``config.CONFIG_DIR / "logs"``.
"""

from __future__ import annotations

import collections
import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import pathlib
import platform
import re
import socket
import sys
import tempfile
import threading

from . import __version__, config

_LOCK = threading.RLock()
_RING_CAPACITY = 1500
_LOG_MAX_BYTES = 2_000_000
_LOG_BACKUPS = 3
_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_USBPRINT_SERIAL = re.compile(r"(vid_[0-9a-f]{4}&pid_[0-9a-f]{4})#([^#]+)#", re.I)


class _RingHandler(logging.Handler):
    """Keep the most recent formatted log lines in memory."""

    def __init__(self, capacity: int = _RING_CAPACITY):
        super().__init__(logging.DEBUG)
        self._entries: collections.deque[str] = collections.deque(maxlen=capacity)
        self._lock = threading.Lock()
        self.setFormatter(logging.Formatter(_FORMAT, _DATE_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:  # pragma: no cover - formatter fallback
            line = record.getMessage()
        with self._lock:
            self._entries.append(line)

    def lines(self) -> list[str]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_ring = _RingHandler()
_file_handler: logging.Handler | None = None
_stderr_handler: logging.Handler | None = None
_active_log_path: pathlib.Path | None = None
_enabled = False
_header_logged = False


def _root_logger() -> logging.Logger:
    logger = logging.getLogger("cutline")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    if _ring not in logger.handlers:
        logger.addHandler(_ring)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under ``cutline`` with the ring handler attached."""
    _root_logger()
    if name == "cutline" or name.startswith("cutline."):
        return logging.getLogger(name)
    return logging.getLogger(f"cutline.{name}")


def _marker_candidates() -> tuple[pathlib.Path, ...]:
    package_root = pathlib.Path(__file__).resolve().parent.parent
    candidates = [package_root / "debug-build.json"]
    appdir = os.environ.get("APPDIR")
    if appdir:
        candidates.append(pathlib.Path(appdir) / "usr/share/doc/cutline/debug-build.json")
    try:
        exe_parent = pathlib.Path(sys.executable).resolve().parent
        candidates.append(exe_parent / "debug-build.json")
        candidates.append(exe_parent.parent / "share/doc/cutline/debug-build.json")
    except OSError:
        pass
    return tuple(candidates)


def is_debug_build() -> bool:
    """True when running from a packaged debug build."""
    if os.environ.get("CUTLINE_DEBUG_BUILD", "").strip().lower() in _TRUTHY:
        return True
    for marker in _marker_candidates():
        try:
            if marker.is_file():
                data = json.loads(marker.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("debug"):
                    return True
        except (OSError, ValueError):
            continue
    return False


def env_debug_requested() -> bool:
    return (
        os.environ.get("CUTLINE_DEBUG", "").strip().lower() in _TRUTHY
        or bool(os.environ.get("CUTLINE_LOG_FILE", "").strip())
        or is_debug_build()
    )


def default_log_path() -> pathlib.Path:
    override = os.environ.get("CUTLINE_LOG_FILE", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    return config.CONFIG_DIR / "logs" / "cutline-debug.log"


def enabled() -> bool:
    return _enabled


def log_path() -> pathlib.Path | None:
    return _active_log_path


def preview_bytes(data: bytes | bytearray, limit: int = 160) -> str:
    """Short, ASCII-safe preview of wire bytes for transport logs."""
    raw = bytes(data)
    if len(raw) <= limit:
        return f"{len(raw)}B {raw!r}"
    head = raw[:limit]
    return f"{len(raw)}B {head!r} ... (+{len(raw) - limit} bytes)"


def _sanitize_usbprint_path(path: str) -> str:
    """Keep VID/PID and interface GUID, redact device serial segments."""
    return _USBPRINT_SERIAL.sub(r"\1#<redacted>#", path)


def configure(*, debug: bool = False, log_file: str | os.PathLike | None = None,
              to_stderr: bool = False) -> pathlib.Path | None:
    """Attach file/stderr logging when requested or in a debug build."""
    global _file_handler, _stderr_handler, _active_log_path, _enabled, _header_logged
    with _LOCK:
        logger = _root_logger()
        want_debug = bool(debug or log_file or env_debug_requested())
        if not want_debug:
            return _active_log_path

        target = pathlib.Path(log_file).expanduser() if log_file else default_log_path()
        if _file_handler is None or _active_log_path != target:
            if _file_handler is not None:
                logger.removeHandler(_file_handler)
                try:
                    _file_handler.close()
                except OSError:
                    pass
                _file_handler = None
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                handler = RotatingFileHandler(
                    target, maxBytes=_LOG_MAX_BYTES, backupCount=_LOG_BACKUPS,
                    encoding="utf-8",
                )
                handler.setLevel(logging.DEBUG)
                handler.setFormatter(logging.Formatter(_FORMAT, _DATE_FORMAT))
                logger.addHandler(handler)
                _file_handler = handler
                _active_log_path = target
            except OSError as exc:
                logger.warning("Could not open debug log file %s: %s", target, exc)

        if to_stderr and _stderr_handler is None:
            stream = logging.StreamHandler(sys.stderr)
            stream.setLevel(logging.DEBUG)
            stream.setFormatter(logging.Formatter(_FORMAT, _DATE_FORMAT))
            logger.addHandler(stream)
            _stderr_handler = stream

        _enabled = True
        if not _header_logged:
            _header_logged = True
            logger.info(
                "Cutline %s (%s build) started on %s, Python %s",
                __version__,
                "debug" if is_debug_build() else "standard",
                platform.platform(),
                platform.python_version(),
            )
            if _active_log_path is not None:
                logger.info("Debug log file: %s", _active_log_path)
        return _active_log_path


def close_handlers() -> None:
    """Flush and close any open file/stderr debug handlers (mainly for tests)."""
    global _file_handler, _stderr_handler, _active_log_path, _enabled, _header_logged
    with _LOCK:
        logger = _root_logger()
        for handler in (_file_handler, _stderr_handler):
            if handler is not None:
                logger.removeHandler(handler)
                try:
                    handler.flush()
                    handler.close()
                except OSError:
                    pass
        _file_handler = None
        _stderr_handler = None
        _active_log_path = None
        _enabled = False
        _header_logged = False


def clear_buffer() -> None:
    _ring.clear()


def recent_lines() -> list[str]:
    return _ring.lines()


def _usb_snapshot() -> list[str]:
    from . import transport

    lines: list[str] = []
    libusb_env = os.environ.get("CUTLINE_LIBUSB")
    if libusb_env:
        exists = pathlib.Path(libusb_env).is_file()
        lines.append(f"CUTLINE_LIBUSB: {pathlib.Path(libusb_env).name} (exists={exists})")
    try:
        import usb.core  # noqa: F401
        backends = [name for name, _ in transport._usb_backends()]
        lines.append("pyusb: available (backends=" + ", ".join(backends) + ")")
    except ImportError as exc:
        lines.append(f"pyusb: unavailable ({exc})")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"pyusb: error ({type(exc).__name__}: {exc})")

    try:
        endpoints = transport.usb_endpoints(include_unknown=True)
    except Exception as exc:  # noqa: BLE001
        lines.append(f"USB discovery error: {type(exc).__name__}: {exc}")
        endpoints = []

    if endpoints:
        for model, how, endpoint in endpoints:
            if isinstance(model, tuple):
                label = f"Unknown {model[0]:04x}:{model[1]:04x}"
            else:
                label = f"{model.name} ({model.usb_id})"
            shown = _sanitize_usbprint_path(endpoint) if isinstance(endpoint, str) else endpoint
            lines.append(f"USB device: {label} · {how} · endpoint={shown}")
    else:
        lines.append("USB devices: none detected")

    if sys.platform.startswith("linux"):
        nodes = []
        for i in range(4):
            node = pathlib.Path(f"/dev/usb/lp{i}")
            if node.exists():
                readable = os.access(node, os.R_OK)
                writable = os.access(node, os.W_OK)
                nodes.append(f"{node} (r={readable}, w={writable})")
        lines.append("usblp nodes: " + (", ".join(nodes) if nodes else "none"))
    elif sys.platform == "win32":
        try:
            usbprint = transport._windows_usbprint_devices(include_unknown=True)
        except Exception as exc:  # noqa: BLE001
            lines.append(f"Windows usbprint error: {type(exc).__name__}: {exc}")
            usbprint = []
        if usbprint:
            for model, path in usbprint:
                label = f"Unknown {model[0]:04x}:{model[1]:04x}" if isinstance(model, tuple) else model.name
                lines.append(f"Windows usbprint: {label} · {_sanitize_usbprint_path(path)}")
        else:
            lines.append("Windows usbprint: none detected")
    return lines


def _bluetooth_snapshot() -> list[str]:
    lines = [
        f"RFCOMM sockets: {'available' if hasattr(socket, 'AF_BLUETOOTH') and hasattr(socket, 'BTPROTO_RFCOMM') else 'unavailable'}"
    ]
    try:
        import bleak
        version = getattr(bleak, "__version__", "unknown")
        lines.append(f"bleak: available ({version})")
    except ImportError:
        lines.append("bleak: unavailable")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"bleak: error ({type(exc).__name__}: {exc})")
    return lines


def format_report(*, extra: dict[str, str] | None = None) -> str:
    """Build a plain-text troubleshooting snapshot including recent debug logs."""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    sections = [
        "Cutline Debug Report",
        "=" * 60,
        f"Timestamp:   {now}",
        f"Version:     {__version__}",
        f"Build mode:  {'debug' if is_debug_build() else 'standard'}",
        f"Debug file:  {_active_log_path or 'inactive (in-memory capture only)'}",
        f"Platform:    {platform.platform()} ({sys.platform})",
        f"Python:      {platform.python_version()}",
    ]
    if extra:
        sections.append("")
        sections.append("Session")
        sections.append("-" * 60)
        for key, value in extra.items():
            if value:
                sections.append(f"{key}: {value}")

    sections.append("")
    sections.append("USB")
    sections.append("-" * 60)
    sections.extend(_usb_snapshot())

    sections.append("")
    sections.append("Bluetooth")
    sections.append("-" * 60)
    sections.extend(_bluetooth_snapshot())

    sections.append("")
    sections.append("Recent Log Events")
    sections.append("-" * 60)
    buffered = recent_lines()
    if buffered:
        sections.extend(buffered)
    else:
        sections.append("(no log events recorded yet)")

    return "\n".join(sections) + "\n"


def save_report(path: str | os.PathLike | None = None, *,
                extra: dict[str, str] | None = None) -> pathlib.Path:
    """Write a complete troubleshooting report atomically and return its path."""
    target = (
        pathlib.Path(path).expanduser()
        if path is not None
        else config.CONFIG_DIR / "logs" / "cutline-debug-report.txt"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    text = format_report(extra=extra)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, suffix=".tmp", delete=False,
        ) as stream:
            tmp = pathlib.Path(stream.name)
            stream.write(text)
        tmp.replace(target)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return target
