"""State and checked single-spot plans for the material starting guide."""

from dataclasses import asdict, dataclass, replace
from itertools import count
import json
import math
from pathlib import Path

from . import config, files, geometry, graphtec, importer, job as cut_job, presets, regmarks, template, testcut, toolpath, transport

STARTING = presets.BUILTIN_BY_NAME[presets.STARTING_NAME].cut_settings()
GUIDE_TEXT = "Load a scrap of the same material. Cut one pass, check it, and repeat until it separates."
TUNING_TIPS = (
    "1. Test on a fresh spot for each change. Tune passes first, then force, speed, and depth.\n\n"
    "2. Use minimum blade depth needed. Excess depth, force, or passes will score the mat.\n\n"
    "3. On coated or foil stock, try less force for the coating, then more for the core. "
    "Choose Use Tested Settings to copy the sequence to Pass layers.\n\n"
    "4. If the carriage skips or slips, power-cycle the cutter so it can rehome."
)
OUTCOMES = {
    "": "Choose a symptom",
    "clean": "Separated cleanly",
    "holding": "Still attached",
    "shallow": "Barely marked the material",
    "rough": "Rough or rippled edge",
    "chipped": "Printed coating chipped or torn",
    "fibers": "Fibers left on the back edge",
    "skipped": "Cutter skipped or slipped",
    "mat": "Cut deeply into the mat",
}
ADVICE = {
    "clean": "Use the completed pass count. Save these settings under this material’s name if you want to reuse them.",
    "holding": "Keep the mat loaded and repeat one pass in the same spot. Each completed pass counts toward your total.",
    "shallow": "Check that the blade is seated and set for the stock. Try slightly more force on a fresh spot. "
               "If the blade cannot extend far enough to reach through the stock, increase depth one step.",
    "rough": "Reduce force first on a fresh spot. Heavy pressure can drag and tear laminate; speed matters less. "
             "Add a pass if the cleaner cut still holds, and check the blade for wear.",
    "chipped": "The coating is weaker than the core. On a fresh spot, cut several passes with light Cut Settings A, "
               "then switch to full Cut Settings B until the sample separates.",
    "fibers": "The coating is cut but the bottom of the core is holding. Repeat one full pass here. Next time, "
              "add a full pass or a little more force on the full passes only. Stray fibers trim off with a hobby knife.",
    "skipped": "Wait for the cutter to stop, then power-cycle it to rehome. Check that both rollers grip the mat, "
               "then reload the test sheet. Try less force or lower speed on a fresh spot: skipping often means the "
               "blade is taking too much in one pass. If it caught in the mat, reduce blade exposure.",
    "mat": "Reduce blade depth one step on a fresh spot. If the cut still gouges the mat, lower force or use fewer passes.",
}
MAX_JOB_PASSES = graphtec.MAX_PASSES
SAMPLE_SIZES = {15.0: "Small (15 mm)", 30.0: "Medium (30 mm)", 50.0: "Large (50 mm)",
                88.0: "Extra large (88 mm)"}


def has_cutter_endpoint(connection):
    return bool(connection[1])


def _connection_key(connection):
    return connection[:2] if len(connection) == 3 and connection[2] is None else connection


def starting_values(device, holder, blade_diameter):
    """Apply the guide values within the selected cutter's supported ranges."""
    return {"force": min(STARTING.force, device.max_pressure),
            "speed": min(STARTING.speed, device.max_speed),
            "depth": STARTING.depth if device.autoblade and holder == 1 and blade_diameter > 0 else None,
            "passes": 1}


class PassUnconfirmed(transport.TransportError):
    """A pass may have moved the cutter before returning an error."""


