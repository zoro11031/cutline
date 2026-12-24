"""One place that turns a set of choices into a checked, ready-to-cut job.

Both front ends go through here, so the terminal and desktop windows cannot
drift apart on what a given set of options means.

The ordering is deliberate:

1. lay out the grid,
2. place the marks, and check nothing collides with them,
3. build the cut paths,
4. build the byte stream,
5. decode the stream and measure it back,

and only then is anything allowed near the cutter.  `Job.blocked` is the one
thing a caller has to look at: if it is non-empty, refuse.
"""

from __future__ import annotations

import dataclasses
import pathlib
import math

from . import actions, config, emboss, geometry, graphtec, layout_presets, matrix_copy, nest_job, presets, regmarks, template, toolpath, verify


@dataclasses.dataclass
class Job:
    grid: geometry.Grid
    marks: regmarks.Marks
    paths: tuple
    settings: graphtec.CutSettings
    device: graphtec.Device
    preset: presets.Preset
    mode: str
    stream: bytes
    rows: list
    ok: bool
    collisions: list[str]
    off_sheet: list[str]
    warnings: list[str]
    # Probes the verifier failed to catch. Non-empty means the check table
    # cannot be trusted, whatever it reported.
    liveness_failures: list[str] = dataclasses.field(default_factory=list)
    skip: tuple[int, ...] = ()
    # The standing blade-vs-sensor correction this job was built with.
    offset_mm: tuple[float, float] = (0.0, 0.0)
    # Cards to cover with a sticky note for the scan: those crowding the
    # bottom-left mark. The Card Maker guide covers that card only, and in
    # use it is the one that matters; cards near the other marks scan fine
    # almost every time. Not blocking.
    mask_hints: list[dict] = dataclasses.field(default_factory=list)
    # Every card close to any mark, from regmarks.mask_hints. Shown only when
    # a scan fails, as a place to look.
    near_marks: list[dict] = dataclasses.field(default_factory=list)
    # Preserve the exact write/read plan whose writes were verified. Front
    # ends must not reconstruct a different plan from current widget state.
    steps: tuple = ()
    registration: bool = True
    auto_search: bool = True
    # How far the operator moved the start of the mark scan: (right, down) in mm.
    scan_offset_mm: tuple[float, float] = (0.0, 0.0)
    # How far a cut without a mark scan was moved: (right, down) in mm, from Cut start offset and
    # Minimum start height. Separate from the blade calibration in offset_mm.
    start_shift_mm: tuple[float, float] = (0.0, 0.0)
    # The two it came from. The offset says where the sheet lies; the rest of the move is the minimum's.
    start_offset_mm: tuple[float, float] = (0.0, 0.0)
    min_start_y_mm: float = 0.0
    mat: str = "auto"
    end_position: str = "below"
    end_feed_mm: float = 0.0
    send_mode: str = "simple"
    action_groups: tuple[actions.CutGroup, ...] = ()
    # Matrix Copy's rows and columns. The paths above already hold every copy.
    copies: matrix_copy.Layout | None = None
    # Nest Job's layout. The paths above are already where it puts them.
    nest: nest_job.Layout | None = None

    # ---- reporting ---------------------------------------------------
    @property
    def preview_offset_mm(self) -> tuple[float, float]:
        """Where to draw the design paths. Decoded Tool Path moves already include both shifts."""
        return (self.offset_mm[0] + self.start_shift_mm[0], self.offset_mm[1] + self.start_shift_mm[1])

    @property
    def blocked(self) -> list[str]:
        """Everything that must stop this job being sent."""
        out = [f"verification is not trustworthy - {m}"
               for m in self.liveness_failures]
        out += list(self.collisions) + list(self.off_sheet)
        out += [f"{r.label}: wanted {r.want}, got {r.got}"
                for r in self.rows if not r.ok]
        return out

    @property
    def cut_length_mm(self) -> float:
        if not self.action_groups and not self.settings.custom_toolpath:
            return template.total_length_mm(self.paths) * self.settings.passes
        origin = self.marks.origin_mm if self.registration else (0.0, 0.0)
        start = tuple(axis - offset for axis, offset in zip(origin, self.offset_mm))
        groups = ([(group.settings, group.paths) for group in self.action_groups]
                  if self.action_groups else [(self.settings, self.paths)])
        return sum(math.dist(a, b) for settings, paths in groups
                   for _, points in toolpath.schedule(paths, settings, start)
                   for a, b in zip(points, points[1:]))

    def registration_steps(self) -> tuple:
        """Use the verified plan, stopping at the sensor's reply before paths."""
        for i, step in enumerate(self.steps):
            if step.kind == "expect" and step.expect == graphtec.RESP_REGMARK_OK:
                return self.steps[:i+1]
        return ()

    def registration_writes(self) -> tuple[str, ...]:
        """Display the USB/BLE command blocks that precede the scan reply."""
        return tuple(" ".join(part.decode("ascii") if all(32 <= byte < 127 for byte in part)
                              else part.hex(" ")
                              for part in step.data.split(graphtec.CMD_ETX) if part)
                     for step in self.registration_steps() if step.kind == "write")

    def cover_note(self) -> str:
        """What to cover for the scan, in the words both windows show."""
        if not self.mask_hints:
            return ""
        cards = [str(hint["index"] + 1) for hint in self.mask_hints]
        named = f"card {cards[0]}" if len(cards) == 1 else "cards " + " and ".join(cards)
        return f"Cover {named} with a sticky note during the scan (next to the bottom-left mark)."

    def registration_notes(self, report=None, near_marks=None) -> list[str]:
        """PDF and layout observations available after a hardware scan fails."""
        notes = []
        if report is not None:
            problems = report.problems(self.marks.sheet_w_mm, self.marks.sheet_h_mm)
            if problems:
                notes.append("PDF check: " + "\n".join(problems))
            else:
                names = ", ".join(mark.name for mark in report.found)
                notes.append(f"PDF check found all expected marks: {names}.")
        if near_marks is None:
            corners = {hint["mark"] for hint in self.near_marks}
            near_marks = [f"{corner} {'square' if corner == 'top-left' and self.marks.square else 'L'}"
                          for corner in sorted(corners)]
        if near_marks:
            notes.append("Check for nearby artwork at " + ", ".join(near_marks)
                         + " (mat view).")
        return notes

    def summary(self) -> list[tuple[str, str]]:
        mk = self.marks
        s = self.settings
        tool = [f"holder {s.holder}"]
        if self.device.cameo3_on:
            tool.append("Line Segment Overcut on" if s.lift_head or s.sharpen_corners else "Line Segment Overcut off")
            if s.sharpen_corners:
                tool.append(f"Point Overcut {s.corner_start_mm:g}/{s.corner_end_mm:g} mm")
        if self.device.detects_tools:
            tool.append("automatic acceleration" if s.acceleration is None
                        else f"acceleration {s.acceleration}")
        if s.track_enhancing:
            tool.append("Track Enhancing")
        if s.custom_toolpath:
            tool.extend((toolpath.PATH_ORDERS[s.path_order], toolpath.PASS_ORDERS[s.pass_order]))
            if s.interior_first or s.delicate_media:
                tool.append("interior contours first")
            if s.delicate_media:
                tool.append("delicate media path")
            if s.alternate_direction:
                tool.append("alternating direction")
            if s.overcut_mm:
                tool.append(f"{s.overcut_mm:g} mm overcut")

        weed_count = sum(toolpath.is_weed_path(path) for path in self.paths)
        blade_rows = [
            ("Preset", f"{self.preset.name} [{self.preset.origin}]"),
            ("Blade", f"force {self.settings.force}, speed "
                      f"{self.settings.speed}, {self.settings.passes} "
                      f"pass(es), blade {self.settings.blade_diameter_mm:g} mm"
                      + (f", depth {self.settings.depth}"
                         if self.settings.depth is not None else "")),
            ("Tool setup", ", ".join(tool)),
        ]
        if self.action_groups:
            blade_rows = [("Send by", actions.SEND_MODES[self.send_mode])]
            blade_rows.extend((f"{i + 1}. {group.key}", group.describe())
                              for i, group in enumerate(self.action_groups))
        return [
            ("Cutter", f"{self.device.name} "
                       f"({self.device.width_mm:g} mm cuttable)"),
            ("Sheet", f"{self.grid.sheet_w_mm:g} x {self.grid.sheet_h_mm:g} mm "
                      f"{self.grid.sheet_name} "
                      f"{'portrait' if self.grid.portrait else 'landscape'}"),
            ("Grid", self.grid.describe()),
            ("Source", "imported file" if self.grid.engine == "imported"
             else "generated layout"),
            *([("Nest Job", self.nest.describe())] if self.nest else []),
            *([("Matrix Copy", self.copies.describe())] if self.copies else []),
            ("Card", f"{self.grid.card.width_mm:g} x "
                     f"{self.grid.card.height_mm:g} mm, "
                     f"{self.grid.card.radius_mm:g} mm corners"),
            ("Marks", mk.describe()),
            ("Cutting mat", graphtec.MAT_OPTIONS[self.mat]),
            ("End position", graphtec.END_POSITIONS[self.end_position]
             + (f" +{self.end_feed_mm:g} mm" if self.end_feed_mm else "")),
            *([("Weed Settings", f"{weed_count} cut paths")] if weed_count else []),
            ("Origin shift", f"cut coordinates are measured from "
                             f"({mk.origin_mm[0]:g}, {mk.origin_mm[1]:g}) mm"
             if self.registration else "registration off; sheet coordinates"),
            *blade_rows,
            ("Cut mode", self.mode),
            ("Calibration", "none"
             if tuple(self.offset_mm) == (0.0, 0.0)
             else f"every cut shifted by {self.offset_mm[0]:+g}, "
                  f"{self.offset_mm[1]:+g} mm"),
            ("Paths", f"{len(self.paths)} path(s), "
                      f"{self.cut_length_mm / 1000:.2f} m of travel"
                      + (f", {len(self.skip)} slot(s) skipped"
                         if self.skip else "")),
            ("Stream", f"{len(self.stream):,} bytes"),
        ]


