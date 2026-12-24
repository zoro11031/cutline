"""Optional C-ABI loader for the `cutline_core` Rust native library."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import NoReturn

ABI_VERSION = 6

# Status codes of the raster, sheet, PixScan and trace entry points. The other
# modules number their codes differently; each caller keeps its own table.
NEGATIVE_STATUS_MESSAGES = {
    -1: "the input was invalid",
    -2: "a size or count overflowed",
    -3: "the input exceeds a size limit",
    -4: "the native library hit an internal error",
}

_UNSET = object()
_cached_lib: ctypes.CDLL | None | object = _UNSET


def _candidate_filenames() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("libcutline_core.dylib",)
    if sys.platform in ("win32", "cygwin"):
        return ("cutline_core.dll", "libcutline_core.dll")
    return ("libcutline_core.so",)


def _candidate_paths() -> list[Path]:
    pkg_dir = Path(__file__).resolve().parent
    release_dir = pkg_dir.parent / "rust" / "cutline_core" / "target" / "release"
    paths: list[Path] = []
    for name in _candidate_filenames():
        paths.append(pkg_dir / name)
        paths.append(release_dir / name)
    return paths


def _try_load(path: Path) -> ctypes.CDLL | None:
    if not path.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(path))
        abi_fn = lib.cutline_core_abi_version
        abi_fn.argtypes = []
        abi_fn.restype = ctypes.c_uint32
        if int(abi_fn()) != ABI_VERSION:
            return None
        free_fn = lib.cutline_core_free_buffer
        free_fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        free_fn.restype = None
        return lib
    except (OSError, AttributeError):
        return None


MISSING_MESSAGE = ("The cutline_core library is missing or does not match this version of Cutline. "
                   "In a source checkout, build it with tools/build-native.sh.")


class NativeMissing(RuntimeError):
    """The required `cutline_core` library could not be loaded."""


def _find() -> ctypes.CDLL | None:
    global _cached_lib
    if _cached_lib is not _UNSET:
        return _cached_lib  # type: ignore[return-value]

    for path in _candidate_paths():
        lib = _try_load(path)
        if lib is not None:
            _cached_lib = lib
            return lib

    _cached_lib = None
    return None


def require() -> ctypes.CDLL:
    """Return the loaded `cutline_core` CDLL handle, or raise NativeMissing."""
    lib = _find()
    if lib is None:
        raise NativeMissing(MISSING_MESSAGE)
    return lib


def load() -> ctypes.CDLL | None:
    """Return the `cutline_core` handle, or None if it is unavailable.

    Only stream verification still has a Python path; CUTLINE_DISABLE_NATIVE=1
    selects it. Everything else calls require().
    """
    if os.environ.get("CUTLINE_DISABLE_NATIVE", "").strip().lower() in ("1", "true", "yes"):
        return None
    return _find()


def raise_status(what: str, status: int, messages: dict[int, str]) -> NoReturn:
    """Raise ValueError for a failed native call.

    `what` names the operation, `messages` maps the entry point's status codes
    to a short description.
    """
    detail = messages.get(status, "the native library returned an unknown status")
    raise ValueError(f"{what} failed: {detail} (status {status}).")


def available() -> bool:
    """Return True if the compatible native library is loaded."""
    return load() is not None
