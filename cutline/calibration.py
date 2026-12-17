"""Machine calibration: Silhouette Studio's Calibration and Distance Adjustment.

Studio keeps both corrections inside the cutter, not on the computer. On a
Cameo 4 (firmware 1.20) with Studio 5.0.556.1, each ruler move wrote straight
to the machine (USB capture, 2026-11-29; docs/studying-studio.md):

* Calibration, the X and Y rulers: ``TB72,<y>,<x>`` in 0.05 mm steps, signed
  as the rulers are (right and down positive). Read back with ``TB71``.
* Distance Adjustment, A–B across the mat and 1–2 along it:
  ``FB<y>,<x>`` in 0.01 % steps, ``round((200 / measured - 1) * 10000)``.
  Read back with ``FA``.

Neither write is answered; the next status poll reports busy for a moment.
Studio's preference files did not change, and Studio read both queries on
reconnecting and showed the stored values, so the cutter is the record.

Physical cut check (Cameo 4, firmware 1.20, 2026-12-04): storing X -0.50 mm
(``TB72,0,-10``) shifted cuts further to the left on paper, so positive
``TB72`` X shifts cuts right and negative shifts cuts left. Y (the first
``TB72`` argument) and Distance Adjustment (``FB``) have not yet been
confirmed on paper. The sheets below measure any remaining shift with the
stored correction already in place, and a second sheet after writing checks
that it landed on the line.

The cut sheets are Cutline's own geometry, built through `job.build` so the
usual decoding, measurement and liveness checks apply. Studio's own
calibration cut and test-line job were not captured (they need a blade in
Tool 1 and a printed page); Studio's calibration also starts from moving the
blade to a printed cross by hand, which Cutline replaces with the
registration marks a Print & Cut job uses.
"""

from __future__ import annotations

import dataclasses
import math
import re
import time
from xml.sax.saxutils import escape as xml_escape

from . import cutters, geometry, graphtec, importer, regmarks, template
from .desktop_help import MACHINE_CALIBRATION

OFFSET_WRITE = "TB72"      # captured: TB72,<y>,<x>
OFFSET_READ = "TB71"       # captured reply: "    0,   10"
STRETCH_WRITE = "FB"       # captured: FB<y>,<x>
STRETCH_READ = "FA"        # captured reply: "    0,  -50"

OFFSET_STEP_MM = 0.05      # one TB72 unit; 0.50 mm was sent as 10
STRETCH_STEP = 0.0001      # one FB unit, 0.01 %; 201.0 mm was sent as -50
OFFSET_LIMIT_MM = 2.0      # Studio's calibration rulers span -2..+2 mm
DISTANCE_SPREAD = 0.02     # Studio's distance rulers span 196..204 mm for 200 mm
STRETCH_LIMIT = 204        # round((200 / 196 - 1) * 10000), the ruler's end
SEPARATION_MM = 200.0      # Studio's A–B and 1–2 distance on a full page

# Studio offers Calibration and Distance Adjustment on the Cameo 4 and Cameo 5
# families. The commands were captured on a Cameo 4 (2026-11-29); every write
# is read back and refused if the cutter reports anything else.
CALIBRATING_MODELS = frozenset({
    "Silhouette Cameo 4", "Silhouette Cameo 4 Plus", "Silhouette Cameo 4 Pro",
    "Silhouette Cameo 5", "Silhouette Cameo 5 Plus",
    "Silhouette Cameo 5 Alpha", "Silhouette Cameo 5 Alpha Plus",
})


def can_calibrate(device) -> bool:
    return device is not None and device.name in CALIBRATING_MODELS

# Calibration sheet. Studio's page prints crosses 40 mm across with 0.5 mm
# lines and a square in each upper-left quadrant (calibration_c.studio3).
CROSS_ARM_MM = 20.0
CROSS_LINE_MM = 0.5
SQUARE_MM = 15.0
TICK_MM = 10.0
# Rulers on each cross, read against the cut square's edges: ticks every
# 0.5 mm within ±3 mm of the center and every 1 mm out to ±5 mm, longer at
# whole millimeters and longest at 5 mm. Studio's readings span ±2 mm.
RULER_FINE_MM, RULER_END_MM, RULER_TICK_W_MM = 3.0, 5.0, 0.1
RULER_TICK_MM = {0.5: 0.8, 1: 1.4, 5: 2.4}
RULER_CLEARANCE_MM = 0.15  # between the X and Y ticks in the lower-right quadrant
EDGE_MM = 5.0              # keep test lines at least this far inside the sheet


