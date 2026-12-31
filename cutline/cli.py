"""cutline on the command line.

Subcommands, in the order a sheet goes through them:

  template   lay out a sheet and write the SVG / DXF / proof
  layouts    what fits on what, including the ones that do not fit
  presets    the blade presets, and where each number came from
  status     the cutter and the transports
  cut        register and cut (or --dry-run to build and check only)
  gui        the window

`cut` refuses rather than guesses.  Anything in `Job.blocked` stops it.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
from importlib import import_module
import os
import pathlib
import sys

from . import _native
from . import (actions, bluetooth, config, debug_log, geometry, graphtec, job as job_mod, layout_presets,
               matrix_copy,
               presets, regmarks, template, testcut, tooling, toolpath, transport, verify)

# rich is optional and is imported on first use, so `cutline --help` does not pay for it.
# Tests set this to None to force plain output.
_UNSET = object()
_console = _UNSET


def _get_console():
    global _console
    if _console is _UNSET:
        try:
            from rich.console import Console
            _console = Console(stderr=True, soft_wrap=True)
        except ImportError:
            _console = None
    return _console


def say(msg="", style=None):
    console = _get_console()
    if console:
        console.print(msg, style=style, highlight=False, markup=False)
    else:
        print(msg, file=sys.stderr)


def warn(msg):
    say(f"! {msg}", style="bold yellow")


def fail(msg):
    say(f"x {msg}", style="bold red")
    raise SystemExit(1)


def ask(prompt, default=""):
    try:
        answer = input(f"{prompt} ").strip()
    except EOFError:
        return default
    return answer or default


def ask_yes(prompt, default="n"):
    return ask(f"{prompt} [{default}]", default).lower().startswith("y")


# --------------------------------------------------------------------------
# shared output
# --------------------------------------------------------------------------

def show_summary(j):
    rows = j.summary()
    console = _get_console()
    if console:
        from rich.panel import Panel
        from rich.table import Table
        table = Table(show_header=False, box=None, pad_edge=False)
        for label, value in rows:
            table.add_row(label, value)
        console.print(Panel(table, title="Job", expand=False))
    else:
        for label, value in rows:
            say(f"{label:16} {value}")


def show_checks(j):
    say()
    for r in j.rows:
        mark = "ok  " if r.ok else "FAIL"
        style = None if r.ok else "bold red"
        say(f"  [{mark}] {r.label:26} {r.got}", style=style)
    live = not j.liveness_failures
    probe_count = len(verify.applicable_probes(j.rows))
    if not j.registration:
        probe_count += len(verify.start_guard_probes(j.device, j.mat))
    say(f"  [{'ok  ' if live else 'FAIL'}] {'checks proven live':26} "
        f"{max(0, probe_count - len(j.liveness_failures))}/{probe_count}"
        f" probes caught",
        style=None if live else "bold red")
    for m in j.liveness_failures:
        say(f"  [FAIL] {'liveness':26} {m}", style="bold red")
    for c in j.collisions:
        say(f"  [FAIL] collision                 {c}", style="bold red")
    for o in j.off_sheet:
        say(f"  [FAIL] off sheet                 {o}", style="bold red")
    for w in j.warnings:
        warn(w)
    if j.mask_hints:
        say()
        say("Cover for the scan, then uncover before cutting:", style="bold yellow")
        for h in j.mask_hints:
            say(f"  - {h['text']}")
        say("Use Cutline's Test Registration to check the printed marks without cutting.", style="dim")


def _mark_mm(limit):
    """An argparse type: millimeters inside one of regmarks' mark limits."""
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a number of millimeters") from None
        if not limit.allows(value):
            raise argparse.ArgumentTypeError(f"set the {limit.name} from {limit.range_text()}")
        return value
    return parse


# The command line takes every inset job.build takes, up to regmarks.MAX_INSET_MM, as it
# did before Page Setup's INSET limit existed; past INSET's tested range the job warns
# that the marks were never cut-tested, as any other new mark value does.
CLI_INSET = regmarks.Limit(regmarks.INSET.name, regmarks.INSET.low, regmarks.MAX_INSET_MM, regmarks.INSET.previous)

# --apply-kerf given without a width: the document's own. Not a number, so no width
# typed on the command line can be taken for it, and not a string, which argparse would
# run through type=float.
DOCUMENT_KERF = object()


def _copies(text):
    """'3x4' as (columns, rows), or 'fill'."""
    if text.lower() == "fill":
        return "fill"
    columns, x, rows = text.lower().replace("×", "x").partition("x")
    if not (x and columns.isdecimal() and rows.isdecimal()):
        raise argparse.ArgumentTypeError("use COLUMNSxROWS, as in 3x4, or fill")
    return int(columns), int(rows)


def copy_options(args):
    """--copies, --copy-gap and --copy-margin as matrix_copy.Options, or None."""
    copies, gap, margin, total, sheet = (getattr(args, name, None) for name in (
        "copies", "copy_gap", "copy_margin", "copy_total", "copy_sheet"))
    if copies is None:
        if any(value is not None for value in (gap, margin, total, sheet)):
            fail("--copy-gap, --copy-margin, --copy-total and --copy-sheet need --copies.")
        return None
    if gap is not None and len(gap) > 2:
        fail("--copy-gap takes one distance, or one for columns and one for rows.")
    if margin is not None and copies != "fill":
        fail("--copy-margin needs --copies fill.")
    chosen = dict(fill=True) if copies == "fill" else dict(columns=copies[0], rows=copies[1])
    if gap is not None:
        chosen.update(gap_x=gap[0], gap_y=gap[-1])
    if margin is not None:
        chosen["margin"] = margin
    if sheet is not None and total is None:
        fail("--copy-sheet needs --copy-total.")
    if total is not None:
        if total < 1:
            fail("--copy-total must be 1 or more.")
        chosen.update(total=total, sheet=1 if sheet is None else sheet)
    return matrix_copy.Options(**chosen)


def common_layout_args(p, bundles=False):
    p.add_argument('--layout-preset', choices=tuple(layout_presets.available()),
                   help='apply a complete printed-sheet layout; overrides layout '
                        'options and leaves blade settings unchanged')
    p.add_argument("--sheet", choices=sorted(geometry.SHEETS))
    p.add_argument("--card", default=config.DEFAULT_CARD,
                   help="card size name (default: standard = 63x88 mm)")
    orient = p.add_mutually_exclusive_group()
    orient.add_argument("--portrait", dest="portrait", action="store_true", default=None)
    orient.add_argument("--landscape", dest="portrait", action="store_false")
    p.add_argument("--engine", default="scm", choices=("scm", "centered"),
                   help="which layout to match: Silhouette Card Maker's, or "
                        "a grid centered on the whole sheet")
    p.add_argument("--mode", default=template.ROUNDED, choices=template.MODES,
                   help="rounded corners, square corners, or straight "
                        "cross-cuts for a corner punch")
    p.add_argument("--radius", type=float, default=None,
                   metavar="MM", help="corner radius (default: per card size)")
    p.add_argument("--pattern", default=None,
                   choices=regmarks.PATTERNS,
                   help="three = every Cameo; four = Cameo 5 Alpha")
    p.add_argument("--mark-inset", type=_mark_mm(CLI_INSET), default=None, metavar="MM",
                   help="distance from the paper edge to the marks "
                        f"(10 = standard, 3.5 = borderless; {CLI_INSET.range_text()})")
    p.add_argument("--mark-insets", type=_mark_mm(CLI_INSET), nargs=4, default=None,
                   metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                   help="Studio's separate insets, in mm; replaces --mark-inset")
    p.add_argument("--mark-length", type=_mark_mm(regmarks.LENGTH), default=None, metavar="MM",
                   help=f"arm length, {regmarks.LENGTH.range_text()} (default: the longest that clears)")
    p.add_argument("--mark-thickness", type=_mark_mm(regmarks.THICKNESS), default=None, metavar="MM",
                   help=f"line thickness, {regmarks.THICKNESS.range_text()}")
    p.add_argument("--mark-square", type=_mark_mm(regmarks.SQUARE), default=None, metavar="MM",
                   help=f"size of the top-left square mark, {regmarks.SQUARE.range_text()} "
                        f"(default {regmarks.SQUARE_MM:g})")
    p.add_argument("--mark-anchor", choices=regmarks.ANCHORS, default=None,
                   help="which part of each L mark sits at the inset: its center lines (the default) "
                        "or its outer edge")
    p.add_argument("--bleed", type=float, default=0.0, metavar="MM",
                   help="bleed around each card, for the collision check")
    p.add_argument("--from", dest="source", metavar="FILE",
                   help="use paths from " + ("an SVG, DXF, GSD, Studio3, StencilCraft, embroidery or matched print bundle ZIP"
                                             if bundles else "an SVG, DXF, GSD, Studio3, StencilCraft or embroidery file"))
    p.add_argument("--svg-page", type=int, metavar="N",
                   help="select a page in an Inkscape SVG (starting at 1)")
    p.add_argument("--kerf", action="append", default=[], metavar="[HOLDER:]MM",
                   help="kerf width in mm (or HOLDER:MM, e.g. 2:0.3); overrides blade and document kerf; 0 disables")
    p.add_argument("--blade", action="append", default=[], metavar="[HOLDER:]BLADE",
                   help="blade type in a tool holder (selects saved kerf): "
                        + ", ".join(tooling.BLADE_TYPES))
    p.add_argument("--apply-kerf", nargs="?", type=float, const=DOCUMENT_KERF, default=None, metavar="MM",
                   help="apply kerf MM to both holders, or the document's saved kerf if omitted")
    p.add_argument("--kerf-join", choices=("miter", "round", "bevel"), help="corner join for the kerf")
    p.add_argument("--kerf-limit", type=float, metavar="N", help="miter corner limit for the kerf (default 4)")
    p.add_argument("--color", dest="color", metavar="COLOR",
                   help="cut only the paths with this stroke color, the "
                        "way Studio selects by line color (e.g. red, "
                        "#ff0000)")
    p.add_argument("--weed-border-mm", type=float, default=0.0, metavar="MM",
                   help="padding for a Weed Border around imported paths")
    p.add_argument("--weed-lines", choices=toolpath.WEED_LINES, default="none",
                   help="add divider lines in clear gaps between imported contours")
    p.add_argument("--skip", type=int, action="append", default=[],
                   metavar="N",
                   help="leave card slot N uncut (0-based); repeat to skip multiple slots")
    p.add_argument("--copies", type=_copies, metavar="COLUMNSxROWS",
                   help="cut the --from file in a grid, as in 3x4, or 'fill' for as many copies as fit "
                        "the sheet; needs --no-registration")
    p.add_argument("--copy-total", type=int, metavar="N",
                   help="cut N copies in all, on as many sheets as they need; each run cuts one sheet")
    p.add_argument("--copy-sheet", type=int, metavar="K",
                   help="with --copy-total, the sheet to cut (default 1)")
    p.add_argument("--copy-gap", type=float, nargs="+", default=None, metavar="MM",
                   help="space between the copies, or between columns and then rows "
                        f"(default {matrix_copy.Options.gap_x:g})")
    p.add_argument("--copy-margin", type=float, default=None, metavar="MM",
                   help="space from the edge of the sheet to the copies with --copies fill "
                        f"(default {matrix_copy.Options.margin:g})")


def _pass_stage(value):
    fields = value.split(",")
    if len(fields) not in (3, 4):
        raise argparse.ArgumentTypeError("expected FORCE,SPEED,DEPTH[,PASSES]")
    try:
        force, speed, depth, *passes = map(int, fields)
        return graphtec.PassStage(force, speed, None if depth == -1 else depth, *passes)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _pass_stage_settings(args):
    stages = args.pass_stage
    for key in ("force", "speed", "depth", "passes", "light_force", "light_speed", "light_depth", "light_passes"):
        if getattr(args, key) is not None:
            raise ValueError(f"cannot be combined with --{key.replace('_', '-')}")
    if len({stage.depth is None for stage in stages}) > 1:
        raise ValueError("use -1 for every depth or specify an AutoBlade depth for every stage")
    return graphtec.CutSettings().with_stages(stages)