def unused_start_notes(start_offset_mm, min_start_y_mm) -> tuple[str, ...]:
    """A registered job ignores both start settings, including saved ones."""
    offset = config.start_offset() if start_offset_mm is None else start_offset_mm
    minimum = config.min_start_y() if min_start_y_mm is None else min_start_y_mm
    graphtec.start_shift_mm(0.0, offset, minimum)  # Validate explicit settings even when unused.
    if any(offset) or minimum:
        return ("Cut start offset and Minimum start height are not used: this cut is measured from its marks.",)
    return ()


_USE_PRESET_DEPTH = object()


def sheet_size_mm(*, imported=None, use_document_page=False, sheet=config.DEFAULT_SHEET, card=config.DEFAULT_CARD,
                  portrait=None, engine="scm", mark_inset_mm=None, mark_insets_mm=None, **_other):
    """(width, height) of the sheet `build` lays these same options out on."""
    if use_document_page and imported is not None and imported.page_size_mm:
        return tuple(imported.page_size_mm)
    if portrait is not None or engine == "centered":
        return geometry.sheet(sheet).size(bool(portrait))
    inset = max(mark_insets_mm) if mark_insets_mm else mark_inset_mm
    grid = geometry.scm_layout(sheet, card, None, config.DEFAULT_MARK_INSET_MM if inset is None else inset)
    return grid.sheet_w_mm, grid.sheet_h_mm