@dataclasses.dataclass(frozen=True)
class MachineCalibration:
    """The values stored in the cutter, in its own units."""

    offset_x: int = 0
    offset_y: int = 0
    stretch_x: int = 0
    stretch_y: int = 0

    @property
    def offset_mm(self) -> tuple[float, float]:
        return (round(self.offset_x * OFFSET_STEP_MM, 3), round(self.offset_y * OFFSET_STEP_MM, 3))

    @property
    def stretch_percent(self) -> tuple[float, float]:
        return (self.stretch_x / 100, self.stretch_y / 100)

    @property
    def is_zero(self) -> bool:
        return not any((self.offset_x, self.offset_y, self.stretch_x, self.stretch_y))

    def commands(self) -> tuple[str, str]:
        """The writes that set exactly these values, in (y, x) order."""
        return (f"{OFFSET_WRITE},{self.offset_y},{self.offset_x}",
                f"{STRETCH_WRITE}{self.stretch_y},{self.stretch_x}")

    def describe(self) -> str:
        (ox, oy), (sx, sy) = self.offset_mm, self.stretch_percent
        return (f"offset X {ox:+.2f} mm, Y {oy:+.2f} mm; "
                f"distance across {sx:+.2f} %, along {sy:+.2f} %")

    def describe_rulers(self) -> str:
        """Studio's equivalent ruler readings for the stored distance stretch."""
        return (f"A–B {measured_distance(self.stretch_x):.1f} mm, "
                f"1–2 {measured_distance(self.stretch_y):.1f} mm")


def parse_pair(reply: str) -> tuple[int, int]:
    """A TB71 or FA reply, ``"    0,   10"``, as (first, second) = (y, x)."""
    if not isinstance(reply, str):
        raise ValueError(f"Unexpected calibration reply {reply!r}.")
    match = re.fullmatch(r"\s*(-?\d+)\s*,\s*(-?\d+)\s*", reply)
    if not match:
        raise ValueError(f"Unexpected calibration reply {reply!r}.")
    return int(match.group(1)), int(match.group(2))


def from_replies(offset_reply: str, stretch_reply: str) -> MachineCalibration:
    oy, ox = parse_pair(offset_reply)
    sy, sx = parse_pair(stretch_reply)
    return MachineCalibration(ox, oy, sx, sy)


# ---- the arithmetic -------------------------------------------------------

def _finite(*values) -> None:
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("Enter numbers.")


def offset_units(mm: float) -> int:
    """A ruler reading in millimeters as TB72 units."""
    _finite(mm)
    return int(round(mm / OFFSET_STEP_MM))


def adjusted_offset(current: int, shift_mm: float) -> int:
    """The new stored offset after shifting cuts by `shift_mm` with `current` in place.

    Positive ``TB72`` X shifts cuts right (confirmed on a Cameo 4, 2026-12-04),
    so an additional shift measured with `current` active adds to it.
    """
    return current + offset_units(shift_mm)


def stretch_units(measured_mm: float, expected_mm: float = SEPARATION_MM, current: int = 0) -> int:
    """FB units after measuring `measured_mm` where `expected_mm` was cut.

    With nothing stored this is Studio's own value. With a stretch already
    stored the cut was made with it, so the new factor carries it forward.
    """
    _finite(measured_mm, expected_mm)
    if expected_mm <= 0:
        raise ValueError("Use a positive distance between the test lines.")
    if not distance_in_range(measured_mm, expected_mm):
        low, high = expected_mm * (1 - DISTANCE_SPREAD), expected_mm * (1 + DISTANCE_SPREAD)
        raise ValueError(f"{measured_mm:g} mm is outside {low:g}–{high:g} mm. "
                         "Measure between the cuts again.")
    factor = expected_mm * (1 + current * STRETCH_STEP) / measured_mm
    return int(round((factor - 1) / STRETCH_STEP))


def distance_in_range(measured_mm: float, expected_mm: float = SEPARATION_MM) -> bool:
    if expected_mm <= 0:
        return False
    return abs(measured_mm / expected_mm - 1) <= DISTANCE_SPREAD + 1e-12


def measured_distance(units: int, expected_mm: float = SEPARATION_MM) -> float:
    """What a stored stretch corresponds to on Studio's distance ruler."""
    scale = 1 + units * STRETCH_STEP
    if scale <= 0:
        raise ValueError(f"Invalid stored distance adjustment ({units}).")
    return expected_mm / scale