def common_cut_args(p, **media):
    p.add_argument("--cutter", help="cutter model (Bluetooth detects it for live jobs; otherwise defaults to Cameo 4)")
    p.add_argument("--preset", help=f"material (default: a .2mf's own material, else {config.DEFAULT_PRESET})")
    p.add_argument("--force", type=int, default=None)
    p.add_argument("--speed", type=int, default=None)
    p.add_argument("--passes", type=int, default=None)

    p.add_argument("--depth", type=int, choices=range(-1, 11), help="AutoBlade depth 0-10; -1 leaves it unset")
    p.add_argument("--pass-stage", type=_pass_stage, action="append", metavar="FORCE,SPEED,DEPTH[,PASSES]",
                   help="repeat for every stage in cut order, including the last; one pass per stage by default, "
                        f"{graphtec.MAX_PASSES} passes total at most. Use depth 0-10, or -1 on every stage "
                        "for a manual blade. Replaces --force, --speed, --depth, --passes, and --light-*.")
    advanced_cut_args(p)
    media_handling_args(p, **media)


def media_handling_args(p, end_position="below", end_help="feed past the cut or return to origin"):
    p.add_argument("--mat", choices=graphtec.MAT_OPTIONS, default="auto",
                   help="select the physical cutting mat or use --mat none")
    p.add_argument("--end-position", choices=graphtec.END_POSITIONS, default=end_position, help=end_help)
    p.add_argument("--feed-mm", type=float, default=0.0, metavar="MM",
                   help="additional distance past the cut in Feed mode")


def start_shift_args(p):
    """Where a cut that scans no marks is put, for this run only."""
    p.add_argument("--start-offset", type=float, nargs=2, default=None, metavar=("RIGHT", "DOWN"),
                   help="shift unregistered cuts right and down in mm "
                        f"({graphtec.START_OFFSET_MM.low:g} to {graphtec.START_OFFSET_MM.high:g}; "
                        "default: Cut start offset saved in Send)")
    p.add_argument("--min-start-y", type=float, default=None, metavar="MM",
                   help="minimum top distance in mm for unregistered cuts "
                        f"({graphtec.MIN_START_Y_MM.low:g} to {graphtec.MIN_START_Y_MM.high:g}; "
                        "default: Minimum start height saved in Send)")


def advanced_cut_args(p):
    p.add_argument("--holder", type=int, choices=(1, 2))
    p.add_argument("--acceleration", type=int, choices=range(-1, 4), help="acceleration 0-3, or -1 for automatic")
    p.add_argument("--blade-diameter-mm", type=float, choices=[i / 20 for i in range(47)], metavar="MM")
    p.add_argument("--line-segment-overcut", "--lift-head", dest="lift_head",
                   action=argparse.BooleanOptionalAction, default=None,
                   help="lift the blade at sharp corners")
    p.add_argument("--point-overcut", "--sharpen-corners", dest="sharpen_corners",
                   action=argparse.BooleanOptionalAction, default=None,
                   help="send Start and End Point Overcut to the cutter")
    p.add_argument("--track-enhancing", action=argparse.BooleanOptionalAction, default=None,
                   help="run the rollers before registration or cutting")
    for flag in ("--corner-start-mm", "--corner-end-mm"):
        p.add_argument(flag, type=float, choices=[i / 10 for i in range(10)], metavar="MM",
                       help="point overcut from 0 to 0.9 mm")

    p.add_argument("--path-order", choices=toolpath.PATH_ORDERS,
                   help="no sort, maximize speed, or minimize roller movement")
    p.add_argument("--interior-first", action=argparse.BooleanOptionalAction, default=None,
                   help="cut nested paths before enclosing contours")
    p.add_argument("--delicate-media", action=argparse.BooleanOptionalAction, default=None,
                   help="sort interiors first and alternate the winding of closed contours")
    p.add_argument("--pass-order", choices=toolpath.PASS_ORDERS,
                   help="repeat the whole sheet or finish each path first")
    p.add_argument("--alternate-direction", action=argparse.BooleanOptionalAction, default=None,
                   help="reverse the direction on every second pass")
    p.add_argument("--overcut-mm", type=float, metavar="MM",
                   help="seam overcut on closed contours")
    p.add_argument("--software-overcut", action=argparse.BooleanOptionalAction, default=None,
                   help="start and end each closed cut 0.1 mm past its starting point (on by default)")
    p.add_argument("--light-passes", type=int, metavar="N",
                   help="cut the first N of --passes at --light-force/--light-speed/--light-depth, the rest at full settings")
    p.add_argument("--light-force", type=int, metavar="F", help="force for the light first passes")
    p.add_argument("--light-speed", type=int, metavar="S", help="speed for the light first passes")
    p.add_argument("--light-depth", type=int, choices=range(0, 11), metavar="D",
                   help="AutoBlade depth 0-10 for the light first passes (used only with an AutoBlade depth on the full passes)")


def advanced_settings(args):
    options = {key: getattr(args, key) for key in
               ("holder", "acceleration", "blade_diameter_mm", "lift_head",
                "sharpen_corners", "corner_start_mm", "corner_end_mm", "path_order",
                "pass_order", "alternate_direction", "overcut_mm", "software_overcut", "interior_first",
                "delicate_media", "track_enhancing", "light_passes", "light_force", "light_speed", "light_depth")
               if getattr(args, key, None) is not None}
    # An explicit pass schedule replaces the preset's, including legacy light passes.
    if getattr(args, "pass_stage", None):
        settings = _pass_stage_settings(args)
        options.update(force=settings.force, speed=settings.speed, depth=settings.depth, passes=settings.passes,
                       pass_stages=settings.pass_stages, light_passes=0)
    elif "light_passes" in options:
        options["pass_stages"] = ()
    if options.get("acceleration") == -1:
        options["acceleration"] = None
    return options


def _per_holder(values, flag, convert):
    """--kerf and --blade values as {holder: value}: "2:0.3" is holder 2's, "0.3" both holders'."""
    out = {}
    for value in values:
        slot, colon, rest = value.partition(":")
        holders = (1, 2)
        if colon:
            if slot not in ("1", "2"):
                fail(f"{flag} {value}: the tool holder is 1 or 2.")
            holders = (int(slot),)
        else:
            rest = value
        try:
            converted = convert(rest)
        except ValueError:
            fail(f"{flag} {value}: {rest!r} is not usable here.")
        for holder in holders:
            out[holder] = converted
    return out


def _blade(value):
    if value not in tooling.BLADE_TYPES:
        raise ValueError(value)
    return value


def holder_kerf(args, source, imported):
    """The kerf each tool holder cuts with, for job.build, and what to say about it. For
    each holder, the first of: --kerf (or --apply-kerf MM); the document's own kerf, when
    the document says it applies or --apply-kerf asks; the kerf saved for the --blade in
    that holder."""
    from . import kerf as kerf_mod
    typed = _per_holder(getattr(args, "kerf", ()), "--kerf", float)
    blades = _per_holder(getattr(args, "blade", ()), "--blade", _blade)
    asked = getattr(args, "apply_kerf", None)
    join, limit = getattr(args, "kerf_join", None), getattr(args, "kerf_limit", None)
    document = imported.kerf if imported is not None else None
    document_note = "the document's"
    if asked is DOCUMENT_KERF:
        from . import importer, stencilcraft, twomf
        try:
            if str(source).lower().endswith(".2mf"):
                package = twomf.read(source)
                if package.stencilcraft is None:
                    fail("--apply-kerf with no width is for StencilCraft documents and .2mf packages holding one.")
                doc = stencilcraft.read(source, package.stencilcraft)
            elif str(source).lower().endswith(".stencilcraft"):
                doc = stencilcraft.read(source)
            else:
                fail("--apply-kerf with no width is for StencilCraft documents and .2mf packages holding one.")
        except (importer.ImportError_, OSError) as exc:
            fail(str(exc))
        if doc.kerf_mm <= 0:
            fail("The document has no kerf width; give one, as in --apply-kerf 0.2.")
        document = (doc.kerf_mm, doc.extension["kerf"].get("join", kerf_mod.DEFAULT_JOIN),
                    doc.extension["kerf"].get("limit", kerf_mod.DEFAULT_LIMIT))
        document_note = "the document's, as --apply-kerf asks"
    elif asked is not None:
        typed = {1: asked, 2: asked, **typed}
    table = config.blade_kerf() if blades else {}
    out = {}
    for holder in (1, 2):
        if holder in typed:
            width, source_note, corner = typed[holder], "from --kerf", (kerf_mod.DEFAULT_JOIN, kerf_mod.DEFAULT_LIMIT)
        elif document is not None:
            width, source_note, corner = document[0], document_note, document[1:]
        elif holder in blades:
            width, corner = table.get(blades[holder], 0.0), (kerf_mod.DEFAULT_JOIN, kerf_mod.DEFAULT_LIMIT)
            source_note = f"the {tooling.BLADE_TYPES[blades[holder]]}'s"
        else:
            continue
        try:
            width, used_join, used_limit = kerf_mod.check(width, join or corner[0],
                                                          corner[1] if limit is None else limit)
        except ValueError as exc:
            fail(str(exc))
        out[holder] = kerf_mod.Setting(width, used_join, used_limit, source_note)
    if not out and (join or limit is not None):
        fail("--kerf-join and --kerf-limit go with a kerf: --kerf, --blade, or a document's own.")
    notes = []
    zeroed = [holder for holder in (1, 2) if holder in typed and not out[holder].width_mm]
    if document is not None and zeroed:
        notes.append(f"Document kerf ({document[0]:g} mm) ignored"
                     + (f" on Tool Holder {zeroed[0]}" if len(zeroed) == 1 else "") + ": kerf set to 0.")
    return out, notes