def build(sheet: str = config.DEFAULT_SHEET,
          card: str = config.DEFAULT_CARD,
          portrait: bool | None = None,
          engine: str = "scm",
          preset_name: str = config.DEFAULT_PRESET,
          cutter: str = presets.DEFAULT_CUTTER,
          mode: str = template.ROUNDED,
          radius_mm: float | None = None,
          mark_inset_mm: float | None = None,
          mark_length_mm: float | None = None,
          mark_thickness_mm: float | None = None,
          pattern: str = regmarks.THREE,
          mark_square_mm: float | None = None,
          mark_anchor: str | None = None,
          passes: int | None = None,
          force: int | None = None,
          speed: int | None = None,
          depth: int | None | object = _USE_PRESET_DEPTH,
          bleed_mm: float = 0.0,
          grid_settings: geometry.CenteredGridSettings | None = None,
          registration: bool = True,
          auto_search: bool = True,
          skip: tuple[int, ...] = (),
          offset_mm: tuple[float, float] | None = None,
          imported=None, blade_options=None, mat: str = "auto",
          end_position: str = "below", end_feed_mm: float = 0.0,
          weed_border_mm: float = 0.0, weed_lines: str = "none",
          send_mode: str = "simple", assignments: tuple[actions.Assignment, ...] = (),
          use_document_page: bool = False, holder_profiles=None, manual_depth: bool = False, *,
          mark_insets_mm: tuple[float, float, float, float] | None = None, holder_kerf=None,
          scan_offset_mm: tuple[float, float] | None = None,
          start_offset_mm: tuple[float, float] | None = None,
          min_start_y_mm: float | None = None,
          start_shift_mm: tuple[float, float] | None = None,
          copies: matrix_copy.Options | None = None,
          nest: nest_job.Options | None = None) -> Job:
    """Build and check a job.  Raises only on things that cannot be reported.

    `holder_kerf` maps a tool holder to the kerf (kerf.Setting) its cuts are compensated
    for: imported and Design paths only, never the generated card layout.

    `copies` repeats imported paths in rows and columns. Everything after it, `skip` and the
    checks included, sees each copy as paths of its own. `nest` packs them onto the sheet
    first, so copies repeat the nested layout."""
    device = graphtec.device_by_name(cutter)
    preset = presets.get(preset_name, cutter)
    requested = dataclasses.replace(preset.cut_settings(), **(blade_options or {}))
    if passes is not None:
        requested.passes = passes
    if force is not None:
        requested.force = force
    if speed is not None:
        requested.speed = speed
    if depth is not _USE_PRESET_DEPTH:
        requested.depth = depth
    if manual_depth and requested.holder == 1:
        requested.depth = None
    if requested.passes < 1:
        raise ValueError("Set at least one cutting pass.")
    # A negative bleed shrinks each card in the collision check, which then passes a cut through a mark.
    for label, value in (("bleed", bleed_mm), ("corner radius", radius_mm), ("mark inset", mark_inset_mm)):
        if value is not None and not (math.isfinite(value) and value >= 0):
            raise ValueError(f"Set the {label} to 0 mm or more.")
    # The square and the L anchor are new settings (2026-12-10); left unset
    # they are Card Maker's, so every earlier job builds exactly as before.
    shape = dict(square_mm=regmarks.SQUARE_MM if mark_square_mm is None else mark_square_mm,
                 anchor=regmarks.CENTER if mark_anchor is None else mark_anchor)
    if mark_insets_mm is not None:
        sides = tuple(mark_insets_mm)
        if len(sides) != 4 or not all(
                isinstance(side, (int, float)) and 0 <= side <= regmarks.MAX_INSET_MM for side in sides):
            raise ValueError(f"Set each separate inset from 0 to {regmarks.MAX_INSET_MM:g} mm.")
        # The layout clears the largest inset; the marks then sit at each side's own.
        mark_insets_mm, mark_inset_mm = (sides[0], sides[1], sides[2], sides[3]), max(sides)

    copied = nested = None
    if copies is not None or nest is not None:
        if imported is None:
            raise ValueError(f"{'Matrix Copy' if copies else 'Nest Job'} needs an opened cut file or a design.")
        sheet_mm = sheet_size_mm(
            imported=imported, use_document_page=use_document_page, sheet=sheet, card=card, portrait=portrait,
            engine=engine, mark_inset_mm=mark_inset_mm, mark_insets_mm=mark_insets_mm)
    if nest is not None:
        imported, nested = nest_job.nested(imported, nest, sheet_mm)
    if copies is not None:
        copied = matrix_copy.arrange(imported, copies, sheet_mm)
        imported = matrix_copy.apply(imported, copied)

    groups = ()
    kerf_notes = []
    if send_mode not in actions.SEND_MODES:
        raise ValueError(f"Unknown send mode {send_mode!r}.")
    if send_mode == "simple":
        if assignments:
            raise ValueError("Choose Line, Fill, or Layer to assign cut groups.")
    else:
        if imported is None or mode == template.CROSS:
            raise ValueError("Grouped Send requires imported or Design cut paths.")
        skipped = set(skip)
        candidates = tuple(path for index, path in enumerate(imported.paths) if index not in skipped)
        groups = actions.resolve(candidates, send_mode, assignments, preset, requested, device,
                                 holder_profiles, manual_depth=manual_depth)
        # Each group is cut by one holder, so it takes that holder's kerf.
        # A path left out of the job is still part of its object: its hole stays a hole.
        left_out = tuple(path for index, path in enumerate(imported.paths) if index in skipped)
        groups = tuple(dataclasses.replace(group, paths=_with_kerf(
            group.paths, holder_kerf, group.settings.holder, kerf_notes, left_out)[0]) for group in groups)
        imported = dataclasses.replace(imported, paths=tuple(path for group in groups for path in group.paths))
        skip = ()
    if send_mode == "simple" and imported is not None:
        moved, origins = _with_kerf(imported.paths, holder_kerf, requested.holder, kerf_notes)
        # A contour can come back as several: a skipped slot stays skipped, whatever it became.
        skip = tuple(index for index, origin in enumerate(origins) if origin in set(skip))
        imported = dataclasses.replace(imported, paths=moved)
    elif imported is None and any(setting.width_mm > 0 for setting in (holder_kerf or {}).values()):
        kerf_notes.append("Kerf is not applied to the card layout. Cards are cut at the card size.")

    # 1. the grid
    if use_document_page and imported is not None and imported.page_size_mm:
        width, height = imported.page_size_mm
        paper = geometry.match_sheet(imported.page_size_mm)
        sheet = paper[0] if paper else "Document Size"
        grid = geometry.Grid("imported", sheet, width <= height, width, height,
                             geometry.card(card), 0, 0, (), 0.0, 0.0)
        inset = config.DEFAULT_MARK_INSET_MM if mark_inset_mm is None else mark_inset_mm
        thickness = config.DEFAULT_MARK_THICKNESS_MM if mark_thickness_mm is None else mark_thickness_mm
        length = mark_length_mm
    elif engine == "centered":
        # A grid centered on the whole sheet, as card-printing tools draw it,
        # with the eight-up settings by default; `cutline print-settings`
        # lists them for typing into the software that prints the sheet.
        settings_pp = grid_settings or config.CARD_SHEET_8UP
        grid = geometry.centered_layout(
            sheet, portrait if portrait is not None else False, settings_pp)
        marks_cfg = config.CARD_SHEET_MARKS
        inset = (mark_inset_mm if mark_inset_mm is not None
                 else float(marks_cfg["regInset"]))
        # None means an automatic arm length.
        length = mark_length_mm
        thickness = (mark_thickness_mm if mark_thickness_mm is not None
                     else float(marks_cfg["regThickness"]))
        # Both layout engines use the same standard registration patterns.
    else:
        inset = (mark_inset_mm if mark_inset_mm is not None
                 else config.DEFAULT_MARK_INSET_MM)
        grid = geometry.scm_layout(sheet, card, portrait, inset)
        length = mark_length_mm
        thickness = (mark_thickness_mm if mark_thickness_mm is not None
                     else config.DEFAULT_MARK_THICKNESS_MM)

    # Stock landscape jobs and bare cut files share the printed paper preset.
    if (length is None and not grid.portrait and card == "standard"
            and inset == config.DEFAULT_MARK_INSET_MM and mark_insets_mm is None and grid_settings is None and pattern == regmarks.THREE):
        layout_preset = layout_presets.BUILTIN.get(f"mtg-cameo-{sheet.lower()}")
        if layout_preset is not None:
            length = layout_preset.arm_mm
    # So do stock borderless portrait ones: Card Maker prints the arm its
    # borderless template carries, not the quarter-millimeter search result.
    elif (length is None and engine == "scm" and grid.portrait and card == "standard"
            and inset == regmarks.BORDERLESS_INSET_MM and mark_insets_mm is None and pattern == regmarks.THREE):
        length = layout_presets.borderless_arm_mm(sheet)

    # 2. the marks
    sheet_note = ""
    if use_document_page and imported is not None:
        grid = _grid_from_paths(imported, grid)
    mk = regmarks.for_grid(grid, inset_mm=inset, length_mm=length,
                           thickness_mm=thickness, pattern=pattern, insets_mm=mark_insets_mm, **shape)
    if mark_insets_mm and (mk.reg_width_mm <= 0 or mk.reg_length_mm <= 0):
        raise ValueError("The separate insets leave no room between the marks on this page.")
    # A mark's corner zone is kept clear for the sensor. A job that does not scan the marks
    # has nothing to keep clear, so a shape there does not stop it.
    collisions = regmarks.collisions(grid, mk, bleed_mm=bleed_mm) if registration else []
    off = regmarks.off_sheet(grid, mk, marks=registration)

    # 3. the paths, minus any slot deliberately left empty
    #
    # An imported file replaces the generated grid entirely. Its paths get
    # a synthetic Grid built from their bounding boxes, so every existing
    # check - size, position, in-bounds, the liveness probes - applies to
    # imported geometry exactly as it does to a grid we laid out. The
    # alternative was a second, weaker verification path for imports, and
    # the import is the case where the geometry is least trusted.
    if imported is not None:
        if not use_document_page:
            grid = _grid_from_paths(imported, grid)
            mk = regmarks.for_grid(grid, inset_mm=inset, length_mm=length,
                                   thickness_mm=thickness, pattern=pattern, insets_mm=mark_insets_mm, **shape)
        inkscape_marks = imported.inkscape_marks if registration else None
        # Marks a file or a design printed itself (a StencilCraft print-and-cut
        # sheet, or a Design page with marks Send has no setting for) are where
        # the cutter must look, whatever Send's mark settings say.
        sheet_marks = imported.sheet_marks if registration and not inkscape_marks else None
        if sheet_marks is not None:
            asked = (pattern, mark_inset_mm, mark_length_mm, mark_thickness_mm, mark_square_mm, mark_anchor)
            mk = sheet_marks
            if any(want is not None and want != got for want, got in zip(asked, (
                    mk.pattern, mk.inset_mm, mk.length_mm, mk.thickness_mm, mk.square_mm, mk.anchor))):
                sheet_note = (f"Using marks from {pathlib.Path(imported.source).name or 'the file'} "
                              f"({mk.describe()}); job mark settings are ignored.")
        if inkscape_marks:
            mk = regmarks.marks(grid.sheet_w_mm, grid.sheet_h_mm,
                                inkscape_marks.inset_mm, inkscape_marks.length_mm,
                                pattern=inkscape_marks.pattern, window_mm=inkscape_marks.window_mm,
                                insets_mm=inkscape_marks.insets_mm)
            # The file's own stroke: the plugin prints thinner strokes than the SCM presets.
            thickness = inkscape_marks.thickness_mm
            mk = dataclasses.replace(mk, thickness_mm=thickness,
                                     ells=tuple(dataclasses.replace(ell, thickness=thickness)
                                                for ell in mk.ells))
        collisions = regmarks.collisions(grid, mk, bleed_mm=bleed_mm) if registration else []
        off = regmarks.off_sheet(grid, mk, marks=registration)
        off += imported_mode_errors(imported, mode)
        if registration:
            off += imported_page_errors(imported, grid)
            off += inkscape_registration_errors(imported, device)
            off += matrix_copy.registration_errors(copied)
            off += emboss.registration_errors(imported)
            off += nest_job.registration_errors(nested)
    skip = tuple(sorted({i for i in skip if 0 <= i < grid.count}))
    skipped = frozenset(skip)
    if radius_mm is not None and imported is None:
        grid = dataclasses.replace(
            grid, card=dataclasses.replace(grid.card, radius_mm=radius_mm))
    if imported is not None:
        paths = tuple(p for i, p in enumerate(imported.paths)
                      if i not in skipped)
    else:
        if mode == template.CROSS and skip:
            off.append("Cross-cut mode cannot skip individual slots. Switch to rounded or square cuts.")
        paths = template.cut_paths(grid, mode, radius_mm, skip=skip)
        if weed_border_mm or weed_lines != "none":
            raise ValueError("Open a cut template or send a Design to add a Weed Border.")
    if not paths:
        off.append("This file has no cut lines. Its images print but are not cut."
                   if imported is not None and not imported.paths and imported.images
                   else "No cut paths remain after skipping slots.")
    weed = toolpath.weed_paths(paths, weed_border_mm, weed_lines) if paths else ()
    if weed:
        weed_grid = dataclasses.replace(grid, cards=tuple(geometry.Rect.around(p.points) for p in weed))
        if registration:
            collisions += regmarks.collisions(weed_grid, mk, bleed_mm=0.0)
        off += regmarks.off_sheet(weed_grid, mk, marks=registration)
    paths += weed
    if groups and weed:
        blade_indices = [i for i, group in enumerate(groups) if group.settings.blade_diameter_mm > 0]
        if not blade_indices:
            raise ValueError("Weed Border requires at least one cutting blade group.")
        target = blade_indices[-1]
        groups = (*groups[:target],
                  dataclasses.replace(groups[target], paths=groups[target].paths + weed),
                  *groups[target + 1:])
    cut_cards = tuple(c for i, c in enumerate(grid.cards) if i not in skipped)
    near = [h for h in regmarks.mask_hints(grid, mk)
            if h["index"] not in skipped]
    hints = [h for h in near if h["mark"] == "bottom-left"]

    off += cutting_mat_errors(device, mat, grid.sheet_w_mm, grid.sheet_h_mm)
    if grid.sheet_h_mm > device.length_mm:
        off.append(f"The sheet exceeds the {device.length_mm:g} mm cutter length.")
    if registration and mk.pattern == regmarks.FOUR and not device.quad_regmarks:
        off.append("This cutter does not support four-mark registration.")

    # Each pass stage goes through the same planning and verification as a Send group.
    if (requested.pass_stages or requested.light_passes
            or any(group.settings.pass_stages or group.settings.light_passes for group in groups)):
        base = groups or (actions.CutGroup("Sheet", preset, requested.clamped(device), paths,
                                           tuple(requested.warnings(device))),)
        groups = actions.stage_passes(base, device=device)

    # 4. the settings and the stream
    if groups:
        warnings = [f"{group.key}: {msg}" for group in groups for msg in group.warnings]
        track = requested.track_enhancing or any(group.settings.track_enhancing for group in groups)
        cut = dataclasses.replace(groups[0].settings.clamped(device), track_enhancing=track)
        groups = (dataclasses.replace(groups[0], settings=cut), *groups[1:])
    else:
        warnings = requested.warnings(device)
        cut = requested.clamped(device)
    used = [(group.preset.name, group.settings) for group in groups] or [(preset.name, cut)]
    for name in dict.fromkeys(name for name, s in used if s.software_overcut):
        if presets.predates_software_overcut(name, cutter):
            warnings.append(presets.SOFTWARE_OVERCUT_NOTICE.format(name=name))

    # No explicit offset means "use whatever this machine was calibrated to".
    offset = config.cut_offset() if offset_mm is None else offset_mm
    # Likewise where the mark scan starts: the saved Scan start offset, unless this job names one.
    scan_offset = config.scan_offset() if scan_offset_mm is None else scan_offset_mm
    # And where a cut that scans no marks is put: the saved Cut start offset and Minimum start
    # height, unless this job names its own. A registered cut is measured from its marks.
    # `start_shift_mm` is for a cut made into another job's sheet (the corner test): it is moved as that
    # job was, keeps its place beside it, and is refused where it would start above the minimum.
    start_offset, min_start_y, start_shift = (0.0, 0.0), 0.0, (0.0, 0.0)
    points = [point for path in ([p for group in groups for p in group.paths] if groups else paths)
              for point in path.points]
    if registration:
        warnings.extend(unused_start_notes(start_offset_mm, min_start_y_mm))
    elif points:
        asked_offset = config.start_offset() if start_offset_mm is None else start_offset_mm
        min_start_y = float(config.min_start_y() if min_start_y_mm is None else min_start_y_mm)
        xs, ys = [x + offset[0] for x, _ in points], [y + offset[1] for _, y in points]
        moved = graphtec.start_shift_mm(min(ys), asked_offset, min_start_y)
        start_offset = (float(asked_offset[0]), float(asked_offset[1]))
        if start_shift_mm is None:
            start_shift = moved
            warnings.extend(graphtec.start_shift_notes(start_offset, min_start_y, start_shift))
        else:
            start_shift = (float(start_shift_mm[0]), float(start_shift_mm[1]))
            if not (start_shift[0] == start_offset[0] and start_offset[1] <= start_shift[1] < float("inf")):
                raise ValueError("A secondary cut must use the original job's Cut start offset "
                                 "and cannot start higher.")
            warnings.extend(graphtec.start_shift_notes(start_offset, 0.0, start_offset))
            if start_shift[1] > start_offset[1]:
                warnings.append(f"Shifted {round(start_shift[1] - start_offset[1], 2):g} mm further down "
                                "to match the original job (Minimum start height).")
            off += graphtec.start_height_errors(min(ys), start_shift, min_start_y)
        off += graphtec.start_shift_errors(device, mat, (grid.sheet_w_mm, grid.sheet_h_mm),
                                           (min(xs), min(ys), max(xs), max(ys)), start_offset, start_shift)
    window = regmarks.scan_window(mk)
    job = graphtec.CutJob(
        device, cut, origin_mm=mk.origin_mm,
        reg_width_mm=mk.reg_width_mm, reg_length_mm=mk.reg_length_mm,
        registration=registration, auto_search=auto_search,
        quad=window["quad"], offset_mm=offset,
        mark_shape_mm=(mk.length_mm, mk.thickness_mm),
        sheet_size_mm=(grid.sheet_w_mm, grid.sheet_h_mm),
        mat=mat, end_position=end_position, end_feed_mm=end_feed_mm, scan_offset_mm=scan_offset,
        start_shift_mm=start_shift, start_offset_mm=start_offset)
    if registration and auto_search and any(job.scan_offset_mm):
        # Say where the scan really starts: it cannot start off the top or the left edge of the mat, and
        # on a sheet whose marks sit 10 mm in it already starts at that corner.
        base = job.scan_base_mm()
        start = graphtec.scan_start_mm(base, job.scan_offset_mm)
        moved = (start[1] - base[1], start[0] - base[0])
        asked = graphtec.scan_offset_text(job.scan_offset_mm)
        # Compared as distances, not digit for digit: an offset typed to any number of decimals is still itself.
        if all(math.isclose(got, want, abs_tol=1e-9) for got, want in zip(moved, job.scan_offset_mm)):
            warnings.append(f"Mark scan starts {asked} from default (Scan start offset).")
        elif any(abs(distance) > 1e-9 for distance in moved):
            reached = tuple(round(distance, 6) for distance in moved)
            warnings.append(f"Mark scan clamped to {graphtec.scan_offset_text(reached)} "
                            f"(requested {asked}); cannot start off the mat edge.")
        else:
            warnings.append(f"Scan start offset ({asked}) has no effect; scan already starts at "
                            "the mat edge.")
    pauses = {index for index, group in enumerate(groups) if group.pause_after}
    steps = tuple(job.plan_matrix([(group.settings, group.paths) for group in groups], wait_between=True,
                                  pause_after=pauses)
                  if groups else job.plan(paths))
    stream = b''.join(step.data for step in steps if step.kind == 'write')

    # 5. take it apart again
    verify_mode = mode if imported is None else "rounded"
    check_options = dict(cards=cut_cards, offset_mm=offset, registration=registration,
                         auto_search=auto_search, mat=mat, end_position=end_position,
                         end_feed_mm=end_feed_mm, scan_offset_mm=job.scan_offset_mm,
                         start_shift_mm=start_shift, start_offset_mm=start_offset)
    if groups:
        check_options["action_groups"] = groups
    if imported is not None:
        check_options["expected_paths"] = paths
    elif cut.custom_toolpath or groups or mode == template.CROSS:
        check_options["source_paths"] = paths
    ok, rows = verify.expectations_met(stream, grid, mk, cut, device, verify_mode,
                                       **check_options)
    # ...and prove, in this same run, that those checks would have noticed if
    # the stream were wrong. A verifier that always says yes prints exactly
    # the table above.
    liveness = verify.liveness_failures(
        stream, grid, mk, cut, device, verify_mode, **check_options)
    if not registration:
        liveness.extend(verify.start_guard_failures(device, mat))

    if grid.sheet_w_mm > device.width_mm:
        warnings.append(
            f"The sheet is {grid.sheet_w_mm:g} mm wide but the "
            f"{device.name} can only cut {device.width_mm:g} mm.")
    if imported is None and mk.length_mm > grid.max_mark_length_mm and engine == "scm":
        warnings.append(
            f"Mark arms are {mk.length_mm:g} mm but this layout only has "
            f"{grid.max_mark_length_mm:g} mm of clearance.")
    if sheet_note:
        warnings.append(sheet_note)
    warnings.extend(kerf_notes)
    if registration and not (imported is not None and imported.inkscape_marks):
        # Not a refusal: the marks may well scan. But nobody has cut them with
        # Cutline, and the operator should know before using good material.
        told = graphtec.registration_preamble(device, (mk.length_mm, mk.thickness_mm))[3:5]
        untested = regmarks.untested_warning(mk, shape_sent=told == (
            f"TB51,{graphtec.su(mk.length_mm)}", f"TB53,{graphtec.su(mk.thickness_mm)}"))
        if untested:
            warnings.append(untested)

    return Job(grid=grid, marks=mk, paths=paths, settings=cut, device=device,
               preset=preset, mode=mode, stream=stream, rows=rows, ok=ok,
               collisions=collisions, off_sheet=off, warnings=warnings,
               skip=skip, mask_hints=hints, near_marks=near, offset_mm=offset,
               liveness_failures=liveness, steps=steps, registration=registration,
               auto_search=auto_search, mat=mat, end_position=end_position, end_feed_mm=end_feed_mm,
               send_mode=send_mode, action_groups=groups, scan_offset_mm=job.scan_offset_mm,
               start_shift_mm=job.start_shift_mm, start_offset_mm=job.start_offset_mm,
               min_start_y_mm=0.0 if registration else min_start_y, copies=copied, nest=nested)