def target_for(current: MachineCalibration, kind: str, *, x=None, y=None, across=None, along=None,
               separation: float = SEPARATION_MM, absolute: bool = False) -> MachineCalibration:
    """What to store after measuring, for "offset", "distance" or "reset".

    A reading left as None keeps the stored value. Measurements are taken
    with the stored correction in place unless `absolute`, which is how
    Studio's rulers behave.
    """
    if kind == "reset":
        return MachineCalibration()
    base = MachineCalibration() if absolute else current
    if kind == "offset":
        if x is None and y is None:
            raise ValueError("Enter the measured X or Y offset.")
        return dataclasses.replace(
            current,
            offset_x=current.offset_x if x is None else adjusted_offset(base.offset_x, x),
            offset_y=current.offset_y if y is None else adjusted_offset(base.offset_y, y))
    if kind == "distance":
        if across is None and along is None:
            raise ValueError("Enter the measured A–B or 1–2 distance.")
        return dataclasses.replace(
            current,
            stretch_x=current.stretch_x if across is None else stretch_units(across, separation, base.stretch_x),
            stretch_y=current.stretch_y if along is None else stretch_units(along, separation, base.stretch_y))
    raise ValueError(f"Unknown calibration step {kind!r}.")


def nothing_measured(kind: str, *, x=None, y=None, across=None, along=None,
                     separation: float = SEPARATION_MM, absolute: bool = False,
                     current: MachineCalibration | None = None) -> bool:
    """True when the readings would store what is already there."""
    if absolute and kind in ("offset", "distance"):
        if current is None:
            return False
        try:
            target = target_for(current, kind, x=x, y=y, across=across, along=along,
                                separation=separation, absolute=True)
        except ValueError:
            return False
        return target == current
    if kind == "offset":
        return (x is None or offset_units(x) == 0) and (y is None or offset_units(y) == 0)
    if kind == "distance":
        return all(v is None or abs(v - separation) < 1e-9 for v in (across, along))
    return False


def zero_offer(kind: str, current: MachineCalibration | None) -> tuple[dict, str] | None:
    """For offset readings that add nothing: the way back to zero for the offset, or None.

    Adding 0 mm leaves the offset the cutter has stored as it is. Refusing it left no way to take
    the offset out again short of resetting the distances too, or finding the exact-total switch.
    So Save offers it: the readings that put the offset at zero, to be stored as an exact total,
    and the question to ask first. None when the offset is already zero, or when what is stored
    is not known. Never for the distances: the windows store those as exact readings, so 200 mm
    is itself the way back.
    """
    if current is None:
        return None
    if kind == "offset" and (current.offset_x or current.offset_y):
        ox, oy = current.offset_mm
        return (dict(x=0.0, y=0.0, across=None, along=None),
                f"These readings add nothing to the cutter's offset, which is X {ox:+.2f} mm, Y {oy:+.2f} mm.\n"
                "Set it back to X +0.00 mm, Y +0.00 mm instead? The distance adjustment is kept.")
    return None


def cut_summary(plan) -> str:
    """Summary of the active sheet and blade settings for cut confirmations."""
    s = plan.settings
    line = f"{plan.grid.sheet_name} portrait · {plan.preset.name} · Holder {s.holder}"
    if plan.action_groups:
        count = sum(group.settings.passes for group in plan.action_groups)
        line += "".join(f"\n{group.key}: {group.describe()}" for group in plan.action_groups)
    else:
        count = s.passes
        depth = f", Depth {s.depth}" if s.depth is not None else ""
        line += f", Force {s.force}, Speed {s.speed}, {count} {'pass' if count == 1 else 'passes'}{depth}"
    cautions = []
    if s.holder != 1:
        cautions.append(f"Holder {s.holder} is selected (Studio calibrates Tool 1)")
    if count > 1:
        cautions.append(f"{count} passes are active")
    if cautions:
        line += "\nNote: " + "; ".join(cautions) + ". Check Cut Settings before cutting plain paper."
    return line


def distance_readout(across: float, along: float, *, current: MachineCalibration | None = None,
                     separation: float = SEPARATION_MM, absolute: bool = False) -> str:
    """Live percentage readout for Distance Adjustment, matching Studio's display."""
    base = MachineCalibration() if (absolute or current is None) else current
    sx = stretch_units(across, separation, base.stretch_x) / 100
    sy = stretch_units(along, separation, base.stretch_y) / 100
    prefix = "Scale after saving" if (absolute or current is not None) else "Scale change"
    return f"{prefix}: across {sx:+.2f} %, along {sy:+.2f} %"