def build_from_args(args, matched=None, bundle_row=None) -> job_mod.Job:
    project = None
    imported = matched.artwork(bundle_row) if matched else None
    explicit_mode = getattr(args, "send_by", None)
    send_mode = explicit_mode or "simple"
    if send_mode != "simple" and getattr(args, "color", None):
        fail("--color is available in Simple mode. Assign groups with --group in Line mode.")
    assignments = tuple(actions.parse_assignment(value) for value in getattr(args, "group", ()))
    source = getattr(args, "source", None)
    svg_page = getattr(args, "svg_page", None)
    if svg_page is not None and (not source or matched):
        fail("--svg-page requires --from an Inkscape SVG.")
    if source and matched is None:
        from . import importer
        from . import twomf
        try:
            package = twomf.read(source) if pathlib.Path(source).suffix.lower() == ".2mf" else None
            imported = importer.package_artwork(source, package) if package else importer.load(source, page=svg_page)
        except (importer.ImportError_, twomf.TwoMFError, OSError) as exc:
            fail(str(exc))
        color = getattr(args, "color", None)
        if color:
            try:
                imported = imported.only(color)
            except importer.ImportError_ as exc:
                fail(str(exc))
        say(f"Imported {pathlib.Path(source).name}: {imported.describe()}",
            style="bold")
        if color:
            say(f"  only stroke {color}", style="dim")
        for w in imported.warnings:
            warn(w)
        if package:
            from . import editor_model
            try:
                layered = package.project is not None and bool(package.project.layers)
                # A --preset given for a package without layers leaves the local materials as they are.
                names = (twomf.install_all(package, getattr(args, "cutter", None) or presets.DEFAULT_CUTTER,
                                           pathlib.Path(source).stem)
                         if layered or package.send or not getattr(args, "preset", None) else {})
            except (twomf.TwoMFError, OSError) as exc:
                fail(str(exc))
            if not getattr(args, "preset", None):
                args.preset = names[package.selected]
                say(f"  material from the package: {args.preset}", style="dim")
            project = twomf.project_for(package, names)
            use_saved = explicit_mode is None and not assignments and not color
            if use_saved and (saved := twomf.send_rows(package, names)) is not None:
                send_mode, rows = saved
                overrides = editor_model.send_overrides(project, imported) if project and send_mode == "layer" else {}
                assignments = tuple(actions.Assignment(key, preset, holder, overrides.get(key, ()))
                                    for key, (on, preset, holder, _) in sorted(rows.items(), key=lambda kv: kv[1][3])
                                    if on)
            elif use_saved and project is not None and project.layers:
                # The package's layers send as Design set them, unless --send-by or --group says otherwise.
                defaults = editor_model.send_defaults(project, imported)
                overrides = editor_model.send_overrides(project, imported)
                send_mode = "layer"
                assignments = tuple(actions.Assignment(key, preset, holder, overrides.get(key, ()))
                                    for key, (on, preset, holder, _) in sorted(defaults.items(), key=lambda kv: kv[1][3])
                                    if on)
                for item in assignments:
                    extra = f" · {actions.describe_overrides(item.overrides)}" if item.overrides else ""
                    say(f"  layer {item.key}: {item.preset}{extra}", style="dim")
    options = dict(
        imported=imported,
        send_mode=send_mode,
        assignments=assignments,
        mat=getattr(args, "mat", "auto"),
        end_position=getattr(args, "end_position", "below"),
        end_feed_mm=getattr(args, "feed_mm", 0.0),
        weed_border_mm=getattr(args, "weed_border_mm", 0.0),
        weed_lines=getattr(args, "weed_lines", "none"),
        sheet=args.sheet or config.DEFAULT_SHEET, card=args.card,
        portrait=config.DEFAULT_PORTRAIT if args.portrait is None else args.portrait,
        engine=args.engine,
        preset_name=getattr(args, "preset", None) or config.DEFAULT_PRESET,
        cutter=getattr(args, "cutter", None) or presets.DEFAULT_CUTTER,
        mode=args.mode, radius_mm=args.radius,
        mark_inset_mm=args.mark_inset, mark_insets_mm=args.mark_insets, mark_length_mm=args.mark_length,
        mark_thickness_mm=args.mark_thickness, pattern=args.pattern or regmarks.THREE,
        mark_square_mm=getattr(args, "mark_square", None), mark_anchor=getattr(args, "mark_anchor", None),
        passes=getattr(args, "passes", None),
        force=getattr(args, "force", None),
        speed=getattr(args, "speed", None),
        bleed_mm=args.bleed,
        registration=not getattr(args, "no_registration", False),
        auto_search=not getattr(args, "manual_registration", False),
        scan_offset_mm=tuple(args.scan_offset) if getattr(args, "scan_offset", None) else None,
        start_offset_mm=tuple(args.start_offset) if getattr(args, "start_offset", None) else None,
        min_start_y_mm=getattr(args, "min_start_y", None),
        skip=tuple(getattr(args, "skip", []) or ()),
        copies=copy_options(args),
    )
    if project is not None:
        if options["mat"] == "auto":
            options["mat"] = project.mat
        marks = project.registration
        options["registration"] = options["registration"] and marks is not None
        if marks is not None:
            for key in ("inset_mm", "length_mm", "thickness_mm"):
                if options["mark_" + key] is None:
                    options["mark_" + key] = getattr(marks, key)
            if args.mark_insets is None and args.mark_inset is None:
                options["mark_insets_mm"] = marks.insets_mm
            options["pattern"] = args.pattern or marks.pattern
    if imported and (imported.studio3_page or imported.use_document_page or imported.sheet_marks is not None):
        if args.sheet is None and args.portrait is None:
            options["use_document_page"] = True
        elif (paper := geometry.match_sheet(imported.page_size_mm)) is not None:
            options["sheet"] = args.sheet or paper[0]
            if args.portrait is None:
                options["portrait"] = paper[1]
    options["blade_options"] = advanced_settings(args)
    if getattr(args, "depth", None) is not None:
        options["depth"] = None if args.depth == -1 else args.depth
    selected = getattr(args, 'layout_preset', None)
    overridden = []
    if selected:
        preset = layout_presets.available()[selected]
        typed = {flag: options[key] for flag, key in MARK_OPTIONS}
        # A preset's printed marks win over every mark option: --mark-inset and --mark-insets,
        # and --mark-square and --mark-anchor, which a preset leaves at Card Maker's.
        options.update({"mark_square_mm": None, "mark_anchor": None, **preset.options()},
                       use_document_page=False, mark_insets_mm=None)
        overridden = [flag for flag, key in MARK_OPTIONS if typed[flag] is not None and options[key] != typed[flag]]
        if isinstance(preset, layout_presets.PublishedTemplate) and imported is None:
            options.update(imported=preset.artwork(), use_document_page=True)
    if matched:
        # The same for a matched bundle: a layout without a square or anchor printed Card Maker's.
        options.update({"mark_square_mm": None, "mark_anchor": None, **matched.layout},
                       engine='scm', mode=template.ROUNDED, bleed_mm=0)
    options["holder_kerf"], kerf_notes = holder_kerf(args, source, options.get("imported"))
    built = job_mod.build(**options)
    if missing := sorted(set(options["skip"]) - set(built.skip)):
        # The job leaves out only slots it has, so a mistyped number would cut the card meant to be skipped.
        slots = len(options["imported"].paths) if options.get("imported") else built.grid.count
        if built.copies:
            slots *= built.copies.count
        if any(not 0 <= slot < slots for slot in missing):
            raise ValueError(f"--skip {missing[0]}: slots are numbered 0 to {slots - 1}.")
    built.warnings.extend(kerf_notes)
    if overridden:
        built.warnings.append(f"--layout-preset {selected} uses its own printed marks; "
                              f"ignored {', '.join(overridden)}.")
    return built


# The mark options a --layout-preset sets for itself, as (option, job.build keyword).
MARK_OPTIONS = (("--mark-inset", "mark_inset_mm"), ("--mark-insets", "mark_insets_mm"),
                ("--mark-length", "mark_length_mm"), ("--mark-thickness", "mark_thickness_mm"),
                ("--mark-square", "mark_square_mm"), ("--mark-anchor", "mark_anchor"))


# --------------------------------------------------------------------------
# template
# --------------------------------------------------------------------------

def cmd_template(args):
    try:
        j = build_from_args(args)
    except ValueError as exc:
        fail(str(exc))
    show_summary(j)
    show_checks(j)

    stem = args.name or (
        f"{j.grid.sheet_name.lower()}-{j.grid.card.name}-"
        f"{j.grid.cols}x{j.grid.rows}-"
        f"{'portrait' if j.grid.portrait else 'landscape'}-{j.mode}")
    written = job_mod.write_templates(j, stem, args.out, proof=not args.no_proof)
    say()
    for kind, path in written.items():
        say(f"{kind:6} {path}", style="bold green")
    if "proof" in written:
        say("\nThe proof includes registration marks for visual checking. "
            "Do not send it to the cutter.",
            style="dim")
    if j.blocked:
        say("\nThe template was written, but this job would be refused:",
            style="bold yellow")
        for reason in j.blocked:
            say(f"  - {reason}")
        return 1
    return 0


# --------------------------------------------------------------------------
# layouts
# --------------------------------------------------------------------------

def cmd_layouts(args):
    card_name = args.card
    say(f"\nWhat fits, for {card_name} cards:", style="bold")
    header = f"  {'sheet':9} {'inset':>6} {'orient':10} {'grid':>7} " \
             f"{'cards':>5} {'max arm':>8}  {'near':>5}"
    say(header)
    say("  " + "-" * (len(header) - 2))
    clean = []
    sheets = ([n for n, v in sorted(geometry.SHEETS.items()) if v.stocked]
              if not args.all_sheets else sorted(geometry.SHEETS))
    for sheet_name in sheets:
        for inset, label in ((regmarks.DEFAULT_INSET_MM, "10.0"),
                             (regmarks.BORDERLESS_INSET_MM, "3.5")):
            for portrait in (False, True):
                try:
                    g = geometry.scm_layout(sheet_name, card_name, portrait,
                                            inset)
                except geometry.LayoutImpossible:
                    say(f"  {sheet_name:9} {label:>6} "
                        f"{'portrait' if portrait else 'landscape':10} "
                        f"{'-':>7} {'none':>5} {'-':>8}  {'-':>5}", style="dim")
                    continue
                mk = regmarks.for_grid(g, inset_mm=inset)
                hints = regmarks.mask_hints(g, mk)
                say(f"  {sheet_name:9} {label:>6} "
                    f"{'portrait' if portrait else 'landscape':10} "
                    f"{g.cols}x{g.rows:<5} {g.count:>5} "
                    f"{g.max_mark_length_mm:>7.2f}  "
                    f"{(str(len(hints)) if hints else 'none'):>5}")
                if not hints and geometry.sheet(sheet_name).stocked:
                    # Sort key prefers more cards, then the LARGER inset: at
                    # equal card counts the marks further from the paper edge
                    # tolerate more printer feed drift.
                    clean.append((g.count, inset, sheet_name, label, portrait))
    say("\n'max arm' is the longest registration-mark arm that still clears "
        "the cards.", style="dim")
    say("'near' counts cards within a conservative 5 mm of a mark zone; "
        "it is not a required masking count.", style="dim")
    say(regmarks.MASK_GUIDANCE, style="dim")
    say("\nA 3x3 nine-card sheet on Letter or A4 requires the 3.5 mm borderless "
        "inset;\nthe standard 10 mm inset fits eight cards.", style="dim")
    if not args.all_sheets:
        others = [n for n, v in sorted(geometry.SHEETS.items())
                  if not v.stocked]
        say(f"\nShowing stocked sheet sizes only. Other supported sizes: "
            f"{', '.join(others)}. Use --all-sheets to list all sizes.",
            style="dim")

    say(f"\nDefault layout: "
        f"{config.CARDS_PER_SHEET} cards (4x2), Letter or A4 landscape, "
        f"10 mm mark inset.", style="bold green")
    say("Nine-up requires a 3.5 mm inset on a portrait sheet, leaving less "
        "margin for feed drift. Default is eight-up.", style="dim")
    say("\nPrint settings for it:  cutline print-settings", style="dim")
    return 0


# --------------------------------------------------------------------------
# presets
# --------------------------------------------------------------------------

def _material_cutter(name):
    """The cutter whose material list was asked for, including models Cutline has materials for but does not drive."""
    from . import cutters
    return name if name in cutters.LEGACY else graphtec.device_by_name(name or presets.DEFAULT_CUTTER).name


