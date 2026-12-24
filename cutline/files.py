"""Saving files so that a failed save leaves the old file in place, and the
errors that reading a damaged one can raise."""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import tempfile
import zipfile
import zlib

# Read once at import: os.umask can only be read by setting it.
_UMASK = os.umask(0)
os.umask(_UMASK)


def _archive_errors():
    # RuntimeError covers encrypted members and unknown compression methods.
    errors = [zipfile.BadZipFile, RuntimeError, EOFError, zlib.error]
    try:
        from lzma import LZMAError
        errors.append(LZMAError)
    except ImportError:
        pass
    try:
        from compression.zstd import ZstdError   # Python 3.14
        errors.append(ZstdError)
    except ImportError:
        pass
    return tuple(errors)


# What zipfile raises for a damaged or unsupported archive, beyond OSError and ValueError.
ARCHIVE_ERRORS = _archive_errors()


def parse_json(text: str | bytes):
    """json.loads for a file from anywhere: every refusal is a ValueError."""
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("The JSON data is nested too deeply.") from None


@contextlib.contextmanager
def replacing(path, *, private: bool = False):
    """Yield a temporary path beside *path*. When the block finishes without
    an error, the temporary file is moved over *path*; otherwise it is removed.

    The new file gets the usual permissions for the user's umask, or owner
    read and write only when *private* is true."""
    # Through a link, so the file it names is replaced and the link stays.
    path = pathlib.Path(os.path.realpath(path))
    # Part of the name only: a name near the 255-byte limit has no room for more.
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name[:40]}.", suffix=".tmp")
    os.close(handle)
    temporary = pathlib.Path(name)
    try:
        yield temporary
        if not private:
            os.chmod(temporary, 0o666 & ~_UMASK)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write(path, data: str | bytes, *, private: bool = False) -> pathlib.Path:
    """Write *data* (text as UTF-8) to *path* through `replacing`."""
    path = pathlib.Path(path)
    with replacing(path, private=private) as temporary:
        if isinstance(data, str):
            temporary.write_text(data, encoding="utf-8")
        else:
            temporary.write_bytes(data)
    return path