def store_preview(kind: str, readings: dict, current: MachineCalibration | None = None,
                  separation: float = SEPARATION_MM, *, absolute: bool = False) -> str:
    """Plain-language summary of what Store/Reset will write into the cutter."""
    if kind == "reset":
        if current is not None and not current.is_zero:
            return (f"Current: {current.describe()}.\n"
                    "Set the cutter's offset and distance adjustment back to zero.")
        return "Set the cutter's offset and distance adjustment back to zero."
    if kind == "offset":
        dx, dy = readings.get("x") or 0.0, readings.get("y") or 0.0
        if absolute:
            target = target_for(current or MachineCalibration(), "offset",
                                x=readings.get("x"), y=readings.get("y"), absolute=True)
            errors = value_errors(target)
            if errors:
                raise ValueError(errors[0])
            tx, ty = target.offset_mm
            lines = [f"Set the cutter's offset directly to X {tx:+.2f} mm, Y {ty:+.2f} mm."]
            if current is not None:
                cx, cy = current.offset_mm
                lines.append(f"Previous offset: X {cx:+.2f} mm, Y {cy:+.2f} mm.")
        else:
            lines = [f"Add X {dx:+.2f} mm, Y {dy:+.2f} mm to the cutter's offset."]
            if current is not None:
                target = target_for(current, "offset", x=readings.get("x"), y=readings.get("y"))
                errors = value_errors(target)
                if errors:
                    raise ValueError(errors[0])
                (cx, cy), (tx, ty) = current.offset_mm, target.offset_mm
                lines.append(f"Stored offset: X {cx:+.2f} → {tx:+.2f} mm, Y {cy:+.2f} → {ty:+.2f} mm.")
        lines.append("+ moves cuts right (X) and down (Y); − moves them left and up.")
        lines.append("Used in every program.")
        return "\n".join(lines)
    if kind == "distance":
        across = readings.get("across", separation)
        along = readings.get("along", separation)
        if absolute:
            target = target_for(current or MachineCalibration(), "distance",
                                across=across, along=along, separation=separation, absolute=True)
            errors = value_errors(target)
            if errors:
                raise ValueError(errors[0])
            tx, ty = target.stretch_percent
            lines = [f"Set the cutter's distances to A–B {across:.1f} mm ({tx:+.2f} %), "
                     f"1–2 {along:.1f} mm ({ty:+.2f} %)."]
            # Both are written, so a reading left at 200 mm takes that one's adjustment out.
            if current is not None:
                lines.append(f"It holds {current.describe_rulers()} now. This replaces both.")
            else:
                lines.append("What it holds now has not been read. This replaces both.")
        else:
            lines = [f"Measured A–B (across) {across:.1f} mm, 1–2 (along) {along:.1f} mm."]
            if current is not None:
                target = target_for(current, "distance", across=across, along=along, separation=separation)
                errors = value_errors(target)
                if errors:
                    raise ValueError(errors[0])
                (cx, cy), (tx, ty) = current.stretch_percent, target.stretch_percent
                lines.append(f"Stored distance: across {cx:+.2f} % → {tx:+.2f} %, along {cy:+.2f} % → {ty:+.2f} %.")
            else:
                lines.append("What the cutter holds now has not been read. This is added to it.")
        lines.append("The cutter adjusts scale for every cut, in every program.")
        return "\n".join(lines)
    raise ValueError(f"Unknown calibration step {kind!r}.")


def job_options(options: dict) -> dict:
    """Safe plain-paper options for desktop calibration cuts.

    Calibration sheets are cut on plain printer paper, so desktop calibration
    cuts default to a single-pass plain-paper preset rather than inheriting
    multi-pass heavy cardstock settings from Cut Settings.
    """
    keys = ("cutter", "mat", "manual_depth")    # not Send's Feed Options: see END_POSITION
    out = {key: options[key] for key in keys if key in options}
    out["preset_name"] = "Plain paper test"
    out["passes"] = 1
    return out


# ---- guards ---------------------------------------------------------------

def unavailable_reason(cutter_model: str, device_name: str, connection, verified_wireless, *, busy: bool) -> str:
    """Why the desktop windows cannot read or store a calibration now, or ""."""
    if busy:
        return "Wait for the current cutter action to finish."
    if cutter_model in cutters.LEGACY:
        return f"{cutter_model} can't store a calibration yet."
    errors = machine_errors(graphtec.device_by_name(device_name), True)
    if errors:
        return errors[0]
    if not connection[1]:
        return "Connect a cutter to calibrate."
    return cutters.wireless_refusal(connection, verified_wireless)


