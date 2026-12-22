"""Tests for `cutline tile` CLI subcommand."""

from __future__ import annotations

import contextlib
import io
import pathlib
import tempfile
import unittest
import xml.etree.ElementTree as ET

from cutline import cli

_SVG_NS = "{http://www.w3.org/2000/svg}"


def _write_rect_svg(path: pathlib.Path, x: float, y: float, w: float, h: float) -> pathlib.Path:
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
        f'width="{x + w + 10:g}mm" height="{y + h + 10:g}mm" '
        f'viewBox="0 0 {x + w + 10:g} {y + h + 10:g}">\n'
        f'  <rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" '
        f'fill="none" stroke="#ff0000" stroke-width="0.2"/>\n'
        "</svg>\n"
    )
    path.write_text(svg, encoding="utf-8")
    return path


def _groups_by_id(svg_path: pathlib.Path) -> dict[str, ET.Element]:
    root = ET.parse(svg_path).getroot()
    return {
        elem.attrib["id"]: elem
        for elem in root.iter(f"{_SVG_NS}g")
        if "id" in elem.attrib
    }


def _run_cli(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    old_console = cli._console
    cli._console = None
    try:
        with contextlib.redirect_stderr(buf):
            code = cli.main(argv)
    finally:
        cli._console = old_console
    return code, buf.getvalue()


class TestTileCli(unittest.TestCase):
    def test_multi_tile_split_writes_svgs_and_reports_grid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            design = _write_rect_svg(tmp_path / "poster.svg", 10.0, 10.0, 180.0, 180.0)
            out_dir = tmp_path / "tiles"

            code, stderr = _run_cli([
                "tile",
                str(design),
                str(out_dir),
                "--tile-width",
                "100",
                "--tile-height",
                "100",
            ])

            self.assertEqual(code, 0)
            written = sorted(p.name for p in out_dir.glob("*.svg"))
            self.assertEqual(written, ["tile-01.svg", "tile-02.svg", "tile-03.svg", "tile-04.svg"])
            self.assertIn("4 tile(s)", stderr)
            self.assertIn("2 x 2 grid", stderr)
            self.assertIn(str(out_dir), stderr)

    def test_overlap_and_marks_stay_separate_from_cut_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            design = _write_rect_svg(tmp_path / "wide.svg", 0.0, 20.0, 190.0, 60.0)
            out_dir = tmp_path / "out"

            code, _ = _run_cli([
                "tile",
                str(design),
                str(out_dir),
                "--tile-width",
                "100",
                "--tile-height",
                "100",
                "--overlap",
                "10",
                "--mark-arm",
                "5",
            ])

            self.assertEqual(code, 0)
            written = sorted(p.name for p in out_dir.glob("*.svg"))
            self.assertEqual(written, ["tile-01.svg", "tile-02.svg"])

            g1 = _groups_by_id(out_dir / "tile-01.svg")
            self.assertIn("cut", g1)
            self.assertIn("registration-marks-DO-NOT-CUT", g1)
            self.assertNotIn("guides-DO-NOT-CUT", g1)
            self.assertEqual(len(g1["registration-marks-DO-NOT-CUT"].findall(f"{_SVG_NS}path")), 3)
            self.assertGreaterEqual(len(g1["cut"].findall(f"{_SVG_NS}path")), 1)

            g2 = _groups_by_id(out_dir / "tile-02.svg")
            self.assertIn("cut", g2)
            self.assertIn("registration-marks-DO-NOT-CUT", g2)
            self.assertIn("guides-DO-NOT-CUT", g2)
            self.assertEqual(len(g2["registration-marks-DO-NOT-CUT"].findall(f"{_SVG_NS}path")), 3)
            self.assertEqual(len(g2["guides-DO-NOT-CUT"].findall(f"{_SVG_NS}path")), 2)
            self.assertGreaterEqual(len(g2["cut"].findall(f"{_SVG_NS}path")), 1)

            # Cut paths must not appear in marks or guides, and vice versa.
            cut_ds = {p.attrib["d"] for p in g2["cut"].findall(f"{_SVG_NS}path")}
            mark_ds = {
                p.attrib["d"]
                for p in g2["registration-marks-DO-NOT-CUT"].findall(f"{_SVG_NS}path")
            }
            guide_ds = {
                p.attrib["d"] for p in g2["guides-DO-NOT-CUT"].findall(f"{_SVG_NS}path")
            }
            self.assertTrue(cut_ds.isdisjoint(mark_ds))
            self.assertTrue(cut_ds.isdisjoint(guide_ds))

    def test_invalid_dimensions_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            design = _write_rect_svg(tmp_path / "box.svg", 0.0, 0.0, 50.0, 50.0)
            out_dir = tmp_path / "out"

            bad_cases = [
                (["--tile-width", "0", "--tile-height", "100"], "positive"),
                (["--tile-width", "100", "--tile-height", "-5"], "positive"),
                (["--tile-width", "100", "--tile-height", "100", "--overlap", "-1"], "overlap_mm"),
                (["--tile-width", "100", "--tile-height", "80", "--overlap", "80"], "overlap_mm"),
                (["--tile-width", "100", "--tile-height", "100", "--mark-arm", "-2"], "mark_arm_mm"),
            ]
            for flags, expected_msg in bad_cases:
                with self.subTest(flags=flags):
                    buf = io.StringIO()
                    old_console = cli._console
                    cli._console = None
                    try:
                        with contextlib.redirect_stderr(buf):
                            with self.assertRaises(SystemExit) as ctx:
                                cli.main(["tile", str(design), str(out_dir), *flags])
                    finally:
                        cli._console = old_console
                    self.assertEqual(ctx.exception.code, 1)
                    self.assertIn(expected_msg, buf.getvalue())


if __name__ == "__main__":
    unittest.main()
