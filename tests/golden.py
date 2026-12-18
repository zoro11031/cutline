"""Golden fixtures for the native kernels.

Each fixture is a JSON object of named results under tests/fixtures/golden/.
Large rasters are stored as the SHA-256 of their bytes. To rewrite a fixture
after an intended change, run the test with CUTLINE_REGEN_GOLDEN=1 and review
the diff.
"""

import hashlib
import json
import os
import pathlib

ROOT = pathlib.Path(__file__).parent / "fixtures" / "golden"
_cache: dict[pathlib.Path, dict] = {}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plain(value):
    """The value as JSON would store it: tuples become lists."""
    return json.loads(json.dumps(value))


def check(case, group: str, key: str, value, *, places: int | None = None) -> None:
    """Assert that `value` equals the stored result `key` of fixture `group`.

    Floats are compared exactly unless `places` is given.
    """
    path = ROOT / f"{group}.json"
    value = plain(value)
    if os.environ.get("CUTLINE_REGEN_GOLDEN") == "1":
        data = _cache.setdefault(path, json.loads(path.read_text()) if path.exists() else {})
        data[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
        return
    data = _cache.setdefault(path, json.loads(path.read_text()))
    case.assertIn(key, data, f"{group}.json has no result {key!r}")
    want = data[key]
    if places is None:
        case.assertEqual(value, want, key)
    else:
        _near(case, value, want, places, key)


def _near(case, got, want, places, key):
    if isinstance(want, list):
        case.assertIsInstance(got, list, key)
        case.assertEqual(len(got), len(want), key)
        for a, b in zip(got, want):
            _near(case, a, b, places, key)
    elif isinstance(want, float):
        case.assertAlmostEqual(got, want, places=places, msg=key)
    else:
        case.assertEqual(got, want, key)