def _with_kerf(paths, holder_kerf, holder, notes, context=()):
    """`paths` compensated for the kerf `holder` cuts with, and the index each result
    came from. Says what it did in `notes`. `context` is kerf.compensate_paths's."""
    setting = (holder_kerf or {}).get(holder)
    if setting is None or not setting.width_mm:
        if setting is not None and setting.note and paths and setting.note not in notes:
            notes.append(setting.note)
        return tuple(paths), tuple(range(len(paths)))
    from . import kerf
    try:
        moved, origins, objects = kerf.compensate_paths(paths, setting, context)
    except OSError as error:        # the offset machinery's library is missing
        raise ValueError(f"Kerf compensation is unavailable: {error}.") from error
    if objects:
        notes.append(f"{objects} object{'' if objects == 1 else 's'} on Tool Holder {holder} compensated for "
                     f"{setting.describe()}.")
    return moved, origins


def cutting_mat_errors(device, mat: str, sheet_w: float, sheet_h: float) -> list[str]:
    if mat == "auto" or mat not in graphtec.MAT_OPTIONS:
        return []
    if not device.cameo3_on:
        return [f"{device.name} does not support software mat selection. Choose Automatic."]
    if mat in graphtec.MATS:
        _, width, height = graphtec.MATS[mat]
        if sheet_w > width or sheet_h > height:
            return [f"The {sheet_w:g} × {sheet_h:g} mm sheet does not fit "
                    f"the {graphtec.MAT_OPTIONS[mat]} mat."]
    return []