def max_spots_for_placement(placement, size_mm=testcut.DEFAULT_SIZE_MM, gap_mm=testcut.DEFAULT_GAP_MM):
    marks = placement.marks
    margin = marks.inset_mm + marks.length_mm + testcut.DEFAULT_GAP_MM if marks else testcut.DEFAULT_MARGIN_MM
    pitch = size_mm + gap_mm
    usable_w = placement.width - 2 * margin
    usable_h = placement.height - 2 * margin
    if size_mm > usable_w or size_mm > usable_h:
        return 0
    max_cols = max(1, int((usable_w + gap_mm) // pitch))
    max_rows = int((usable_h + gap_mm) // pitch)
    return max_cols * max_rows


def spot_rect_for_placement(spot, placement, size_mm=testcut.DEFAULT_SIZE_MM, gap_mm=testcut.DEFAULT_GAP_MM, from_bottom=True):
    marks = placement.marks
    margin = marks.inset_mm + marks.length_mm + testcut.DEFAULT_GAP_MM if marks else testcut.DEFAULT_MARGIN_MM
    pitch = size_mm + gap_mm
    usable_w = placement.width - 2 * margin
    cols = max(1, int((usable_w + gap_mm) // pitch))
    row, col = divmod(spot - 1, cols)
    x = margin + col * pitch
    y = placement.height - margin - size_mm - row * pitch if from_bottom else margin + row * pitch
    return geometry.Rect(x, y, size_mm, size_mm)


@dataclass(frozen=True)
class Placement:
    width: float
    height: float
    offset: tuple[float, float]
    mat: str
    registered: bool = False
    cutter: str | None = None

    @property
    def marks(self):
        return regmarks.marks(self.width, self.height) if self.registered else None


@dataclass(frozen=True)
class PassSettings:
    """What one confirmed pass was cut with."""

    force: int
    speed: int
    depth: int | None = None
    name: str = ""              # which of the test's settings, "A" or "B", when it has two

    @classmethod
    def of(cls, settings, name=""):
        return cls(settings.force, settings.speed, settings.depth, name)

    @property
    def label(self):
        depth = f"Depth {self.depth}" if self.depth is not None else "Depth set on the tool"
        return f"Force {self.force} · Speed {self.speed} · {depth}"

    def described(self, named):
        return f"{self.name}: {self.label}" if named and self.name else self.label


def _named(log):
    """Setting names only mean something once a spot used two of them."""
    return len({entry.name for entry in log}) > 1


def pass_runs(log):
    """Consecutive passes at the same settings, as (settings, count) pairs."""
    runs = []
    for entry in log:
        if runs and runs[-1][0] == entry:
            runs[-1] = (entry, runs[-1][1] + 1)
        else:
            runs.append((entry, 1))
    return tuple(runs)


def describe_passes(log):
    """'2 at Force 25 · Speed 25 · Depth 7, then 1 at Force 27 · …'."""
    named = _named(log)
    return ", then ".join(f"{n} at {entry.described(named)}" for entry, n in pass_runs(log))


@dataclass(frozen=True)
class Spot:
    number: int
    rect: geometry.Rect
    passes: int
    uncertain: bool = False
    log: tuple = ()

    @property
    def count(self):
        if self.uncertain:
            return f"{self.passes} confirmed · last pass uncertain"
        return f"{self.passes} {'pass' if self.passes == 1 else 'passes'}"


@dataclass(frozen=True)
class Trial:
    sheet: testcut.TestSheet
    connection: tuple
    placement: Placement
    track_enhancing: bool = False

    @property
    def settings(self):
        return self.sheet.cells[0].settings

    @property
    def passes(self):
        return self.settings.passes

    def minimum_errors(self):
        if self.placement.registered:
            return []
        top = self.sheet.cells[0].rect.y + self.placement.offset[1]
        return graphtec.start_height_errors(top, self.sheet.start_shift_mm, config.min_start_y())

    @property
    def location(self):
        rect = self.sheet.cells[0].rect
        if self.placement.registered:
            return rect
        dx, dy = self.placement.offset
        right, down = self.sheet.start_shift_mm
        return replace(rect, x=rect.x + dx + right, y=rect.y + dy + down)

    def describe(self):
        location = self.location
        settings = self.settings
        depth = f"Depth {settings.depth}" if settings.depth is not None else "Depth set on the tool"
        batch = f"{settings.passes} passes · " if settings.passes > 1 else ""
        return (f"{testcut.TEST_SHAPES[self.sheet.shape]} · {self.sheet.size_mm:g} mm\n"
                f"X {location.x:g} mm, Y {location.y:g} mm\n"
                f"{batch}Force {settings.force} · Speed {settings.speed} · {depth} · Holder {settings.holder}")


class Guide:
    def __init__(self, storage=None):
        self.storage = storage
        self.registered = False
        self.shape = "square"
        self.size_mm = testcut.DEFAULT_SIZE_MM
        self.batch_passes = 1
        self.resume_error = ""
        self.reset()
        self.restore()

    @property
    def remaining_passes(self):
        return max(0, MAX_JOB_PASSES - self.completed)

    def set_batch_passes(self, count):
        if type(count) is not int or count < 1 or count > MAX_JOB_PASSES:
            raise ValueError(f"Choose between 1 and {MAX_JOB_PASSES} passes per cut.")
        self.batch_passes = count

    def reset(self):
        self.placement = None
        self._sheet_start = None
        self.sheet_exported = False
        self.history = ()
        self.spot_trials = {}
        self.resume_error = ""
        self._set_spot(1)

    def _set_spot(self, spot):
        self.spot = spot
        self._saved_rect = None
        self.trial = None
        self.completed = 0
        self.pass_log = ()
        self.interrupted = False
        self.uncertain = False
        self._unconfirmed_pass_name = ""
        self.outcome = ""

    @property
    def has_tests(self):
        """Is there a test to resume? One rule, used by both frontends."""
        return bool(self.history or self.trial is not None or self.completed > 0 or self.spot > 1)

    @property
    def can_cut(self):
        return (not self.interrupted and self.completed < MAX_JOB_PASSES
                and (not self.completed or self.trial is not None)
                and (not self.trial or not self.trial.minimum_errors())
                and (self.trial is not None or self.placement is None or self.spot in self.fresh_spots()))

    @property
    def can_retry_spot(self):
        return bool(self.uncertain and (self.completed == 0 or self.trial is not None))

    @property
    def can_confirm_pass(self):
        return bool(self.uncertain and self.trial is not None and self.completed + self.trial.passes <= MAX_JOB_PASSES)

    @property
    def sheet_status(self):
        return ("Marked test sheet · Registration scan before each pass" if self.registered else
                "Blank test stock · Registration off")

    @property
    def current_spot(self):
        if self.trial is not None:
            return Spot(self.spot, self.trial.sheet.cells[0].rect, self.completed, self.uncertain, self.pass_log)
        if self.placement is not None and (self.completed > 0 or self.interrupted):
            rect = self._saved_rect or spot_rect_for_placement(self.spot, self.placement)
            if rect is not None:
                return Spot(self.spot, rect, self.completed, self.uncertain, self.pass_log)
        return None

    @property
    def spots(self):
        current = self.current_spot
        return (*self.history, current) if current is not None else self.history

    @property
    def max_spots(self):
        if self.placement:
            return max([0, *self.fresh_spots(), *(s.number for s in self.spots)])
        return 100

    def sync_cutter(self, cutter):
        """Fresh spots use the active cutter; the loaded sheet and past trials stay put."""
        if self.placement and self.placement.cutter != cutter:
            self.placement = replace(self.placement, cutter=cutter)

    def _start_offset(self, placement):
        if placement.registered:
            return (0.0, 0.0)
        # The sheet stays put between passes, even if the saved offset changes.
        return self._sheet_start if self._sheet_start is not None else config.start_offset()

    def fresh_spots(self, placement=None):
        placement = placement or self.placement
        if placement is None:
            return {}
        used = {spot.number: spot.rect.grown(testcut.DEFAULT_GAP_MM) for spot in self.spots}
        numbers = (number for number in count(1) if number not in used)
        minimum = 0.0 if placement.registered else config.min_start_y()
        shift = self._start_offset(placement)
        device = graphtec.device_by_name(placement.cutter) if any(shift) and placement.cutter else None
        dx, dy = placement.offset
        # Reserve the lead even if a later pass is the first to turn Software Overcut on.
        lead = 0.0 if self.shape == "studio" else toolpath.SOFTWARE_OVERCUT_MM
        fresh = {}
        for index in range(1, max_spots_for_placement(placement, self.size_mm) + 1):
            rect = spot_rect_for_placement(index, placement, self.size_mm)
            if graphtec.start_height_errors(rect.y + dy, shift, minimum):
                continue
            # The plotted cut window, unlike the mat bounds, allows no negative plotter unit.
            clearance = min(rect.x + dx + shift[0], rect.y + dy + shift[1])
            if not placement.registered and graphtec.su(clearance - lead) < 0:
                continue
            if device:
                box = (rect.x + dx - lead, rect.y + dy - lead, rect.x2 + dx + lead, rect.y2 + dy + lead)
                if graphtec.start_shift_errors(device, placement.mat, (placement.width, placement.height),
                                               box, shift, shift):
                    continue
            if not any(rect.overlaps(old) for old in used.values()):
                fresh[next(numbers)] = rect
        return fresh

    def configure_sample(self, shape, size_mm):
        if shape not in testcut.TEST_SHAPES or size_mm not in SAMPLE_SIZES:
            raise ValueError("Choose a test shape and sample size.")
        previous = self.shape, self.size_mm
        self.shape, self.size_mm = shape, size_mm
        fresh = self.fresh_spots()
        if self.current_spot is not None and not fresh:
            self.shape, self.size_mm = previous
            raise ValueError("No fresh spot fits this sample size. Try a smaller size or use a new sheet.")
        if fresh and self.spot not in fresh:
            self.select_spot(next((number for number in fresh if number > self.spot), next(iter(fresh))))

    def spot_rect(self, spot):
        used = next((row.rect for row in self.spots if row.number == spot), None)
        return used if used is not None else self.fresh_spots().get(spot)

    def spot_for_point(self, x, y):
        if not self.placement:
            return None
        locations = self.fresh_spots()
        locations.update((spot.number, spot.rect) for spot in self.spots)
        return next((number for number, rect in locations.items()
                     if rect.x <= x <= rect.x2 and rect.y <= y <= rect.y2), None)

    @property
    def spot_status(self):
        if self.interrupted:
            return f"{self.completed} {'pass' if self.completed == 1 else 'passes'} · Interrupted"
        if self.completed > 0:
            count = "pass" if self.completed == 1 else "passes"
            return f"{self.completed} completed {count}"
        return "Untouched stock"

    def select_spot(self, spot):
        if type(spot) is not int or spot < 1:
            raise ValueError("Test spot must be a positive integer.")
        if self.placement is not None and self.spot_rect(spot) is None:
            raise ValueError("Choose one of the available spots shown in the preview.")
        if spot == self.spot:
            return
        if self.current_spot is not None:
            history_map = {s.number: s for s in self.history}
            history_map[self.current_spot.number] = self.current_spot
            self.history = tuple(history_map[k] for k in sorted(history_map))
        existing = next((s for s in self.history if s.number == spot), None)
        if existing:
            self.spot = spot
            self._saved_rect = existing.rect
            self.completed = existing.passes
            self.pass_log = existing.log
            self.uncertain = existing.uncertain
            self.interrupted = existing.uncertain or (not self.registered and existing.passes > 0)
            self._unconfirmed_pass_name = ""
            self.outcome = ""
            self.history = tuple(s for s in self.history if s.number != spot)
            saved = self.spot_trials.get(spot)
            self.trial = None
            if saved and (self.registered or existing.uncertain):
                try:
                    self.trial = self._restore_trial(saved)
                except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
                    self.spot_trials.pop(spot)
            shape = saved.get("shape") if isinstance(saved, dict) else None
            if isinstance(shape, str) and shape in testcut.TEST_SHAPES and existing.rect.w in SAMPLE_SIZES:
                self.shape, self.size_mm = shape, existing.rect.w
        else:
            self._set_spot(spot)

    def next_spot(self):
        if self.placement is None:
            self.select_spot(self.spot + 1)
            return
        fresh = tuple(number for number in self.fresh_spots() if number != self.spot)
        if not fresh:
            raise ValueError("No other fresh spot fits this sample size.")
        self.select_spot(next((number for number in fresh if number > self.spot), fresh[0]))

    def settings_differ(self, options):
        """Compare the effective force/speed/depth/blade settings on the selected spot."""
        if not self.completed or self.trial is None:
            return False
        device = graphtec.device_by_name(options["cutter"])
        try:
            settings = self._pass_settings(device, options, self.trial.sheet.shape)
        except ValueError:
            return True
        return settings != replace(self.trial.settings, passes=1)

    @staticmethod
    def _pass_settings(device, options, shape, passes=1):
        # Each test batch uses one setting, independent of the job’s pass layers.
        blade = dict(options["blade_options"], track_enhancing=False, pass_layers=(),
                     light_passes=0, light_force=None, light_speed=None, light_depth=None)
        if not blade.get("blade_diameter_mm"):
            raise ValueError("Choose a blade setting for the material test.")
        settings = graphtec.CutSettings(force=options["force"], speed=options["speed"],
                                        depth=options["depth"], passes=passes, **blade)
        return testcut.settings_for_shape(settings, shape).clamped(device)

    def inspect(self, outcome):
        self.outcome = outcome if outcome in OUTCOMES else ""

    def advice(self):
        if self.outcome == "holding" and self.completed >= MAX_JOB_PASSES:
            return f"This job supports up to {MAX_JOB_PASSES} passes. Try a different setting on a fresh spot."
        return ADVICE.get(self.outcome, "")

    def invalidate(self):
        if self.trial is not None:
            self.interrupted = True

    def moved(self):
        if not self.registered:
            self.invalidate()

    def history_text(self):
        lines = []
        for spot in self.spots:
            line = f"Spot {spot.number} · {spot.count}"
            if len(pass_runs(spot.log)) > 1:
                line += f": {describe_passes(spot.log)}"
            elif spot.log:
                line += f" · {spot.log[0].label}"
            lines.append(line)
        return "\n".join(lines)

    def refusal(self, connection, cutter):
        if self.interrupted:
            return "Use a fresh spot to get a reliable pass count."
        if self.completed >= MAX_JOB_PASSES:
            return f"This spot already has {MAX_JOB_PASSES} passes. Use a fresh spot."
        if self.completed and self.trial is None:
            return "This spot’s original cutter and settings are unavailable. Use a fresh spot."
        if connection[0] != "auto" and not connection[1]:
            return "Select a Bluetooth cutter first."
        if self.trial and (self.trial.connection != _connection_key(connection) or self.trial.sheet.device.name != cutter):
            return "The cutter changed. Return to the original cutter or start a fresh spot."
        if self.trial and (errors := self.trial.minimum_errors()):
            return errors[0]
        return ""

    def prepare(self, connection, options, job, shape=None, passes=None):
        reason = self.refusal(connection, options["cutter"])
        if reason:
            raise ValueError(reason)
        batch = self.batch_passes if passes is None else passes
        if type(batch) is not int or batch < 1:
            raise ValueError("Choose at least one pass to cut.")
        if self.completed + batch > MAX_JOB_PASSES:
            left = self.remaining_passes
            raise ValueError(f"Spot {self.spot} has {left} {'pass' if left == 1 else 'passes'} left "
                             f"(max {MAX_JOB_PASSES}).")
        if self.trial:
            if options["blade_options"].get("holder", 1) != self.trial.settings.holder:
                raise ValueError("Switch back to the tested tool holder or use a fresh spot.")
            track = options["blade_options"].get("track_enhancing", False)
            if not self.settings_differ(options) and self.trial.passes == batch:
                return replace(self.trial, track_enhancing=track) if track != self.trial.track_enhancing else self.trial
            device = graphtec.device_by_name(options["cutter"])
            shape = self.trial.sheet.shape
            settings = self._pass_settings(device, options, shape, passes=batch)
            rect = self.trial.sheet.cells[0].rect
            return self.build_trial(device, settings, self.trial.placement, _connection_key(connection),
                                    shape, track, rect)
        device = graphtec.device_by_name(options["cutter"])
        shape = shape or self.shape
        settings = self._pass_settings(device, options, shape, passes=batch)
        placement = self.placement or self.make_placement(job, options)
        rect = self.fresh_spots(placement).get(self.spot)
        if rect is None:
            raise ValueError("No sample fits at this spot. Choose a smaller size or another spot.")
        return self.build_trial(device, settings, placement, _connection_key(connection), shape,
                                options["blade_options"].get("track_enhancing", False), rect)

    def build_trial(self, device, settings, placement, connection, shape, track, rect):
        marks = placement.marks
        margin = marks.inset_mm + marks.length_mm + testcut.DEFAULT_GAP_MM if marks else testcut.DEFAULT_MARGIN_MM
        sheet = testcut.build(device, replace(settings, track_enhancing=False),
                              spot=self.spot, spot_rect=rect, size_mm=rect.w, margin_mm=margin, from_bottom=True,
                              sheet_w_mm=placement.width, sheet_h_mm=placement.height,
                              registration=False, offset_mm=placement.offset, shape=shape,
                              mat=placement.mat, end_position="start",
                              start_offset_mm=self._start_offset(placement), min_start_y_mm=0.0 if marks else None)
        if marks:
            placement_size = (placement.width, placement.height)
            image = importer.Imported(sheet.paths, sheet.size_mm, sheet.size_mm, "Material test",
                                      "millimeters", page_size_mm=placement_size, use_document_page=True)
            cut = asdict(sheet.cells[0].settings)
            setting = {key: cut.pop(key) for key in ("force", "speed", "depth", "passes")}
            plan = cut_job.build(cutter=device.name, imported=image, use_document_page=True,
                                 registration=True, pattern=marks.pattern, mark_inset_mm=marks.inset_mm,
                                 mark_insets_mm=marks.insets_mm,
                                 mark_length_mm=marks.length_mm, mark_thickness_mm=marks.thickness_mm,
                                 mat=placement.mat, end_position="start", offset_mm=placement.offset,
                                 blade_options=cut, **setting)
            if plan.blocked:
                raise ValueError(plan.blocked[0])
            sheet = replace(sheet, registration=True, stream=plan.stream, steps=plan.steps)
        return Trial(sheet, connection, placement, track)

    def make_placement(self, job, options):
        drawing = options.get("imported")
        if job:
            width, height = job.grid.sheet_w_mm, job.grid.sheet_h_mm
        elif options.get("use_document_page") and drawing and drawing.page_size_mm:
            width, height = drawing.page_size_mm
        else:
            width, height = geometry.sheet(options["sheet"]).size(options.get("portrait") is True)
        return Placement(width, height, options["offset_mm"], options["mat"], self.registered, options.get("cutter"))

    def is_repeat(self, trial):
        """The same cut again on a spot already cut, which needs no second
        confirmation. Any change of settings or batch size is confirmed."""
        return bool(self.completed and self.trial is not None and not self.interrupted
                    and trial.settings == self.trial.settings)

    def pass_label(self, options, passes=None):
        count = self.batch_passes if passes is None else passes
        same = (self.completed and self.trial is not None and not self.interrupted
                and not self.settings_differ(options) and self.trial.passes == count)
        if count == 1:
            return "Repeat One Pass" if same else "Cut One Pass…"
        return f"Repeat {count} Passes" if same else f"Cut {count} Passes…"

    def confirm_title(self, trial):
        if self.completed and self.trial is not None and replace(trial.settings, passes=1) != replace(
                self.trial.settings, passes=1):
            return "Cut With Changed Settings?"
        return "Send One Test Pass?" if trial.passes == 1 else f"Send {trial.passes} Test Passes?"

    def prompt(self, trial):
        if trial.placement.registered:
            action = "Load the marked test sheet face up as shown. The cutter scans the marks before cutting."
        else:
            # A scrap is enough: say how big, and where it has to sit.
            spot = trial.location
            need = math.ceil(max(spot.w, spot.h) + 2 * testcut.DEFAULT_GAP_MM)
            action = (f"Put a scrap at least {need} mm square on the mat under spot {self.spot}, "
                      f"covering {spot.x:g}–{spot.x2:g} mm from the left and {spot.y:g}–{spot.y2:g} mm "
                      "from the top of the cutting grid. A full sheet works too.")
        change = ""
        if self.completed and self.trial is not None and replace(trial.settings, passes=1) != replace(
                self.trial.settings, passes=1):
            change = (f"This spot was last cut at {PassSettings.of(self.trial.settings).label}. "
                      f"This {'pass uses' if trial.passes == 1 else f'batch ({trial.passes} passes) uses'} "
                      f"{PassSettings.of(trial.settings).label}.\n\n")
        return (f"{change}{trial.sheet.device.name} · {trial.describe()}\n\n{action}\n"
                "The cutter returns to the origin after this test.")

    def record(self, trial, error=None, name=""):
        if error is not None and not isinstance(error, PassUnconfirmed):
            return
        self.trial = trial
        self.placement = trial.placement
        self._sheet_start = None if trial.placement.registered else trial.sheet.start_shift_mm
        self.spot_trials[self.spot] = self._trial_document(trial)
        if error is None:
            count = trial.passes
            self.completed += count
            self.pass_log += (PassSettings.of(trial.settings, name),) * count
            self._unconfirmed_pass_name = ""
            self.outcome = ""
        else:
            self.invalidate()
            self.uncertain = True
            self._unconfirmed_pass_name = name

    def retry_spot(self):
        """Operator confirmed the unconfirmed pass did not cut: unlock this spot to try again."""
        if not self.can_retry_spot:
            raise ValueError("This spot cannot be retried.")
        saved_trial = self.trial
        self.interrupted = False
        self.uncertain = False
        self._unconfirmed_pass_name = ""
        self.outcome = ""
        if self.completed == 0:
            self.trial = None
            self._saved_rect = None
            self.spot_trials.pop(self.spot, None)
            if self.placement is not None and self.spot not in self.fresh_spots():
                self.trial = saved_trial

    def confirm_unconfirmed_pass(self):
        """Operator confirmed the unconfirmed pass or batch finished cleanly: count it and unlock."""
        if not self.can_confirm_pass:
            raise ValueError("There is no unconfirmed pass to count on this spot.")
        count = self.trial.passes
        self.interrupted = False
        self.uncertain = False
        self.completed += count
        self.pass_log += (PassSettings.of(self.trial.settings, self._unconfirmed_pass_name),) * count
        self.spot_trials[self.spot] = self._trial_document(self.trial)
        self._unconfirmed_pass_name = ""
        self.outcome = ""

    @property
    def tested_settings(self):
        """Replay each run of confirmed passes as a layer, in the order cut."""
        if not (self.trial and not self.interrupted and 1 <= self.completed <= MAX_JOB_PASSES):
            return None
        base = replace(self.trial.settings, passes=self.completed, track_enhancing=self.trial.track_enhancing)
        if len(self.pass_log) != self.completed:  # Older histories saved only the count.
            return base
        if self.mixed_reason:
            return None
        return base.with_layers(graphtec.PassLayer(entry.force, entry.speed, entry.depth, count)
                                for entry, count in pass_runs(self.pass_log))

    @property
    def mixed_reason(self):
        """A single job cannot switch between manual and automatic depth."""
        if self.trial and not self.interrupted and len({entry.depth is None for entry in self.pass_log}) > 1:
            return ("These passes mixed manual and automatic blade depth. On a fresh spot, "
                    "use manual depth throughout or set an AutoBlade depth for every pass.")
        return ""

    def status(self):
        count = "pass" if self.completed == 1 else "passes"
        text = f"Test spot {self.spot} · {self.completed} completed {count}"
        if len(pass_runs(self.pass_log)) > 1:
            text += f"\n{describe_passes(self.pass_log)}"
        if self.trial:
            text += "\n" + self.trial.describe()
        step = self.next_step()
        return text + ("\n" + step if step else "")

    def summary(self, settings_changed=False):
        """The spot in a few lines: what it is, what it was cut with, and
        what to do next. The settings themselves are on screen already."""
        lines = [f"Spot {self.spot} · {self.spot_status}"]
        if self.pass_log:
            lines.append(describe_passes(self.pass_log))
        if settings_changed and not self.interrupted:
            lines.append("The next pass uses your changed settings on this spot.")
        step = self.next_step()
        if step:
            lines.append(step)
        reason = self.mixed_reason
        if reason:
            lines.append(reason)
        return "\n".join(lines)

    def next_step(self):
        if self.interrupted:
            return ("The last pass could not be confirmed. Retry this spot, count the pass, or use the next spot."
                    if self.uncertain else "The sheet moved. Use the next spot.")
        if self.completed >= MAX_JOB_PASSES:
            return f"The cut job supports up to {MAX_JOB_PASSES} passes."
        if self.trial:
            if errors := self.trial.minimum_errors():
                return errors[0]
            return ("Repeat on the same marked sheet. You can keep it loaded or reload it." if self.registered else
                    "Keep the mat loaded to repeat this spot.")
        if self.completed:
            return "This spot’s original cutter and settings are unavailable. Use a fresh spot."
        if self.placement and self.spot not in self.fresh_spots():
            return "No sample fits at this spot. Choose a smaller size or another spot."
        if self.registered:
            return "Print the marked test sheet at actual size and load it face up."
        return ""

    def write_marked_sheet(self, path, job, options):
        placement = self.placement or self.make_placement(job, options)
        marks = placement.marks
        if marks is None:
            raise ValueError("Enable registration marks first.")
        width, height = placement.width, placement.height
        grid = geometry.Grid("imported", "Material test sheet", width <= height, width, height,
                             geometry.card("standard"), 0, 0, (), 0, 0)
        template.write_svg(path, grid, (), mk=marks, proof=True, page_outline=False)
        self.placement = placement
        self.sheet_exported = True
        self.persist()

    def persist(self, pending=None):
        if self.storage is None:
            return
        trial = pending or self.trial
        placement = self.placement or (trial.placement if trial else None)
        if not self.registered:
            return
        if placement is None:
            self.storage.unlink(missing_ok=True)
            return
        data = dict(version=1, spot=self.spot, completed=self.completed,
                    pass_log=[asdict(entry) for entry in self.pass_log],
                    interrupted=self.interrupted or pending is not None,
                    unconfirmed_name=self._unconfirmed_pass_name if (self.uncertain or pending is not None) else "",
                    placement=asdict(placement), history=[asdict(spot) for spot in self.history],
                    spot_trials=self.spot_trials, shape=self.shape, size_mm=self.size_mm,
                    sheet_exported=self.sheet_exported)
        if self.current_spot:
            data["current_rect"] = asdict(self.current_spot.rect)
        if trial:
            data["trial"] = self._trial_document(trial)
        self.storage.parent.mkdir(parents=True, exist_ok=True)
        files.write(self.storage, json.dumps(data, allow_nan=False))

    def restore(self):
        if self.storage is None:
            return
        try:
            data = json.loads(self.storage.read_text(encoding="utf-8"))
            if data["version"] != 1 or type(data["spot"]) is not int or data["spot"] < 1:
                raise ValueError("invalid history")
            placement = data["placement"]
            self.placement = Placement(placement["width"], placement["height"], tuple(placement["offset"]),
                                       placement["mat"], registered=True, cutter=placement.get("cutter"))
            if (not all(math.isfinite(value) and value > 0 for value in (self.placement.width, self.placement.height))
                    or len(self.placement.offset) != 2 or not all(map(math.isfinite, self.placement.offset))):
                raise ValueError("invalid placement")
            self.registered = True
            self.sheet_exported = data.get("sheet_exported", False)
            self.spot = data["spot"]
            self.completed = data["completed"]
            self.interrupted = data["interrupted"]
            self.uncertain = self.interrupted
            self._unconfirmed_pass_name = str(data.get("unconfirmed_name", "")) if self.uncertain else ""
            shape, size = data.get("shape", "square"), data.get("size_mm", testcut.DEFAULT_SIZE_MM)
            if shape not in testcut.TEST_SHAPES or size not in SAMPLE_SIZES:
                raise ValueError("invalid sample settings")
            self.shape, self.size_mm = shape, size
            self._saved_rect = geometry.Rect(**data["current_rect"]) if "current_rect" in data else None
            if type(self.completed) is not int or not 0 <= self.completed <= MAX_JOB_PASSES:
                raise ValueError("invalid pass count")
            self.pass_log = self._log(data.get("pass_log", ()), self.completed)
            self.history = tuple(Spot(row["number"], geometry.Rect(**row["rect"]), row["passes"], row["uncertain"],
                                      self._log(row.get("log", ()), row["passes"]))
                                 for row in data["history"] if row["number"] != self.spot)
            self.spot_trials = {int(number): trial for number, trial in data.get("spot_trials", {}).items()}
            if "trial" in data:
                self.trial = self._restore_trial(data["trial"])
                if self.completed and not self.interrupted:
                    self.spot_trials[self.spot] = data["trial"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
            self.registered = False
            self.reset()
            self.resume_error = "Could not reopen the marked test sheet history."

    @staticmethod
    def _log(rows, passes):
        """A saved pass log, or none when it does not account for every pass
        (files from before the log was kept)."""
        log = []
        for row in rows:
            depth = None if row.get("depth") is None else int(row["depth"])
            layer = graphtec.PassLayer(int(row["force"]), int(row["speed"]), depth)
            log.append(PassSettings.of(layer, str(row.get("name", ""))))
        return tuple(log) if len(log) == passes else ()

    @staticmethod
    def _trial_document(trial):
        return dict(device=trial.sheet.device.name, settings=asdict(trial.settings),
                    connection=trial.connection, shape=trial.sheet.shape, track=trial.track_enhancing,
                    rect=asdict(trial.sheet.cells[0].rect))

    def _restore_trial(self, trial):
        connection = tuple(tuple(value) if isinstance(value, list) else value for value in trial["connection"])
        device = graphtec.device_by_name(trial["device"])
        rect = (geometry.Rect(**trial["rect"]) if "rect" in trial
                else spot_rect_for_placement(self.spot, self.placement))
        return self.build_trial(device, graphtec.CutSettings(**trial["settings"]), self.placement,
                                connection, trial["shape"], trial["track"], rect)


def run_pass(cutter, trial):
    if not cutter.can_read:
        raise transport.TransportError("A guided test needs a cutter connection that reports completion.")
    reason = transport.not_ready_reason(cutter.status())
    if reason:
        raise transport.TransportError(reason)
    try:
        return cutter.run(trial.sheet.steps, wait_done=True)
    except transport.RegistrationFailed:
        # The scan reply arrives before any path write.
        raise
    except Exception as error:
        raise PassUnconfirmed(f"The last pass could not be confirmed. {error}") from error
