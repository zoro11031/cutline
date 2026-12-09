"""Saving files so that a failed save leaves the old file in place."""

from __future__ import annotations

import contextlib
import os
import pathlib
import tempfile

# Read once at import: os.umask can only be read by setting it.
_UMASK = os.umask(0)
os.umask(_UMASK)


@contextlib.contextmanager
def replacing(path, *, private: bool = False):
    """Yield a temporary path beside *path*. When the block finishes without
    an error, the temporary file is moved over *path*; otherwise it is removed.

    The new file gets the usual permissions for the user's umask, or owner
    read and write only when *private* is true."""
    path = pathlib.Path(path)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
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