def cmd_presets(args):
    from . import preset_files
    cutter = _material_cutter(args.cutter)
    if args.import_file:
        try:
            result = preset_files.import_file(args.import_file, cutter)
        except (preset_files.PresetFileError, OSError) as exc:
            fail(str(exc))
        say(result.summary(cutter), style="bold")
        for name in result.added:
            say(f"  added {name}")
        return 0
    if args.export_file:
        try:
            written = preset_files.export(args.export_file, args.name or None, cutter)
        except (preset_files.PresetFileError, OSError) as exc:
            fail(str(exc))
        say(f"Exported {len(written)} preset{'' if len(written) == 1 else 's'} to {args.export_file}.", style="bold")
        for name in written:
            say(f"  {name}")
        return 0
    if len(args.name) > 1:
        fail("Name one preset, or use --export to write several to a file.")
    if args.name:
        p = presets.get(args.name[0], cutter)
        say(f"\n{p.name}", style="bold")
        say(f"  {p.description}")
        say(f"  origin: {p.origin}")
        for k, v in sorted(p.settings.items()):
            say(f"  {k:20} {v}")
        if p.note:
            say(f"\n  {p.note}")
        return 0
    all_p = presets.all_presets(cutter)
    say("\nBlade presets:", style="bold")
    for name in sorted(all_p):
        p = all_p[name]
        s = p.settings
        flag = {"measured": "measured", "silhouette": "published",
                "recovered": "recovered", "guide": "guide"}.get(p.origin, "NOT CUT")
        say(f"  {name:42} force {s.get('force', '?'):>3}  "
            f"speed {s.get('speed', '?'):>2}  "
            f"{s.get('passes', 1)} pass(es)   [{flag}]")
    say("\n[NOT CUT] means the numbers are extrapolated; [guide] means from "
        "the Card Maker guide.\nRun 'cut --dry-run' first, then the plain "
        "paper test preset, then card.", style="dim")
    return 0


# --------------------------------------------------------------------------
# print-settings
# --------------------------------------------------------------------------

def cmd_print_settings(args):
    """The layout to set in your card-printing software so its sheet is the one we cut."""
    from . import importer  # noqa: F401  (keeps import cost off other paths)
    sheet_name = args.sheet
    layout_slug = 'mtg-cameo-' + sheet_name.lower()
    matched = layout_presets.BUILTIN[layout_slug].options()
    s = config.CARD_SHEET_8UP
    pp = geometry.centered_layout(sheet_name, portrait=False, settings=s)
    scm = geometry.scm_layout(sheet_name, "standard", False,
                              config.DEFAULT_MARK_INSET_MM)
    worst = max(max(abs(a.x - b.x), abs(a.y - b.y))
                for a, b in zip(scm.cards, pp.cards))

    say(f"\nPrint layout for {sheet_name}",
        style="bold")
    say(f"  {pp.count} cards, {pp.cols} across and {pp.rows} down, "
        f"landscape\n")
    say("  Layout")
    say(f"    Page size            {sheet_name}")
    say("    Orientation          Landscape")
    say("    Card size            MTG (63 x 88 mm)")
    say("    Card rotation        Upright")
    say(f"    Bleed                {s.bleed_mm:g} mm")
    say(f"    Gap                  {s.gap_mm:g} mm")
    say(f"    Margin               {s.margin_mm:g} mm")
    say(f"    Columns              {s.cols}")
    say(f"    Rows                 {s.rows}")
    say(f"    Corner radius        {s.corner_radius_mm:g} mm")
    say("\n  Registration marks")
    m = config.CARD_SHEET_MARKS
    say("      Registration marks   on")
    say(f"      Mark pattern         {m['regPattern']} marks")
    say(f"      Mark inset           {m['regInset']} mm")
    say(f"      Mark arm length      {m['regLen']} "
        f"(0 = auto: Card Maker arm shortened for clearance when needed)")
    say(f"      Mark line thickness  {m['regThickness']} mm")
    say("\n  Export and print at 100%. PDF checks measure digital geometry; "
        "measure a printed ruler and test alignment with a pen to check "
        "physical output.", style="dim")

    say("\nThen cut with:", style="bold")
    say(f"  cutline template --layout-preset {layout_slug}")
    say(f"  cutline check-sheet yoursheet.pdf --layout-preset {layout_slug}")
    say(f"  cutline cut --layout-preset {layout_slug}")
    say(f"  Automatic arm length on {sheet_name}: {matched['mark_length_mm']:g} mm")

    say(f"\nCard positions agree with Silhouette Card Maker within {worst:.3f} mm\n"
        f"(integer-pixel vs. floating-point rounding).", style="dim")

    mk = regmarks.for_grid(pp, inset_mm=m["regInset"],
                           length_mm=matched['mark_length_mm'],
                           thickness_mm=m["regThickness"],
                           pattern=regmarks.THREE)
    hints = regmarks.mask_hints(pp, mk)
    if hints:
        say(f"\n{len(hints)} card(s) sit near a mark (proximity advisory):", style="bold yellow")
        for h in hints:
            say(f"  - card {h['index'] + 1} "
                f"(row {h['row']}, column {h['col']}), "
                f"{h['gap_mm']:.2f} mm from the {h['mark']} mark")
        say(regmarks.MASK_GUIDANCE, style="dim")
    return 0


# --------------------------------------------------------------------------
# import
# --------------------------------------------------------------------------

def cmd_import(args):
    from . import importer
    try:
        im = importer.load(args.file, page=getattr(args, "svg_page", None))
    except (importer.ImportError_, OSError) as exc:
        fail(str(exc))
    say(f"\n{pathlib.Path(args.file).name}", style="bold")
    say(f"  {im.describe()}")
    say(f"  declared size: {im.width_mm:.1f} x {im.height_mm:.1f} mm")
    x0, y0, x1, y1 = im.bounds
    say(f"  geometry:      {x1 - x0:.2f} x {y1 - y0:.2f} mm "
        f"at ({x0:.2f}, {y0:.2f})")
    if group_mode := getattr(args, "list_groups", None):
        for key, paths in actions.group_paths(im.paths, group_mode).items():
            say(f"  {actions.SEND_MODES[group_mode]} group {key} ({len(paths)} paths)")
    cols = im.colors()
    if cols:
        say("  colors:       "
            + ", ".join(f"{c} ({n})" for c, n in cols.items()))
        if len(cols) > 1:
            say("                 cut one with --color "
                f"{next(iter(cols))}", style="dim")
    closed = sum(1 for p in im.paths if p.closed)
    say(f"  paths:         {len(im.paths)} ({closed} closed, "
        f"{len(im.paths) - closed} open)")
    total = sum(p.length_mm() for p in im.paths)
    say(f"  blade travel:  {total / 1000:.2f} m")
    for w in im.warnings:
        warn(w)
    if args.verbose:
        say()
        for i, p in enumerate(im.paths):
            box = geometry.Rect.around(p.points)
            say(f"  {i:3}  {p.label:11} {len(p.points):4} pts  "
                f"{box.w:7.2f} x {box.h:7.2f} mm  "
                f"at ({box.x:7.2f}, {box.y:7.2f})"
                f"{'  closed' if p.closed else ''}")
    say("\nCut it with:  cutline cut --from "
        f"{pathlib.Path(args.file).name} --dry-run", style="dim")
    return 0


# --------------------------------------------------------------------------
# check-sheet
# --------------------------------------------------------------------------

def cmd_check_sheet(args):
    from . import bundle, sheet as sheet_mod
    path = pathlib.Path(args.file).expanduser()
    if not path.is_file():
        fail(f"No such file: {path}")
    matched = None
    try:
        if path.suffix.lower() == '.zip':
            matched = bundle.load(path)
            row = matched.row(args.bundle_sheet)
            marks = matched.marks()
            report, _ = matched.measure(row, marks, args.dpi)
        else:
            j = build_from_args(args)
            marks = j.marks
            preset = layout_presets.available().get(getattr(args, 'layout_preset', None))
            if isinstance(preset, layout_presets.PublishedTemplate):
                report, _ = sheet_mod.measure_preview(path, marks, args.page, args.dpi, orient_scm=True)
            else:
                report = sheet_mod.measure(path, marks, page=args.page, dpi=args.dpi)
    except (ValueError, sheet_mod.SheetError, bundle.BundleError) as exc:
        fail(str(exc))

    say("PDF geometry only; measure the physical print separately.", style="dim")
    say(f"\nMeasured {pathlib.Path(report.pdf).name}, page {report.page}, at {report.dpi} dpi",
        style="bold")
    say(f"  page {report.page_w_mm:.1f} x {report.page_h_mm:.1f} mm "
        f"(template expects {marks.sheet_w_mm:.1f} x "
        f"{marks.sheet_h_mm:.1f})")
    say()
    for m in report.marks:
        ok = m.is_credible and (m.error_mm or 0) <= args.tolerance
        say(f"  [{'ok  ' if ok else 'FAIL'}] {m.describe()}",
            style=None if ok else "bold red")

    problems = report.problems(marks.sheet_w_mm, marks.sheet_h_mm,
                               args.tolerance)
    say(f"\n  {report.diagnosis()}", style="bold")
    if not problems:
        say("\nThe PDF registration marks match the template.", style="bold green")
        return 0
    say()
    for pr in problems:
        say(f"  {pr}", style="bold red")
    say("\nChecks mark position only, not sensor contrast. Gray marks or marks\n"
        "over dark artwork can pass here and fail on the cutter.", style="dim")
    return 1


# --------------------------------------------------------------------------
# testcut
# --------------------------------------------------------------------------

def connection_args(parser):
    parser.add_argument("--transport", choices=("auto", "pyusb", "usblp", "usbprint", *bluetooth.BLUETOOTH_MODES),
                        default="auto")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--bluetooth-id", "--bluetooth-address", metavar="ID",
                        help="MAC address or operating-system BLE identifier")
    target.add_argument("--bluetooth-name", metavar="NAME", help="exact or unique partial name")
    parser.add_argument("--bluetooth-channel", type=int, metavar="N", help="RFCOMM channel (default 1)")
    parser.add_argument("--allow-unrecognized-firmware", action="store_true",
                        help="use an explicit cutter model for an unrecognized firmware reply")


def connection_options(args):
    options = {
        "bluetooth_id": args.bluetooth_id, "bluetooth_name": args.bluetooth_name,
        "bluetooth_channel": args.bluetooth_channel,
        "allow_unknown_firmware": args.allow_unrecognized_firmware,
    }
    if any(value is not None and value is not False for value in options.values()) and (
            args.transport not in bluetooth.BLUETOOTH_MODES):
        fail("Bluetooth options require --transport ble or --transport bluetooth.")
    if args.bluetooth_channel is not None and (args.transport != "bluetooth" or
                                                not 1 <= args.bluetooth_channel <= 30):
        fail("--bluetooth-channel requires Bluetooth Classic and a value from 1 to 30.")
    if args.allow_unrecognized_firmware and not (args.bluetooth_id and getattr(args, "cutter", None)):
        fail("--allow-unrecognized-firmware requires --bluetooth-id and --cutter.")
    return {key: value for key, value in options.items() if value is not None and value is not False}


@contextlib.contextmanager
def cut_connection(args):
    options = connection_options(args)
    with contextlib.ExitStack() as stack:
        link = None
        if (args.transport in bluetooth.BLUETOOTH_MODES and not args.cutter and not args.dry_run):
            try:
                link = stack.enter_context(transport.open_transport(args.transport, **options))
            except transport.TransportError as exc:
                fail(str(exc))
            args.cutter = link.device.name
        yield link, options


def _number_list(text):
    """A comma-separated axis as typed. testcut.combinations drops an entry that is not a number."""
    try:
        for item in filter(None, map(str.strip, text.replace(";", ",").split(","))):
            int(float(item))
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"not a number: {item!r}") from None
    return text


def cmd_testcut(args):
    with cut_connection(args) as (link, options):
        return _testcut(args, link, options)


