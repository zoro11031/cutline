"""Inputs for the encoder and perforation golden fixtures.

`python3 -m tests.golden_encode_cases` rewrites tests/fixtures/golden/encode/
from the current code. The fixtures were first generated while the Python
encoder and splitter still existed, and both paths agreed byte for byte.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cutline import editor_model as em, graphtec, importer, job, perforation
from cutline.template import CutPath

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "encode"
HEX_LIMIT = 4000   # hand-built streams up to this many bytes are stored whole


def _square_import(width_mm: float, height_mm: float) -> importer.Imported:
    path = CutPath(((40.0, 40.0), (100.0, 40.0), (100.0, 100.0), (40.0, 100.0), (40.0, 40.0)), closed=True)
    return importer.Imported(paths=(path,), width_mm=width_mm, height_mm=height_mm,
                             source="synthetic-model-test.svg", scale_note="explicit mm",
                             page_size_mm=(width_mm, height_mm))


def _cut_job(settings, **kwargs):
    dev = graphtec.device_by_name("Silhouette Cameo 4")
    base = dict(origin_mm=(10.0, 10.0), offset_mm=(0.2, -0.1), reg_width_mm=259.4, reg_length_mm=195.9,
                registration=True)
    base.update(kwargs)
    return graphtec.CutJob(dev, settings, **base)


def _sq(x, y, size=30.0):
    return CutPath(((x, y), (x + size, y), (x + size, y + size), (x, y + size)), closed=True)


def _direct_streams():
    """Streams from CutJob._path_stream and plan_matrix on hand-built paths."""
    out = {}
    ties = [
        CutPath(((10.0, 10.0), (10.025, 10.075), (10.125, 10.175), (9.975, 9.925), (5.0, -2.375)), closed=False),
        CutPath(((20.0, 20.0), (50.333, 20.0), (50.333, 45.667), (20.0, 45.667)), closed=True),
    ]
    plain = graphtec.CutSettings(force=20, speed=5, passes=1, software_overcut=False)
    out["rounding_ties_offset"] = _cut_job(plain, offset_mm=(0.125, -0.075))._path_stream(ties)
    out["no_registration"] = _cut_job(plain, registration=False)._path_stream(ties)
    out["software_overcut"] = _cut_job(graphtec.CutSettings(software_overcut=True))._path_stream(ties)
    out["line_overcut"] = _cut_job(graphtec.CutSettings(overcut_mm=0.5, software_overcut=False))._path_stream(ties)
    out["three_passes"] = _cut_job(graphtec.CutSettings(passes=3))._path_stream([_sq(15, 15)])
    out["alternate_direction"] = _cut_job(
        graphtec.CutSettings(passes=2, alternate_direction=True))._path_stream([_sq(15, 15), _sq(55, 15)])
    out["lift_head_sharpen"] = _cut_job(
        graphtec.CutSettings(lift_head=True, sharpen_corners=True))._path_stream(ties)
    out["empty"] = _cut_job(plain)._path_stream([])
    s1 = graphtec.CutSettings(force=15, speed=5, passes=1)
    s2 = graphtec.CutSettings(force=25, speed=4, passes=2, holder=2)
    p1, p2 = [_sq(15, 15)], [_sq(55, 15)]
    steps = _cut_job(s1).plan_matrix([(s1, p1), (s2, p2)], pause_after=(0,))
    out["plan_matrix_two_holders"] = b"".join(
        s.data for s in steps if s.kind == "write" and isinstance(s.data, bytes))
    for style, pat in perforation.PATTERNS.items():
        dashes = tuple(d for p in (_sq(15, 15), CutPath(((20.0, 80.0), (70.0, 90.0)), False))
                       for d in perforation.perforate(p, pat))
        out[f"perforated_stream_{style}"] = _cut_job(plain)._path_stream(dashes)
    return out


def _job_streams():
    out = {}
    variants = {
        "default_card": {},
        "unregistered": {"registration": False},
        "no_auto_search": {"auto_search": False},
        "cameo5_alpha_four": {"cutter": "Silhouette Cameo 5 Alpha", "pattern": "four"},
        "cameo2": {"cutter": "Silhouette Cameo 2"},
        "return_to_start_two_passes": {"cutter": "Silhouette Cameo 4", "end_position": "start", "passes": 2},
        "calibration_offset": {"offset_mm": (0.35, -0.45)},
        "cut_start_offset": {"registration": False, "start_offset_mm": (3, 5), "offset_mm": (0.35, -0.45)},
        "scan_start_offset": {"scan_offset_mm": (3, -2)},
        "holder2": {"cutter": "Silhouette Cameo 4", "blade_options": {"holder": 2}, "depth": None},
        "overcut": {"blade_options": {"overcut_mm": 0.4}},
        "imported_shape": {"imported": _square_import(180.0, 250.0), "use_document_page": True},
    }
    for name, kwargs in variants.items():
        out[f"job_{name}"] = job.build(**kwargs).stream
    for device in graphtec.DEVICES:
        narrow = device.width_mm < 210.0
        kwargs = ({"imported": _square_import(180.0, 250.0), "use_document_page": True} if narrow
                  else {"sheet": "Letter", "portrait": device.width_mm < 279.0})
        for label, extra in (("registered", {}), ("unregistered", {"registration": False}),
                             ("return_start", {"end_position": "start"})):
            out[f"model_{device.name}_{label}"] = job.build(
                cutter=device.name, force=min(20, device.max_pressure), speed=min(5, device.max_speed),
                depth=None, **extra, **kwargs).stream
    return out


def stream_cases() -> dict[str, bytes]:
    return {**_direct_streams(), **_job_streams()}


def perforation_shapes() -> list[CutPath]:
    return [
        CutPath(((0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)), True, label="sq30", layer=("L1",)),
        CutPath(((0.0, 0.0), (31.0, 0.0), (31.0, 31.0), (0.0, 31.0)), True, label="sq31", layer=("L1",)),
        CutPath(((0.0, 0.0), (19.0, 0.0)), False, label="line"),
        CutPath(((1.25, 2.5), (17.8, 11.4), (29.3, 4.1), (42.7, 19.9)), False, label="diag"),
        CutPath(((0.0, 0.0), (5.0 + perforation.MIN_DASH_MM / 2, 0.0)), False),
        CutPath((), False),
        CutPath(((3.0, 4.0),), False),
        CutPath(((3.0, 4.0),), True),
        *em.Shape("Ellipse", 60, 10, 30, 20, line_style="dash-dot").paths(),
    ]


EXTRA_PATTERNS = ((0.7, 0.3), (2.5, 2.5, 1.0, 0.5), (10.0, 0.5))


def perforation_cases() -> dict[str, list]:
    out = {}
    patterns = {**perforation.PATTERNS, **{f"extra{i}": p for i, p in enumerate(EXTRA_PATTERNS)}}
    for style, pat in patterns.items():
        for idx, path in enumerate(perforation_shapes()):
            out[f"{style}/{idx}"] = [[list(pt) for pt in d.points] for d in perforation.perforate(path, pat)]
    return out


def write() -> None:
    GOLDEN.mkdir(parents=True, exist_ok=True)
    streams = {}
    for name, data in stream_cases().items():
        entry = {"length": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if len(data) <= HEX_LIMIT and not name.startswith(("job_", "model_")):
            entry["hex"] = data.hex()
        streams[name] = entry
    (GOLDEN / "streams.json").write_text(json.dumps(streams, indent=0, sort_keys=True) + "\n")
    (GOLDEN / "perforation.json").write_text(json.dumps(perforation_cases(), separators=(",", ":"), sort_keys=True) + "\n")


if __name__ == "__main__":
    write()