def imported_mode_errors(imported, mode: str) -> list[str]:
    """Imported artwork defines explicit cut paths; cross-cuts cannot tile it."""
    if imported is not None and mode == "cross":
        return ["Cross-cut mode cannot be used with imported artwork. "
                "Switch to rounded or square cuts."]
    return []


def inkscape_registration_errors(imported, device) -> list[str]:
    if imported.inkscape_mark_error:
        return [imported.inkscape_mark_error]
    marks = imported.inkscape_marks
    if marks and marks.pattern == regmarks.FOUR and not device.quad_regmarks:
        return ["This cutter requires the Inkscape plugin's standard three-mark pattern."]
    return []


def imported_page_errors(imported, grid) -> list[str]:
    """Registered paths and marks must share the declared page coordinates."""
    if imported.page_size_mm is None:
        return []
    w, h = imported.page_size_mm
    if abs(w - grid.sheet_w_mm) <= 0.1 and abs(h - grid.sheet_h_mm) <= 0.1:
        return []
    return [f"Imported page is {w:g} x {h:g} mm; selected sheet is "
            f"{grid.sheet_w_mm:g} x {grid.sheet_h_mm:g} mm. "
            "Select the matching sheet size and orientation, or export again "
            "for the selected sheet."]


def _grid_from_paths(imported, like: geometry.Grid) -> geometry.Grid:
    """A Grid whose cards are the bounding boxes of imported paths.

    Not a real layout - there are no rows and columns in an arbitrary SVG -
    but it is the shape the rest of the pipeline checks against, so an
    imported file gets the same verification as a generated one.
    """
    boxes = [geometry.Rect.around(p.points) for p in imported.paths]
    face = geometry.Card("imported", boxes[0].w if boxes else 0.0,
                         boxes[0].h if boxes else 0.0, 0.0)
    return dataclasses.replace(
        like, engine="imported", card=face, cols=len(boxes), rows=1,
        cards=tuple(boxes), max_mark_length_mm=like.max_mark_length_mm)


def write_templates(job: Job, stem: str, folder=None,
                    proof: bool = True) -> dict[str, pathlib.Path]:
    """Write the SVG, the DXF and (optionally) a proof SVG."""
    folder = pathlib.Path(folder) if folder else config.template_dir()
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, pathlib.Path] = {}

    svg = folder / f"{stem}.svg"
    template.write_svg(svg, job.grid, job.paths, job.mode,
                       job.grid.card.radius_mm, job.marks, proof=False,
                       note=f"preset {job.preset.name}", skip=job.skip)
    out["svg"] = svg

    dxf = folder / f"{stem}.dxf"
    template.write_dxf(dxf, job.grid, job.mode, job.grid.card.radius_mm,
                       skip=job.skip,
                       paths=job.paths if job.grid.engine == 'imported' else None)
    out["dxf"] = dxf

    if proof:
        proof_svg = folder / f"{stem}-proof.svg"
        template.write_svg(proof_svg, job.grid, job.paths, job.mode,
                           job.grid.card.radius_mm, job.marks, proof=True,
                           note="PROOF - do not cut; marks are printed, "
                                "not cut", skip=job.skip)
        out["proof"] = proof_svg
    return out