def _testcut(args, link, options):
    try:
        device = graphtec.device_by_name(args.cutter or presets.DEFAULT_CUTTER)
        preset = presets.get(args.preset or config.DEFAULT_PRESET, device.name)
        base = dataclasses.replace(preset.cut_settings(), **advanced_settings(args))
        if args.stock:
            if args.landscape:
                raise ValueError("--landscape turns a named sheet; give --stock as it lies on the mat.")
            w, h = args.stock
            if not (w > 0 and h > 0):
                raise ValueError("--stock needs a positive width and height in mm.")
        else:
            w, h = geometry.sheet(args.sheet).size(portrait=not args.landscape)
        ts = testcut.build(
            device, base, forces=args.force, speeds=args.speed,
            passes=args.passes, depths=args.depth, size_mm=args.size,
            gap_mm=args.gap, margin_mm=args.margin, cols=args.cols,
            sheet_w_mm=w, sheet_h_mm=h, registration=args.registration,
            offset_mm=config.cut_offset(), shape=args.shape, mat=args.mat,
            end_position=args.end_position, end_feed_mm=args.feed_mm,
            start_offset_mm=tuple(args.start_offset) if args.start_offset else None,
            min_start_y_mm=args.min_start_y)
    except ValueError as exc:
        fail(str(exc))

    label = "square-and-triangle samples" if ts.shape == "studio" else "squares"
    say(f"\nTest sheet: {len(ts.cells)} {label} of {ts.size_mm:g} mm on "
        f"{f'{w:g} x {h:g} mm stock' if args.stock else args.sheet}", style="bold")
    e = ts.extent()
    say(f"  occupies {e.w:.0f} x {e.h:.0f} mm from "
        f"({e.x + ts.start_shift_mm[0]:.0f}, {e.y + ts.start_shift_mm[1]:.0f}); {len(ts.stream):,} bytes")
    reg = ("on" if ts.registration else
           "off - put a blank offcut of the real stock on the mat")
    say(f"  registration: {reg}")
    for note in ts.notes:
        say(f"  {note}")
    say()
    for label, desc in ts.map_rows():
        say(f"  {label:7} {desc}")
    say("\nCut it, and WITHOUT ejecting the mat lift a corner of each square "
        "and\nsee which separated cleanly. Tune passes first, then force, "
        "then speed,\nthen depth.", style="dim")

    if args.out:
        folder = pathlib.Path(args.out)
        folder.mkdir(parents=True, exist_ok=True)
        proof = folder / "testcut-map.svg"
        testcut.write_proof(proof, ts, w, h)
        say(f"\nmap    {proof}", style="bold green")
        say("The map is labeled, so it is not a cut file.", style="dim")

    if args.dump:
        dump = pathlib.Path(args.dump)
        dump.write_bytes(ts.stream)
        say(f"stream {dump} ({len(ts.stream):,} bytes)", style="bold green")

    if args.dry_run:
        say("\nDry run: nothing sent.", style="bold")
        return 0

    try:
        tr = contextlib.nullcontext(link) if link else transport.open_transport(
            args.transport, device=ts.device, **options)
    except transport.TransportError as exc:
        say(f"\n{exc}", style="bold red")
        fail("Cannot connect to the cutter. Check the connection or pass --dry-run.")
    with tr as cutter:
        if cutter.can_read:
            state = cutter.status()
            say(f"\nCutter reports: {state}")
            reason = transport.not_ready_reason(state)
            if reason:
                fail(reason)
        if not args.yes and not ask_yes("\nCut the test sheet now?", "n"):
            say("Canceled.")
            return 0
        try:
            # Keep the link until the cutter has finished, as the windows do: let go behind the
            # last write, a Cameo 5 Alpha on Bluetooth LE stopped part-way through a job.
            sent = cutter.run(ts.steps, log=lambda m: say("  " + m), wait_done=cutter.can_read)
        except transport.TransportError as exc:
            fail(str(exc))
        say(f"Sent {sent:,} bytes.", style="bold green")
    return 0


# --------------------------------------------------------------------------
# calibrate
# --------------------------------------------------------------------------

MACHINE_STEPS = """
Machine calibration, as Silhouette Studio does it (stored in the cutter):

  1. cutline calibrate sheet --out cal.pdf    print it at 100 %
  2. cutline calibrate cut                    scans the marks, cuts 8 squares
  3. cutline calibrate offset --x DX --y DY   how far to move cuts (+ right/down, - left/up)
  4. cutline calibrate distance-cut           on a sheet aligned to the mat
  5. cutline calibrate distance --across MM --along MM
  6. Repeat 2-3 and 4-5: the readings should now be near zero."""


def cmd_calibrate(args):
    action = getattr(args, "cal_action", None)
    if action is not None:
        return {"show": _calibrate_show, "sheet": _calibrate_sheet, "cut": _calibrate_cut,
                "distance-cut": _calibrate_distance_cut, "offset": _calibrate_write,
                "distance": _calibrate_write, "reset": _calibrate_write}[action](args)
    dx, dy = config.cut_offset()
    if args.clear:
        config.save_cut_offset(0.0, 0.0)
        say("Calibration cleared.", style="bold green")
        return 0
    if args.x is None and args.y is None:
        say(f"\nCurrent calibration: {dx:+g}, {dy:+g} mm", style="bold")
        say("""
How to measure it, once per machine:

  1. cutline template --preset "Pen, no blade" ... and print the sheet.
  2. Put a pen in the holder and cut it. The pen draws where the blade
     would have come down.
  3. Measure how far to move the drawn outline onto the printed card edge.
     + moves cuts right (X) and down (Y); - moves them left and up.
  4. cutline calibrate --x <dx> --y <dy>

Corrects the fixed sensor-to-tool offset for this machine across all jobs.
Offsets do not fix print scaling errors. Verify 100% print scale first.""", style="dim")
        say(MACHINE_STEPS, style="dim")
        return 0
    nx = dx if args.x is None else args.x
    ny = dy if args.y is None else args.y
    if max(abs(nx), abs(ny)) > 5.0:
        warn(f"{nx:+g}, {ny:+g} mm is large for a machine offset. "
             f"Check print scale and mark settings first.")
    try:
        path = config.save_cut_offset(nx, ny)
    except ValueError as exc:
        fail(str(exc))
    say(f"Calibration set to {nx:+g}, {ny:+g} mm and saved to {path}",
        style="bold green")
    return 0


@contextlib.contextmanager
def _machine_link(args):
    """An open cutter that can hold a machine calibration."""
    from . import calibration
    with cut_connection(args) as (link, options):
        try:
            tr = contextlib.nullcontext(link) if link else transport.open_transport(args.transport, **options)
        except transport.TransportError as exc:
            fail(str(exc))
        with tr as cutter:
            errors = calibration.machine_errors(cutter.device, cutter.can_read)
            if errors:
                fail(errors[0])
            yield cutter


def _calibrate_show(args):
    from . import calibration
    with _machine_link(args) as cutter:
        try:
            current = calibration.read(cutter)
            across, along = (calibration.measured_distance(v) for v in (current.stretch_x, current.stretch_y))
        except (transport.TransportError, ValueError) as exc:
            fail(str(exc))
    say(f"\n{cutter.device.name}: {current.describe()}", style="bold")
    say(f"  Studio's rulers would read A-B {across:.1f} mm, 1-2 {along:.1f} mm.", style="dim")
    dx, dy = config.cut_offset()
    if dx or dy:
        warn(f"Cutline also adds its own offset of {dx:+g}, {dy:+g} mm to every job. "
             "Clear it with `cutline calibrate --clear` once the machine is calibrated.")
    return 0


def _calibration_sheet_size(args):
    return geometry.sheet(args.sheet).size(portrait=True)


def _calibration_options(args):
    options = dict(cutter=args.cutter or presets.DEFAULT_CUTTER, preset_name=args.preset or config.DEFAULT_PRESET,
                   force=getattr(args, "force", None), speed=getattr(args, "speed", None),
                   passes=getattr(args, "passes", None), blade_options=advanced_settings(args),
                   mat=args.mat, end_position=args.end_position, end_feed_mm=args.feed_mm)
    if getattr(args, "depth", None) is not None:
        options["depth"] = None if args.depth == -1 else args.depth
    return options


def _calibration_plan(args):
    from . import calibration
    w, h = _calibration_sheet_size(args)
    try:
        plan = calibration.build_calibration_job(w, h, **_calibration_options(args))
    except (ValueError, KeyError) as exc:
        fail(str(exc))
    if plan.blocked:
        for reason in plan.blocked:
            say(f"  {reason}", style="red")
        fail("The calibration cut did not verify.")
    return plan


def _calibrate_sheet(args):
    from . import calibration
    plan = _calibration_plan(args)
    calibration.write_calibration_sheet(args.out, plan)
    say(f"sheet  {args.out}", style="bold green")
    say(f"Print it on {args.sheet} portrait at 100 % (no fit-to-page), then run "
        "`cutline calibrate cut`.", style="dim")
    return 0


def _send_calibration_job(args, plan, prompt):
    from . import calibration
    errors = calibration.machine_errors(plan.device, True)
    if errors:
        fail(errors[0])
    if args.dump:
        pathlib.Path(args.dump).write_bytes(plan.stream)
        say(f"stream {args.dump} ({len(plan.stream):,} bytes)", style="bold green")
    if args.dry_run:
        say("\nDry run: nothing sent.", style="bold")
        return 0
    with cut_connection(args) as (link, options):
        try:
            tr = contextlib.nullcontext(link) if link else transport.open_transport(
                args.transport, device=plan.device, **options)
        except transport.TransportError as exc:
            say(f"\n{exc}", style="bold red")
            fail("Cannot connect to the cutter. Check the connection or pass --dry-run.")
        with tr as cutter:
            errors = calibration.machine_errors(cutter.device, cutter.can_read)
            if errors:
                fail(errors[0])
            if cutter.can_read:
                reason = transport.not_ready_reason(cutter.status())
                if reason:
                    fail(reason)
            if not args.yes and not ask_yes(f"\n{prompt}", "n"):
                say("Canceled.")
                return 0
            try:
                sent = cutter.run(plan.steps, log=lambda m: say("  " + m), wait_done=cutter.can_read)
            except transport.TransportError as exc:
                fail(str(exc))
            say(f"Sent {sent:,} bytes.", style="bold green")
    return 0


def _calibrate_cut(args):
    from . import calibration
    plan = _calibration_plan(args)
    say(f"\nCalibration cut: 8 squares on {args.sheet}, registration {plan.marks.describe()}",
        style="bold")
    say(f"Settings: {calibration.cut_summary(plan)}", style="dim")
    say("No standing offset is applied; this sheet measures the machine as it is.", style="dim")
    dx, dy = config.cut_offset()
    if dx or dy:
        warn(f"Cutline's own offset ({dx:+g}, {dy:+g} mm) is left out of this cut.")
    say("\nMeasure how far to move each square's right edge to the vertical line (+ right, - left) "
        "and its bottom edge to the horizontal line (+ down, - up). Then run\n"
        "  cutline calibrate offset --x <mean X> --y <mean Y>", style="dim")
    return _send_calibration_job(args, plan, "Load the printed calibration sheet face-up. Cut it now?")


def _calibrate_distance_cut(args):
    from . import calibration
    w, h = _calibration_sheet_size(args)
    try:
        lines, plan = calibration.build_distance_job(w, h, args.separation, **_calibration_options(args))
    except (ValueError, KeyError) as exc:
        fail(str(exc))
    if plan.blocked:
        for reason in plan.blocked:
            say(f"  {reason}", style="red")
        fail("The distance test lines did not verify.")
    say(f"\nDistance test: A and B {lines.separation:g} mm apart across the mat, "
        f"1 and 2 {lines.separation:g} mm apart along it.", style="bold")
    say(f"Settings: {calibration.cut_summary(plan)}", style="dim")
    say("Registration is off. Put a full sheet on the mat, aligned to its top-left corner.", style="dim")
    if args.out:
        calibration.write_distance_map(args.out, lines)
        say(f"map    {args.out}", style="bold green")
    say("\nMeasure A to B and 1 to 2, then run\n"
        f"  cutline calibrate distance --across <A-B> --along <1-2> --separation {lines.separation:g}",
        style="dim")
    return _send_calibration_job(args, plan, "Cut the distance test lines now?")