def status_text(cutter_model: str, device_name: str, stored: MachineCalibration | None = None,
                prefix: str = "") -> str:
    """The calibration status line: what the cutter holds, once read, else
    whether this cutter can be calibrated. `prefix` names where the values
    are, for a window that has no row title saying so."""
    if stored is not None:
        (ox, oy) = stored.offset_mm
        return f"{prefix}X {ox:+.2f} mm, Y {oy:+.2f} mm. Distance: {stored.describe_rulers()}."
    if cutter_model in cutters.LEGACY or not can_calibrate(graphtec.device_by_name(device_name)):
        return MACHINE_CALIBRATION["unsupported"]
    return MACHINE_CALIBRATION["status"]


def value_errors(target: MachineCalibration) -> list[str]:
    """Values the cutter must not be sent."""
    errors = []
    limit = int(round(OFFSET_LIMIT_MM / OFFSET_STEP_MM))
    for axis, value in (("X", target.offset_x), ("Y", target.offset_y)):
        if not isinstance(value, int) or abs(value) > limit:
            errors.append(f"Offset {axis} must be within ±{OFFSET_LIMIT_MM:g} mm, as on Studio's ruler. "
                          "A larger error is usually a sheet printed at the wrong scale.")
    for axis, value in (("across", target.stretch_x), ("along", target.stretch_y)):
        if not isinstance(value, int) or abs(value) > STRETCH_LIMIT:
            errors.append(f"Distance {axis} must be within ±{STRETCH_LIMIT / 100:g} %, as on Studio's ruler.")
    return errors


def machine_errors(device: graphtec.Device | None, can_read: bool) -> list[str]:
    """Reasons this cutter connection cannot hold a machine calibration."""
    if not can_calibrate(device):
        name = device.name if device is not None else "This cutter"
        return [f"{name} can't store a calibration yet."]
    if not can_read:
        return ["Connect over USB or Bluetooth to calibrate. This connection can't read the cutter."]
    return []


def readback_errors(expected: MachineCalibration, got: MachineCalibration) -> list[str]:
    if expected == got:
        return []
    return [f"The cutter didn't keep the new values. It reports {got.describe()}."]


# ---- talking to the cutter ------------------------------------------------

def read(cutter) -> MachineCalibration:
    """Read the stored values with the queries Studio sends on connecting."""
    return from_replies(cutter.query_text(OFFSET_READ, timeout_ms=1000),
                        cutter.query_text(STRETCH_READ, timeout_ms=1000))


def _settle(cutter, timeout_s: float = 5.0, sleep=time.sleep) -> None:
    """Wait out the busy status the cutter reports just after a write."""
    deadline = time.monotonic() + timeout_s
    while cutter.status() == "moving":
        if time.monotonic() > deadline:
            raise ValueError("The cutter stayed busy after the calibration write.")
        sleep(0.2)


def write(cutter, target: MachineCalibration, sleep=time.sleep, *,
          current: MachineCalibration | None = None) -> MachineCalibration:
    """Store `target` in the cutter and prove it by reading it back.

    Only the commands whose values change are sent, as Studio does.
    """
    errors = machine_errors(getattr(cutter, "device", None), getattr(cutter, "can_read", False))
    errors += value_errors(target)
    if errors:
        raise ValueError(errors[0])
    if hasattr(cutter, "status"):
        state = cutter.status()
        if state == "moving":
            raise ValueError("The cutter is busy. Wait for it to finish before saving calibration.")
    if current is None:
        current = read(cutter)
    offset, stretch = target.commands()
    if (current.offset_x, current.offset_y) != (target.offset_x, target.offset_y):
        cutter.write(graphtec.frame(offset))
        _settle(cutter, sleep=sleep)
    if (current.stretch_x, current.stretch_y) != (target.stretch_x, target.stretch_y):
        cutter.write(graphtec.frame(stretch))
        _settle(cutter, sleep=sleep)
    got = read(cutter)
    errors = readback_errors(target, got)
    if errors:
        raise ValueError(errors[0])
    return got


# ---- the sheets -----------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Target:
    number: int
    x: float               # center of the printed cross
    y: float