def _calibrate_write(args):
    from . import calibration
    with _machine_link(args) as cutter:
        try:
            current = calibration.read(cutter)
            readings = {key: getattr(args, key, None) for key in ("x", "y", "across", "along")}
            readings["separation"] = getattr(args, "separation", calibration.SEPARATION_MM)
            absolute = getattr(args, "absolute", False)
            target = calibration.target_for(current, args.cal_action, absolute=absolute, **readings)
        except (transport.TransportError, ValueError) as exc:
            fail(str(exc))
        errors = calibration.value_errors(target)
        if errors:
            fail(errors[0])
        say(f"\nStored now: {current.describe()}")
        say(f"Write:      {target.describe()}", style="bold")
        if target == current:
            say("Nothing to change.")
            # Adding 0 mm, or the distance that was cut, cannot take a stored value out again.
            if args.cal_action != "reset" and not absolute and calibration.target_for(
                    current, args.cal_action, absolute=True, **readings) != current:
                say("These are applied on top of what is stored. To replace what is stored, add --absolute.")
            return 0
        if args.dry_run:
            say(f"\nDry run: would send {', '.join(target.commands())}.", style="bold")
            return 0
        if not args.yes and not ask_yes("\nStore this in the cutter?", "n"):
            say("Canceled.")
            return 0
        try:
            got = calibration.write(cutter, target)
        except (transport.TransportError, ValueError) as exc:
            fail(str(exc))
    say(f"The cutter now holds {got.describe()} (read back).", style="bold green")
    return 0


# --------------------------------------------------------------------------
# materials
# --------------------------------------------------------------------------

def cmd_materials(args):
    from . import materials
    try:
        table = materials.by_name(args.file, args.cutter_class)
    except (FileNotFoundError, ValueError) as exc:
        fail(str(exc))
    say("\nSilhouette's own material settings", style="bold")
    say("from Studio's condition.csv. Force and speed are machine indices; "
        "depth is\nmillimeters of blade extension, which is the AutoBlade "
        "index divided by ten.", style="dim")
    say()
    say(f"  {'material':34} {'force':>5} {'speed':>5} {'pass':>4} "
        f"{'depth':>6} {'blade':>6}")
    say("  " + "-" * 64)
    for name in sorted(table):
        m = table[name]
        depth = f"{m.depth_mm:g}" if m.depth_mm is not None else "-"
        say(f"  {name[:34]:34} {m.force:>5} {m.speed:>5} {m.passes:>4} "
            f"{depth:>6} {m.blade_diameter_mm:>5.1f}")
    varies = materials.varies_by_cutter(args.file)
    say(f"\nIdentical across every cutter class except: "
        f"{', '.join(varies) or 'none'}.", style="dim")
    say("Coverstock is the heaviest paper in this table. "
        "For heavier stock, start with Coverstock and run a test cut.", style="dim")

    if args.save:
        try:
            m = table[args.save]
        except KeyError:
            fail(f"no material named {args.save!r}")
        from . import presets
        path = presets.save(presets.Preset(**materials.as_preset(m)))
        say(f"\nWrote {path}", style="bold green")
    return 0


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------

def show_device_diagnostics(cutter, firmware=True):
    from . import calibration
    values = dict(cutter.diagnostics())
    for label, value in values.items():
        if firmware or label != "Firmware":
            say(f"  {label}: {value}")
    if calibration.OFFSET_READ in values and calibration.STRETCH_READ in values:
        try:
            stored = calibration.from_replies(values[calibration.OFFSET_READ],
                                              values[calibration.STRETCH_READ])
        except ValueError:
            return
        say(f"  Machine calibration: {stored.describe()}")


def cmd_status(args):
    options = connection_options(args)
    if args.transport in bluetooth.BLUETOOTH_MODES:
        from . import ble, rfcomm
        label = bluetooth.BLUETOOTH_MODES[args.transport]
        scanner = ble if args.transport == "ble" else rfcomm
        try:
            if args.bluetooth_id or args.bluetooth_name or args.diagnostics:
                with transport.open_transport(args.transport, device=(
                        graphtec.device_by_name(args.cutter) if args.cutter else None), **options) as cutter:
                    say(f"{cutter.device.name} ({cutter.identifier}): {cutter.status_with_tools()}")
                    say(f"  Firmware: {cutter.firmware_version()}")
                    if args.diagnostics:
                        show_device_diagnostics(cutter, firmware=False)
            else:
                devices = scanner.discover(include_all=args.all_bluetooth)
                for address, name in devices:
                    say(f"{address}  {name or 'Unnamed device'}")
                if not devices:
                    say(f"No Silhouette cutter found over {label}.")
        except (transport.TransportError, ValueError, KeyError) as exc:
            fail(str(exc))
        return 0
    if args.all_bluetooth:
        fail("--all-bluetooth requires --transport ble or --transport bluetooth.")

    say("\nCutter", style="bold")
    found = transport.find_devices()
    if found:
        for dev, how in found:
            say(f"  {dev.name} ({dev.usb_id}) - {how}", style="bold green")
    else:
        say("  no Silhouette cutter on the USB bus", style="yellow")
        say(f"  looked for: "
            f"{', '.join(sorted({d.usb_id for d in graphtec.DEVICES}))}",
            style="dim")

    say("\nTransports", style="bold")
    try:
        import usb.core  # noqa: F401
        say("  pyusb      available")
    except ImportError:
        say("  pyusb      not installed (required for registration scans)", style="yellow")
    lp = [p for p in (f"/dev/usb/lp{i}" for i in range(4))
          if pathlib.Path(p).exists()]
    say(f"  usblp      {', '.join(lp) if lp else 'no /dev/usb/lp* nodes'}")
    if sys.platform == "win32":
        win_printers = transport._windows_usbprint_devices()
        say(f"  usbprint   {len(win_printers)} device(s)" if win_printers else "  usbprint   no matching devices")
    say("  file       always available (--dry-run)")

    if found:
        say("\nLive status", style="bold")
        try:
            with transport.open_transport(args.transport) as t:
                say(f"  {t.name}: {t.status_with_tools()}")
                if args.diagnostics:
                    show_device_diagnostics(t)
        except transport.TransportError as exc:
            say(f"  could not open the cutter: {exc}", style="yellow")

    if debug_log.enabled() and debug_log.log_path() is not None:
        say(f"\nDebug log: {debug_log.log_path()}", style="dim")

    return 0


# --------------------------------------------------------------------------
# cut
# --------------------------------------------------------------------------

def _resume_on_enter():
    """Pause and Resume for a layer's Pause after cutting: Enter resumes, end of input cancels. The run
    loop has already logged why it stopped."""
    import threading

    def changed():
        if control.state == "paused":
            threading.Thread(target=wait, daemon=True).start()

    def wait():
        try:
            input("  Press Enter to resume. ")
        except EOFError:
            control.cancel()
            return
        control.toggle_pause()

    control = transport.CutControl(changed)
    return control


def cmd_cut(args):
    with cut_connection(args) as (link, options):
        return _cut(args, link, options)


def _cut(args, link, options):
    from . import bundle, sheet as sheet_mod
    matched = row = report = None
    try:
        if args.source and pathlib.Path(args.source).suffix.lower() == '.zip':
            if args.no_registration:
                fail('A matched print bundle ZIP requires registration.')
            matched = bundle.load(args.source)
            row = matched.row(args.bundle_sheet)
            j = build_from_args(args, matched, row)
            report, _ = matched.measure(row, j.marks, sheet_mod.DEFAULT_DPI)
            problems = report.problems(j.grid.sheet_w_mm, j.grid.sheet_h_mm)
            if problems:
                fail('PDF registration check failed; nothing was sent.\n' + '\n'.join(problems))
            say(f"Matched sheet {row['sheet']} with PDF front page {row['frontPage']}.")
            say(matched.mat_placement())
        else:
            j = build_from_args(args)
    except (ValueError, bundle.BundleError) as exc:
        fail(str(exc))
    show_summary(j)
    show_checks(j)

    if j.blocked:
        say()
        for reason in j.blocked:
            say(f"  {reason}", style="bold red")
        fail("Job blocked by the checks above. Nothing was sent.")

    if args.dump:
        path = pathlib.Path(args.dump)
        path.write_bytes(j.stream)
        say(f"\nStream written to {path} ({len(j.stream):,} bytes).",
            style="bold green")

    if args.dry_run:
        if j.warnings:
            # Never the all-clear when a warning stands (such as marks never cut-tested).
            count = len(j.warnings)
            say(f"\nDry run: passed with {count} warning{'s' if count > 1 else ''} above. "
                "Nothing sent.", style="bold yellow")
        else:
            say("\nDry run passed; nothing was sent.", style="bold")
        return 0

    known_tested = config.tested_presets()
    used_presets = (dict.fromkeys(group.preset.name for group in j.action_groups
                                  if not config.is_preset_tested(group.preset, known_tested))
                    if j.action_groups
                    else {j.preset.name: None} if not config.is_preset_tested(j.preset, known_tested) else {})
    for name in used_presets:
        warn(f"The {name} preset needs a hardware test on this stock.")

    try:
        connection = contextlib.nullcontext(link) if link else transport.open_transport(
            args.transport, device=j.device, **options)
    except transport.TransportError as exc:
        say(f"\n{exc}", style="bold red")
        fail("Cannot connect to the cutter. Check the connection or pass --dry-run.")

    with connection as t:
        if args.transport in bluetooth.BLUETOOTH_MODES:
            say(f"\nBluetooth target: {j.device.name} ({t.identifier})")
        if t.can_read:
            try:
                state = t.status()
            except transport.TransportError as exc:
                fail(str(exc))
            say(f"\nCutter reports: {state}")
            reason = transport.not_ready_reason(state)
            if reason:
                fail(reason)
        if j.registration and not j.auto_search:
            say("\nPosition the cutter head over the first mark before starting the scan.")
        prompt = "Register and cut now?" if j.registration else "Cut now?"
        if not args.yes and not ask_yes(f"\n{prompt}", "n"):
            say("Canceled; nothing was cut.")
            return 0
        say("\nRunning...", style="bold")
        plan = _plan(j)
        try:
            sent = t.run(plan, log=lambda m: say("  " + m), wait_done=args.wait_done or t.can_read,
                         control=_resume_on_enter() if any(step.kind == "pause" for step in plan) else None)
        except transport.RegistrationFailed as exc:
            notes = j.registration_notes(report, matched.near_marks(row) if matched else None)
            notes.append("Check that the printed front is at 100% scale and all marks are visible.")
            notes.append("Commands sent before the reply (one write per line)")
            notes.extend(j.registration_writes())
            fail("\n".join([str(exc), *notes]))
        except transport.TransportError as exc:
            fail(str(exc))
        say(f"Sent {sent:,} bytes.", style="bold green")
        if j.copies and j.copies.sheet < j.copies.sheets:
            say(f"Sheet {j.copies.sheet} of {j.copies.sheets}. Load the next sheet, then run this again with "
                f"--copy-sheet {j.copies.sheet + 1}.")
    return 0


def _plan(j):
    """The exact write/read plan built and verified for this job."""
    return j.steps


def cmd_pack(args):
    from . import twomf
    if not args.output.lower().endswith(".2mf"):
        fail("Name the output file .2mf.")
    cutter = _material_cutter(args.cutter)
    try:
        if args.design.lower().endswith(".studio3"):
            studio3, project = pathlib.Path(args.design).read_bytes(), None
        elif args.design.lower().endswith(".stencilcraft"):
            # Packed byte for byte; the layers Cutline wrote into it bring their materials.
            studio3, project = twomf.design_parts(pathlib.Path(args.design))
        else:   # a Cutline design: its layers and the materials they cut with travel too
            from . import editor_model
            studio3, project = None, editor_model.load_project(pathlib.Path(args.design))
        chosen = [presets.get(name, cutter) for name in args.material] + twomf.layer_materials(project, cutter)
        if not chosen:
            fail("Name a material with --material, or give the design's layers materials.")
        twomf.write(args.output, studio3, chosen, chosen[0].name, project, cutter=cutter)
    except KeyError as exc:
        fail(exc.args[0])
    except (OSError, ValueError) as exc:
        fail(str(exc))
    say(f"Wrote {args.output} with {', '.join(dict.fromkeys(preset.name for preset in chosen))}.")
    return 0