def targets(width: float, height: float) -> tuple[Target, ...]:
    """Two columns of four crosses, as on Studio's page, inside the marks."""
    marks = regmarks.marks(width, height)
    # Crosses sit in two centered columns (width/2 ± 30 mm) and must clear the
    # full 20 mm corner marks horizontally while leaving room for the four
    # instruction lines between rows 1 and 2.
    mark_clear_x = marks.inset_mm + regmarks.MAX_LENGTH_MM + EDGE_MM
    clear_y = marks.inset_mm + regmarks.SQUARE_MM + CROSS_ARM_MM + EDGE_MM
    usable_h = height - 2 * clear_y
    text_gap = 6 + (len(INSTRUCTIONS) - 1) * 4 + 4
    if width < 2 * (mark_clear_x + 30.0 + CROSS_ARM_MM) or usable_h < 3 * (CROSS_ARM_MM * 2 + text_gap):
        raise ValueError("The calibration sheet needs Letter or A4 paper or larger.")
    xs = (width / 2 - 30.0, width / 2 + 30.0)
    rows = 4
    ys = [clear_y + usable_h * i / (rows - 1) for i in range(rows)]
    return tuple(Target(i * 2 + j + 1, x, y) for i, y in enumerate(ys) for j, x in enumerate(xs))


def calibration_paths(width: float, height: float) -> tuple[template.CutPath, ...]:
    """A square in each upper-left quadrant, its lower-right corner on the cross."""
    out = []
    for t in targets(width, height):
        x, y, s = t.x, t.y, SQUARE_MM
        out.append(template.CutPath(((x - s, y - s), (x, y - s), (x, y), (x - s, y)),
                                    closed=True, label=f"calibration square {t.number}"))
    return tuple(out)


@dataclasses.dataclass(frozen=True)
class DistanceLines:
    width: float
    height: float
    separation: float
    left: float            # x of cut A; B is `separation` to the right
    across_y: float        # where A and B start
    top: float             # y of cut 1; 2 is `separation` below
    along_x: float         # where 1 and 2 start

    def paths(self) -> tuple[template.CutPath, ...]:
        a, b = self.left, self.left + self.separation
        top, bottom = self.top, self.top + self.separation
        return (
            template.CutPath(((a, self.across_y), (a, self.across_y + TICK_MM)), False, label="distance A"),
            template.CutPath(((b, self.across_y), (b, self.across_y + TICK_MM)), False, label="distance B"),
            template.CutPath(((self.along_x, top), (self.along_x + TICK_MM, top)), False, label="distance 1"),
            template.CutPath(((self.along_x, bottom), (self.along_x + TICK_MM, bottom)), False,
                             label="distance 2"),
        )


def distance_lines(width: float, height: float, separation: float = SEPARATION_MM) -> DistanceLines:
    """Studio's A–B and 1–2 test lines, laid out for one sheet."""
    _finite(width, height, separation)
    if separation <= 0:
        raise ValueError("Use a positive distance between the test lines.")
    min_w = max(separation + 2 * EDGE_MM, 5 * EDGE_MM + TICK_MM)
    min_h = separation + TICK_MM + 2 * EDGE_MM
    if width < min_w or height < min_h:
        raise ValueError(f"A {separation:g} mm test needs a sheet at least "
                         f"{min_w:g} × {min_h:g} mm.")
    left = (width - separation) / 2
    across_y = 2 * EDGE_MM
    top = across_y + TICK_MM + 2 * EDGE_MM
    if top + separation > height - EDGE_MM:
        top = height - EDGE_MM - separation
    along_x = width - EDGE_MM * 4 - TICK_MM
    return DistanceLines(width, height, separation, left, across_y, top, along_x)


def _imported(paths, width, height, source):
    return importer.Imported(paths, width, height, source, "millimeters",
                             page_size_mm=(width, height), use_document_page=True)


# How a calibration cut ends unless the caller says otherwise: Return to Origin, the trailer Send's
# option of that name sends. Feed parks below the last cut and makes that the origin; on the distance
# sheet that is most of the page down, and the sheet has to be driven out with the cutter's arrow key.
# Stream-verified; not run on a cutter.
END_POSITION = "start"


def _ending(options: dict) -> dict:
    """The end position for a calibration cut: the one named, else Feed when a feed distance
    is asked for (it has no other meaning), else Return to Origin."""
    if options.get("end_position") is None:
        options["end_position"] = "below" if options.get("end_feed_mm") else END_POSITION
    return options