def cmd_export_studio3(args):
    from . import editor_model, studio3_export
    if not args.output.lower().endswith(".studio3"):
        fail("Name the output file .studio3.")
    try:
        project = editor_model.load_project(pathlib.Path(args.design))
        data, notes = studio3_export.document(project)
        studio3_export.save(args.output, data)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    say(f"Wrote {args.output}.")
    for note in notes:
        say(f"  {note}", style="dim")
    return 0


def cmd_export(args):
    """Write a design as a StencilCraft document, with its kerf set as asked."""
    import dataclasses
    from . import editor_model
    source, output = pathlib.Path(args.design), pathlib.Path(args.output)
    if output.suffix.lower() != ".stencilcraft":
        fail("Name the output file .stencilcraft.")
    if source.suffix.lower() not in (".scc-template", ".stencilcraft"):
        fail("Export a Cutline design (.scc-template) or a StencilCraft document.")
    try:
        project, notes = editor_model.open_design(source)
        kerf = project.kerf or editor_model.Kerf()
        changes = {key: value for key, value in (("width_mm", args.kerf), ("join", args.kerf_join),
                                                 ("limit", args.kerf_limit), ("apply", args.kerf_apply))
                   if value is not None}
        if changes:
            kerf = dataclasses.replace(kerf, **changes)
            if problem := kerf.problem():
                fail(problem)
            project = dataclasses.replace(project, kerf=kerf)
        written = editor_model.save_design(output, project)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    say(f"Wrote {output}" + (f" with {project.kerf.describe()}"
                             + (", applied when cut" if project.kerf.apply else ", not applied")
                             if project.kerf else "") + ".")
    for note in [*filter(None, notes.split("\n")), *(written or ())]:
        warn(note)
    return 0