def build_calibration_job(width: float, height: float, **options):
    """The registered calibration cut, through the normal job checks.

    No standing offset is applied: the sheet measures the machine itself.
    """
    from . import job
    options = _ending(options)
    return job.build(imported=_imported(calibration_paths(width, height), width, height,
                                        "Calibration sheet"),
                     use_document_page=True, registration=True, offset_mm=(0.0, 0.0), **options)


def build_distance_job(width: float, height: float, separation: float = SEPARATION_MM, **options):
    """The unregistered A–B and 1–2 test lines, through the normal job checks."""
    from . import job
    options = _ending(options)
    lines = distance_lines(width, height, separation)
    return lines, job.build(imported=_imported(lines.paths(), width, height, "Distance test lines"),
                            use_document_page=True, registration=False, offset_mm=(0.0, 0.0),
                            **options)


def _n(v: float) -> str:
    return template.svg_number(v, 3)


# The sheet's ink, shared by the PDF and the SVG so the two cannot differ.
BLACK, GREEN, GRAY = (0, 0, 0), (0xd6, 0xf5, 0xc8), (0x44, 0x44, 0x44)
INSTRUCTIONS = ("Print at 100 %, no fit-to-page. Cut it with Cutline's calibration cut.",
                "X: how far to move the cut square's right edge to the line (+ right, - left).",
                "Y: how far to move its bottom edge to the line (+ down, - up).",
                "Average the crosses and enter X and Y.",
                "Ruler ticks: every 0.5 mm near the center, longer at each 1 mm, longest at 5 mm.")


def ruler_ticks():
    """(offset, length) for each tick on one arm, in mm from the cross center.
    The center itself is the cross's other line."""
    ticks = []
    steps = round(RULER_END_MM * 2)
    for half_mm in range(-steps, steps + 1):
        offset = half_mm / 2
        if offset == 0 or (abs(offset) > RULER_FINE_MM and half_mm % 2):
            continue
        if half_mm % 10 == 0:
            length = RULER_TICK_MM[5]
        elif half_mm % 2 == 0:
            length = RULER_TICK_MM[1]
        else:
            length = RULER_TICK_MM[0.5]
        if offset > 0:
            # Lower-right quadrant: both scales meet. A tick starts at the
            # arm's edge and stops short of the other scale's tick at the
            # same offset; one too short to see is left out.
            reach = offset - CROSS_LINE_MM / 2 - RULER_TICK_W_MM / 2 - RULER_CLEARANCE_MM
            length = min(length, reach)
            if length < 0.2:
                continue
        ticks.append((offset, length))
    return tuple(ticks)


def sheet_items(plan):
    """Filled rectangles (x, y, w, h, color) and texts (x, baseline, size, text, color), in mm.

    Mark arms are butt-capped strokes, so each is exactly the rectangle
    around its center line.
    """
    width, height = plan.grid.sheet_w_mm, plan.grid.sheet_h_mm
    marks = plan.marks
    rects, texts = [], []
    if marks.square is not None:
        sq = marks.square
        rects.append((sq.x, sq.y, sq.w, sq.h, BLACK))
    half = marks.thickness_mm / 2
    for ell in marks.ells:
        for x1, y1, x2, y2 in ell.arms():
            if y1 == y2:
                rects.append((min(x1, x2), y1 - half, abs(x2 - x1), marks.thickness_mm, BLACK))
            else:
                rects.append((x1 - half, min(y1, y2), marks.thickness_mm, abs(y2 - y1), BLACK))
    found = targets(width, height)
    a, w = CROSS_ARM_MM, CROSS_LINE_MM
    for t in found:
        rects.append((t.x - SQUARE_MM, t.y - SQUARE_MM, SQUARE_MM, SQUARE_MM, GREEN))
        rects.append((t.x - w / 2, t.y - a, w, 2 * a, BLACK))
        rects.append((t.x - a, t.y - w / 2, 2 * a, w, BLACK))
        # X scale hangs below the horizontal arm, where the square's right
        # edge meets it from above; Y scale points right of the vertical arm.
        # Neither touches the square in the upper-left quadrant.
        tw = RULER_TICK_W_MM
        for offset, length in ruler_ticks():
            rects.append((t.x + offset - tw / 2, t.y + w / 2, tw, length, BLACK))
            rects.append((t.x + w / 2, t.y + offset - tw / 2, length, tw, BLACK))
        texts.append((t.x + 3, t.y + 8, 4.0, str(t.number), BLACK))
    # Between the first two rows, well away from the marks the sensor reads.
    first = found[0]
    for i, line in enumerate(INSTRUCTIONS):
        texts.append((first.x - a, first.y + a + 6 + i * 4, 3.0, line, GRAY))
    return rects, texts