def cmd_tile(args):
    """Split a design into tiled millimeter SVGs with overlap guides and marks."""
    from . import importer, tiling

    spec = tiling.TileSpec(
        tile_width_mm=args.tile_width,
        tile_height_mm=args.tile_height,
        overlap_mm=args.overlap,
        mark_arm_mm=args.mark_arm,
    )
    try:
        tiling._validate_spec(spec)
    except ValueError as exc:
        fail(str(exc))

    try:
        im = importer.load(args.design)
    except (importer.ImportError_, OSError) as exc:
        fail(str(exc))

    try:
        pages = tiling.tile_paths(im.paths, spec)
    except ValueError as exc:
        fail(str(exc))

    out_dir = pathlib.Path(args.out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        pad = max(2, len(str(len(pages))))
        for idx, page in enumerate(pages, start=1):
            tiling.tile_to_svg(page, out_dir / f"tile-{idx:0{pad}d}.svg")
    except OSError as exc:
        fail(str(exc))

    cols = (max(p.col for p in pages) + 1) if pages else 0
    rows = (max(p.row for p in pages) + 1) if pages else 0
    say(f"Wrote {len(pages)} tile(s) ({cols} x {rows} grid) to {out_dir}")
    return 0


def cmd_library(args):
    try:
        return _library(args)
    except ValueError as exc:   # an unusable name, design or archive
        fail(str(exc))


def _library(args):
    from . import library, editor_model
    action = getattr(args, "lib_action", None) or "list"
    if action == "list":
        entries = library.list_entries(query=getattr(args, "query", "") or "",
                                       category=getattr(args, "category", "") or "")
        if not entries:
            print("No designs found in the library.")
            return 0
        for entry in entries:
            tags = f" [{', '.join(entry.tags)}]" if entry.tags else ""
            print(f"• {entry.name} ({entry.category}){tags} - {entry.shapes_count} shape(s), {entry.width:.1f}x{entry.height:.1f} mm")
        return 0
    elif action == "save":
        path = pathlib.Path(args.file)
        if not path.is_file():
            fail(f"File not found: {path}")
        project = editor_model.load_project(path)
        saved = library.save_to_library(args.name, project, category=getattr(args, "category", "") or "User Designs")
        print(f"Saved {args.name!r} to library: {saved.name}")
        return 0
    elif action == "delete":
        if library.delete_entry(args.name):
            print(f"Deleted {args.name!r} from library.")
            return 0
        fail(f"Design {args.name!r} not found in library.")
    elif action == "export":
        target = library.export_library(pathlib.Path(args.target))
        print(f"Exported library to {target}")
        return 0
    elif action == "import":
        count = library.import_library(pathlib.Path(args.source))
        print(f"Imported {count} design(s) into library.")
        return 0
    return 0


# --------------------------------------------------------------------------
# gui
# --------------------------------------------------------------------------

def cmd_debug_log(args):
    if args.stdout:
        print(debug_log.format_report(extra={"Frontend": "cli"}))
        return 0
    saved = debug_log.save_report(args.out, extra={"Frontend": "cli"})
    say(f"Debug log saved to {saved}", style="bold green")
    return 0


def cmd_setup_usb(args):
    from . import linux_usb
    if args.print_rules:
        sys.stdout.write(linux_usb.udev_rules_text())
        return 0
    if args.print_command:
        print(linux_usb.manual_setup_command())
        return 0
    method = "pkexec" if args.gui else "sudo"
    if linux_usb.in_flatpak():
        say(linux_usb.MANUAL_DIALOG_BODY, style="yellow")
        print()
        print(linux_usb.manual_setup_command())
        return 1
    result = linux_usb.install_udev_rules(method=method)
    if result.status == "installed":
        say(result.message, style="bold green")
        return 0
    if result.status == "canceled":
        say(result.message, style="yellow")
        return 1
    fail(result.message)


def cmd_gui(args):
    return launch_gui(args.frontend, args.argv)


def launch_gui(frontend="auto", argv=None):
    frontends = {"qt": ".qt_gui", "gtk": ".gui"}
    if frontend == "auto":
        desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
        order = ("gtk", "qt") if "gnome" in desktops else ("qt", "gtk")
    else:
        order = (frontend,)
    failures = []
    for choice in order:
        try:
            module = import_module(frontends[choice], __package__)
        except (ImportError, ValueError) as exc:
            # PyGObject raises ValueError when a requested typelib is missing.
            failures.append(str(exc))
        else:
            return module.main(argv)
    requirements = {
        "qt": "The Qt frontend needs PySide6 with Qt Widgets.",
        "gtk": "The GTK frontend needs GTK4 and libadwaita.",
        "auto": "Install PySide6 for the Qt frontend or GTK4 and libadwaita for the GTK frontend.",
    }
    fail(" ".join([requirements[frontend], *failures]))


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(
        prog="cutline",
        description="Design, print and cut with Silhouette cutters.")
    p.add_argument("--debug", action="store_true",
                   help="write verbose troubleshooting logs to disk and stderr")
    p.add_argument("--log-file", metavar="PATH",
                   help="write debug logs to this file")
    sub = p.add_subparsers(dest="command")

    t = sub.add_parser("template", help="write the SVG / DXF / proof")
    common_layout_args(t)
    common_cut_args(t)
    t.add_argument("--name", help="file stem (default: describes the layout)")
    t.add_argument("--out", help="output directory")
    t.add_argument("--no-proof", action="store_true")
    t.set_defaults(func=cmd_template)

    la = sub.add_parser("layouts", help="what fits on what")
    la.add_argument("--card", default=config.DEFAULT_CARD)
    la.add_argument("--all-sheets", action="store_true",
                    help="include sizes the card stock is not sold in")
    la.set_defaults(func=cmd_layouts)

    pr = sub.add_parser("presets", help="blade presets and their provenance; export and import saved presets")
    pr.add_argument("name", nargs="*",
                    help="a preset to show; with --export, the saved presets to write (default: all of them)")
    pr.add_argument("--cutter", help="cutter model whose material list to use (default: Cameo 4)")
    files_group = pr.add_mutually_exclusive_group()
    files_group.add_argument("--export", dest="export_file", metavar="FILE",
                             help="write saved presets to a presets file")
    files_group.add_argument("--import", dest="import_file", metavar="FILE",
                             help="add the presets in a presets file; saved presets are not changed")
    pr.set_defaults(func=cmd_presets)

    pps = sub.add_parser("print-settings",
                         help="the print layout settings that produce a sheet "
                              "this can cut, eight up")
    pps.add_argument("--sheet", default=config.DEFAULT_SHEET,
                     choices=[n for n, v in sorted(geometry.SHEETS.items())
                              if v.stocked])
    pps.set_defaults(func=cmd_print_settings)

    im = sub.add_parser("import",
                        help="read an SVG, DXF, GSD, Studio3, StencilCraft or embroidery file and report what is in it")
    im.add_argument("file")
    im.add_argument("--svg-page", type=int, metavar="N",
                    help="select a page in an Inkscape SVG (starting at 1)")
    im.add_argument("--list-groups", choices=("line", "fill", "layer"),
                    help="list keys for use with cut --send-by and --group")
    im.add_argument("-v", "--verbose", action="store_true",
                    help="list every path")
    im.set_defaults(func=cmd_import)

    cs = sub.add_parser("check-sheet",
                        help="measure a PDF and check its "
                             "registration marks are where the template "
                             "expects")
    cs.add_argument("file", help="PDF or matched print bundle ZIP to inspect")
    cs.add_argument("--bundle-sheet", type=int, help="sheet number in a print bundle ZIP")
    cs.add_argument("--page", type=int, default=1, help="page number for standalone PDFs")
    cs.add_argument("--dpi", type=int, default=200)
    cs.add_argument("--tolerance", type=float, default=0.5, metavar="MM")
    common_layout_args(cs)
    common_cut_args(cs)
    cs.set_defaults(func=cmd_check_sheet)

    tc = sub.add_parser("testcut",
                        help="cut one test shape per settings combination")
    stock = tc.add_mutually_exclusive_group()
    stock.add_argument("--sheet", default=config.DEFAULT_SHEET,
                       choices=sorted(geometry.SHEETS))
    stock.add_argument("--stock", type=float, nargs=2, metavar=("WIDTH", "HEIGHT"),
                       help="size in mm of the blank piece on the mat, for a cutter narrower than "
                            "every named sheet")
    tc.add_argument("--landscape", action="store_true")
    tc.add_argument("--cutter")
    tc.add_argument("--preset", default=config.DEFAULT_PRESET,
                    help="the baseline; any axis you do not vary keeps its "
                         "value from here")
    tc.add_argument("--force", type=_number_list, help="comma-separated, e.g. 25,29,33")
    tc.add_argument("--speed", type=_number_list, help="comma-separated")
    tc.add_argument("--passes", type=_number_list, help="comma-separated")
    advanced_cut_args(tc)
    media_handling_args(tc)
    tc.add_argument("--depth", type=_number_list, help="comma-separated, AutoBlade only")
    tc.add_argument("--shape", choices=testcut.TEST_SHAPES, default="square",
                    help="a plain square or Studio's square-and-triangle cut")
    tc.add_argument("--size", type=float, metavar="MM",
                    help="sample width (default 15 mm for square or 10 mm for Studio)")
    tc.add_argument("--gap", type=float, default=5.0, metavar="MM")
    tc.add_argument("--margin", type=float, default=15.0, metavar="MM")
    tc.add_argument("--cols", type=int, default=0)
    tc.add_argument("--registration", action="store_true",
                    help="scan for marks first; off by default, because a "
                         "settings test should use a blank offcut")
    start_shift_args(tc)
    connection_args(tc)
    tc.add_argument("--out", help="also write a labeled map SVG here")
    tc.add_argument("--dump", metavar="PATH")
    tc.add_argument("--dry-run", action="store_true")
    tc.add_argument("-y", "--yes", action="store_true")
    tc.set_defaults(func=cmd_testcut)

    cal = sub.add_parser("calibrate",
                         help="the standing blade-vs-sensor offset")
    cal.add_argument("--x", type=float, help="mm to move cuts right (negative moves left)")
    cal.add_argument("--y", type=float, help="mm to move cuts down (negative moves up)")
    cal.add_argument("--clear", action="store_true")
    cal.set_defaults(func=cmd_calibrate, cal_action=None)
    machine = cal.add_subparsers(dest="cal_action", metavar="STEP",
                                 help="calibration stored in the cutter")

    def sheet_args(mp, separation=False):
        mp.add_argument("--sheet", default=config.DEFAULT_SHEET, choices=sorted(geometry.SHEETS))
        # When not given, calibration.py chooses: Return to Origin, or Feed with --feed-mm.
        common_cut_args(mp, end_position=None, end_help=(
            "return to origin (start, the default for calibration) or feed past the cut (below); "
            "--feed-mm alone feeds"))
        if separation:
            mp.add_argument("--separation", type=float, default=200.0, metavar="MM",
                           help="distance between the test lines (Studio uses 200 mm)")

    def link_args(mp):
        connection_args(mp)
        mp.add_argument("--cutter")
        mp.add_argument("--dry-run", action="store_true")
        mp.add_argument("-y", "--yes", action="store_true")

    mp = machine.add_parser("show", help="read the values stored in the cutter")
    connection_args(mp)
    mp.add_argument("--cutter")
    mp.set_defaults(dry_run=False)
    mp = machine.add_parser("sheet", help="write the calibration sheet to print")
    sheet_args(mp)
    mp.add_argument("--out", required=True, help="PDF to print at 100 %% (or a .svg)")
    mp = machine.add_parser("cut", help="scan the printed sheet and cut the calibration squares")
    sheet_args(mp)
    connection_args(mp)
    mp.add_argument("--dump", metavar="PATH")
    mp.add_argument("--dry-run", action="store_true")
    mp.add_argument("-y", "--yes", action="store_true")
    mp = machine.add_parser("distance-cut", help="cut Studio's A-B and 1-2 test lines")
    sheet_args(mp, separation=True)
    connection_args(mp)
    mp.add_argument("--out", help="also write a labeled map SVG here")
    mp.add_argument("--dump", metavar="PATH")
    mp.add_argument("--dry-run", action="store_true")
    mp.add_argument("-y", "--yes", action="store_true")
    mp = machine.add_parser("offset", help="store a cut position shift in the cutter")
    mp.add_argument("--x", type=float, help="mm to move cuts right (negative moves left)")
    mp.add_argument("--y", type=float, help="mm to move cuts down (negative moves up)")
    mp.add_argument("--absolute", action="store_true",
                   help="replace the stored offset with this value (matches Studio's ruler)")
    link_args(mp)
    mp = machine.add_parser("distance", help="store the measured distances between the test lines")
    mp.add_argument("--across", type=float, metavar="MM", help="measured from A to B")
    mp.add_argument("--along", type=float, metavar="MM", help="measured from 1 to 2")
    mp.add_argument("--separation", type=float, default=200.0, metavar="MM")
    mp.add_argument("--absolute", action="store_true",
                   help="ignore the stretch already stored, as Studio's ruler does")
    link_args(mp)
    mp = machine.add_parser("reset", help="set the cutter's calibration back to zero")
    link_args(mp)

    es = sub.add_parser("export-studio3", help="save a Cutline design as a Silhouette Studio .studio3 file")
    es.add_argument("design", help="the Cutline design (.scc-template)")
    es.add_argument("output", help="the .studio3 file to write")
    es.set_defaults(func=cmd_export_studio3)

    pk = sub.add_parser("pack", help="save a design and its materials as one .2mf file")
    pk.add_argument("design", help="the .studio3 or .stencilcraft design, or a Cutline design whose layers carry "
                                   "their materials")
    pk.add_argument("output", help="the .2mf file to write")
    pk.add_argument("--material", action="append", default=[],
                    help="a material to include; repeat for more. The first is selected when the file is opened. "
                         "A Cutline design's layer materials are added")
    pk.add_argument("--cutter", help="cutter whose materials to look in (default: Cameo 4)")
    pk.set_defaults(func=cmd_pack)

    ex = sub.add_parser("export", help="write a design as a StencilCraft document (.stencilcraft)")
    ex.add_argument("design", help="a Cutline design (.scc-template) or a StencilCraft document")
    ex.add_argument("output", help="the .stencilcraft file to write")
    ex.add_argument("--kerf", type=float, metavar="MM", help="set the kerf width kept with the design")
    ex.add_argument("--kerf-join", choices=("miter", "round", "bevel"), help="set the kerf's corner join")
    ex.add_argument("--kerf-limit", type=float, metavar="N", help="set the kerf's miter corner limit")
    ex.add_argument("--kerf-apply", action=argparse.BooleanOptionalAction, default=None,
                    help="whether cuts are compensated for the kerf")
    ex.set_defaults(func=cmd_export)

    tl = sub.add_parser("tile", help="split a design into tiled millimeter SVGs")
    tl.add_argument("design", help="the design file to tile")
    tl.add_argument("out_dir", help="directory to write tile-01.svg, ... into")
    tl.add_argument("--tile-width", type=float, required=True, metavar="MM",
                    help="tile width in millimeters")
    tl.add_argument("--tile-height", type=float, required=True, metavar="MM",
                    help="tile height in millimeters")
    tl.add_argument("--overlap", type=float, default=0.0, metavar="MM",
                    help="overlap between adjacent tiles in millimeters (default: 0)")
    tl.add_argument("--mark-arm", type=float, default=5.0, metavar="MM",
                    help="arm length in millimeters of the corner brackets, a guide for the eye that "
                         "the cutter cannot register on (default: 5)")
    tl.set_defaults(func=cmd_tile)

    ma = sub.add_parser("materials",
                        help="Silhouette's own material settings, read from "
                             "a Studio installation")
    ma.add_argument("--file", help="path to a Studio condition.csv")
    ma.add_argument("--cutter-class", default="",
                    help="prefer rows for this cutter class, e.g. cc300-20")
    ma.add_argument("--save", metavar="MATERIAL",
                    help="save that material as a preset")
    ma.set_defaults(func=cmd_materials)

    st = sub.add_parser("status", help="cutter and transports")
    connection_args(st)
    st.add_argument("--cutter", help="firmware model override")
    st.add_argument("--all-bluetooth", action="store_true", help="include unnamed and unrecognized devices")
    st.add_argument("--diagnostics", action="store_true", help="query firmware and calibration data")
    st.set_defaults(func=cmd_status)

    c = sub.add_parser("cut", help="register and cut")
    common_layout_args(c, bundles=True)
    common_cut_args(c)
    c.add_argument("--send-by", choices=actions.SEND_MODES, default=None,
                   help="send everything together or group by line color, fill color, or layer")
    c.add_argument("--group", action="append", default=[], metavar="GROUP=PRESET",
                   help="enable a group in send order. Use GROUP=2:PRESET for holder 2, and end with "
                        "@force=7,speed=3,depth=4,passes=2 to set any of those over the preset")
    connection_args(c)
    c.add_argument("--dry-run", action="store_true",
                   help="build and check the job, send nothing")
    c.add_argument("--bundle-sheet", type=int, help="sheet number in a print bundle ZIP")
    c.add_argument("--dump", metavar="PATH",
                   help="also write the raw stream to a file")
    c.add_argument("--manual-registration", action="store_true",
                   help="position the tool head over the first mark manually before scanning")
    c.add_argument("--scan-offset", type=float, nargs=2, default=None, metavar=("RIGHT", "DOWN"),
                   help="shift mark scan start right and down in mm for this cut "
                        f"({graphtec.SCAN_OFFSET_MM.low:g} to {graphtec.SCAN_OFFSET_MM.high:g}; "
                        "default: Scan start offset saved in Send)")
    c.add_argument("--no-registration", action="store_true",
                   help="cut without registering. Only for a blank sheet.")
    start_shift_args(c)
    c.add_argument("--wait-done", action="store_true",
                   help="kept for scripts: a cut already waits for the cutter to report ready")
    c.add_argument("-y", "--yes", action="store_true")
    c.set_defaults(func=cmd_cut)

    g = sub.add_parser("gui", help="open the window")
    g.add_argument("--frontend", choices=("auto", "qt", "gtk"), default="auto",
                   help="auto prefers GTK on GNOME and Qt elsewhere")
    g.add_argument("argv", nargs="*")
    g.set_defaults(func=cmd_gui)

    dl = sub.add_parser("debug-log", help="save a troubleshooting report with USB, Bluetooth, and recent logs")
    dl.add_argument("--out", metavar="PATH", help="write the report to this file")
    dl.add_argument("--stdout", action="store_true", help="print the report to standard output")
    dl.set_defaults(func=cmd_debug_log)

    usb_setup = sub.add_parser("setup-usb", help="install Linux USB permission (udev) rules for Silhouette cutters")
    usb_setup.add_argument("--print-rules", action="store_true", help="print the udev rules and exit")
    usb_setup.add_argument("--print-command", action="store_true", help="print the manual setup command and exit")
    usb_setup.add_argument("--gui", action="store_true", help="prompt for administrator permission via pkexec")
    usb_setup.set_defaults(func=cmd_setup_usb)

    lib = sub.add_parser("library", help="offline design library")
    lib_subs = lib.add_subparsers(dest="lib_action")
    lib_list = lib_subs.add_parser("list", help="list saved designs")
    lib_list.add_argument("--query", "-q", default="", help="search term")
    lib_list.add_argument("--category", "-c", default="", help="category filter")

    lib_save = lib_subs.add_parser("save", help="save a template project to the library")
    lib_save.add_argument("name", help="display title")
    lib_save.add_argument("file", help="path to .scc-template project file")
    lib_save.add_argument("--category", "-c", default="User Designs", help="category")

    lib_del = lib_subs.add_parser("delete", help="remove a design from the library")
    lib_del.add_argument("name", help="design name or id")

    lib_exp = lib_subs.add_parser("export", help="export designs to a zip archive")
    lib_exp.add_argument("target", help="target zip file")

    lib_imp = lib_subs.add_parser("import", help="import designs from a zip archive")
    lib_imp.add_argument("source", help="source zip file")
    lib.set_defaults(func=cmd_library)

    args = p.parse_args(argv)
    if getattr(args, "pass_stage", None):
        try:
            _pass_stage_settings(args)  # reject conflicting options before opening a cutter connection
        except ValueError as exc:
            p.error(f"--pass-stage: {exc}")
    debug_log.configure(debug=args.debug, log_file=args.log_file, to_stderr=args.debug)
    try:
        _native.require()
    except _native.NativeMissing as error:
        print(f"cutline: {error}", file=sys.stderr)
        return 1
    if not getattr(args, "func", None):
        # The launcher can also be called from an SSH session or a TTY.
        import os
        if not any(os.environ.get(key) for key in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")):
            p.print_help()
            return 0
        return launch_gui()
    try:
        return args.func(args)
    except (OSError, transport.TransportError, geometry.UnknownName) as exc:
        fail(str(exc))
    except KeyboardInterrupt:
        say("Interrupted.", style="bold yellow")
        return 130


if __name__ == "__main__":
    sys.exit(main())