def calibration_sheet_svg(plan) -> str:
    width, height = plan.grid.sheet_w_mm, plan.grid.sheet_h_mm
    rects, texts = sheet_items(plan)
    hexcolor = lambda c: "#%02x%02x%02x" % c
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="{_n(width)}mm" '
           f'height="{_n(height)}mm" viewBox="0 0 {_n(width)} {_n(height)}">',
           '  <title>Cutline calibration sheet</title>',
           '  <desc>PRINT AT 100 %. Not a cut file. ' + xml_escape(plan.marks.describe()) + '</desc>']
    for x, y, w, h, color in rects:
        out.append(f'  <rect x="{_n(x)}" y="{_n(y)}" width="{_n(w)}" height="{_n(h)}" fill="{hexcolor(color)}"/>')
    for x, y, size, text, color in texts:
        out.append(f'  <text x="{_n(x)}" y="{_n(y)}" font-family="Helvetica, Arial, sans-serif" '
                   f'font-size="{_n(size)}" fill="{hexcolor(color)}">{xml_escape(text)}</text>')
    return template.finish_svg(out)


def calibration_sheet_pdf(plan) -> bytes:
    """One page at the sheet's exact size, using only PDF's built-in Helvetica."""
    width, height = plan.grid.sheet_w_mm, plan.grid.sheet_h_mm
    rects, texts = sheet_items(plan)
    pt = 72 / geometry.MM_PER_INCH
    rgb = lambda c: " ".join(_n(v / 255) for v in c)
    # PDF measures up from the bottom-left; the sheet measures down from the top.
    ops = [f"{_n(pt)} 0 0 {_n(-pt)} 0 {_n(height * pt)} cm"]
    for x, y, w, h, color in rects:
        ops.append(f"{rgb(color)} rg {_n(x)} {_n(y)} {_n(w)} {_n(h)} re f")
    for x, y, size, text, color in texts:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        # Undo the flip for the glyphs so the text reads upright.
        ops.append(f"BT {rgb(color)} rg /F1 1 Tf {_n(size)} 0 0 {_n(-size)} {_n(x)} {_n(y)} Tm "
                   f"({escaped}) Tj ET")
    stream = "\n".join(ops).encode("cp1252")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(width * pt)} {_n(height * pt)}] "
         f"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>").encode(),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Title (Cutline calibration sheet) /Creator (Cutline) >>",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref))
    return bytes(out)


def write_calibration_sheet(path, plan):
    """The page to print: a PDF, or an SVG when `path` ends in .svg.

    It is a print file, not a cut file: it carries the plan's own marks, the
    crosses, and how to read them.
    """
    if str(path).lower().endswith(".svg"):
        data = calibration_sheet_svg(plan).encode("utf-8")
    else:
        data = calibration_sheet_pdf(plan)
    with open(path, "wb") as fh:
        fh.write(data)
    return data


def write_distance_map(path, lines: DistanceLines) -> str:
    """A labeled map of where the test lines are cut. Not a cut file."""
    w, h = lines.width, lines.height
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="{_n(w)}mm" height="{_n(h)}mm" '
           f'viewBox="0 0 {_n(w)} {_n(h)}">',
           '  <title>Cutline distance test map</title>',
           '  <desc>MAP, NOT A CUT FILE. Do not send this to the cutter.</desc>',
           f'  <rect x="0" y="0" width="{_n(w)}" height="{_n(h)}" fill="#ffffff" stroke="#cccccc" '
           'stroke-width="0.2"/>']
    for path_ in lines.paths():
        (x1, y1), (x2, y2) = path_.points
        out.append(f'  <line x1="{_n(x1)}" y1="{_n(y1)}" x2="{_n(x2)}" y2="{_n(y2)}" stroke="#ff0000" '
                   'stroke-width="0.3"/>')
        name = path_.label.rsplit(" ", 1)[1]
        out.append(f'  <text x="{_n(x2 + 1.5)}" y="{_n(y2 + 1.5)}" font-family="sans-serif" font-size="4">'
                   f'{name}</text>')
    out.append(f'  <text x="{_n(lines.left)}" y="{_n(lines.across_y + TICK_MM + 7)}" font-family="sans-serif" '
               f'font-size="3" fill="#444444">Measure A to B (across) and 1 to 2 (along). Cut '
               f'{_n(lines.separation)} mm apart.</text>')
    return template.finish_svg(out, path)
