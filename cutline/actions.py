"""Group imported contours by Studio's Line, Fill, and Layer modes."""

from __future__ import annotations

import dataclasses

from . import importer, presets
from .graphtec import CutSettings
from .holder_settings import for_holder
from .template import CutPath

SEND_MODES = {"simple": "Simple", "line": "Line", "fill": "Fill", "layer": "Layer"}
CURRENT_SETTINGS = "Current Blade settings"
HOLDER_SETTINGS = {1: "Tool Holder 1 settings", 2: "Tool Holder 2 settings"}


@dataclasses.dataclass(frozen=True)
class Assignment:
    key: str
    preset: str = CURRENT_SETTINGS
    holder: int | None = None
    # (field, value) pairs a design's layer sets over the preset, e.g. (("force", 25),)
    overrides: tuple[tuple[str, int], ...] = ()


@dataclasses.dataclass(frozen=True)
class CutGroup:
    key: str
    preset: presets.Preset
    settings: CutSettings
    paths: tuple[CutPath, ...]
    warnings: tuple[str, ...] = ()
    # The job stops after this group until the operator resumes it (a layer's Pause after cutting).
    pause_after: bool = False

    def describe(self) -> str:
        s = self.settings
        depth = f", AutoBlade {s.depth}" if s.depth is not None else ""
        return (f"{self.preset.name}, holder {s.holder}, force {s.force}, "
                f"speed {s.speed}, {s.passes} pass(es){depth}" + (", then pause" if self.pause_after else ""))


# How the layer panels name the fields a layer can set (see editor_model.LAYER_OVERRIDES).
OVERRIDE_NAMES = {"depth": "blade depth"}
# Not a blade setting: a layer's Pause after cutting, carried with its overrides and kept off CutSettings.
PAUSE_AFTER = "pause_after"


def describe_overrides(overrides) -> str:
    """A layer's overrides as Send shows them: "force 25, passes 2"."""
    return ", ".join("pause after" if field == PAUSE_AFTER else f"{OVERRIDE_NAMES.get(field, field)} {value}"
                     for field, value in overrides)


def light_pass_problem(key: str, settings: CutSettings) -> str | None:
    """Light passes must leave at least one full pass: otherwise the job
    would never reach full force, which is the point of staging."""
    count = settings.light_passes
    if count < 0 or count >= settings.passes:
        return (f"{key}: set fewer light passes than passes ({count} of {settings.passes}), "
                "so at least one full pass remains.")
    return None


def stage_note(count: int, total: int, force: int, speed: int,
               light_force: int | None, light_speed: int | None,
               depth: int | None = None, light_depth: int | None = None) -> str:
    """What staged passes will do, in pass numbers, for the note under the
    light pass settings. None for a light value means the same as full.
    `depth` is the blade depth the full passes send, None where none is sent;
    a light depth counts only when there is one."""
    light_force = force if light_force is None else light_force
    light_speed = speed if light_speed is None else light_speed
    light_depth = depth if depth is None or light_depth is None else light_depth
    if not count:
        return "Every pass uses Force and Speed."
    if count >= total:
        return f"Set Passes above {count} so at least one full pass follows the light ones."
    if (light_force, light_speed, light_depth) == (force, speed, depth):
        if depth is None:
            return "The light passes match Force and Speed. Lower Light force or Light speed to make them lighter."
        return ("The light passes match Force, Speed and Blade depth. Lower Light force, Light speed or "
                "Light blade depth to make them lighter.")

    def span(first, last, capital):
        word = "Pass" if first == last else "Passes"
        word = word if capital else word.lower()
        return f"{word} {first}" if first == last else f"{word} {first}–{last}"
    # The depth is named only when the two stages differ in it.
    light_at, full_at = f"force {light_force}, speed {light_speed}", f"force {force}, speed {speed}"
    if light_depth != depth:
        light_at, full_at = f"{light_at}, depth {light_depth}", f"{full_at}, depth {depth}"
    return f"{span(1, count, True)} at {light_at}; {span(count + 1, total, False)} at {full_at}."


def stage_passes(groups, *, device=None) -> tuple[CutGroup, ...]:
    """Split each group whose settings ask for light first passes into a
    light group and a full group over the same paths, light first.

    A forum report on laminated card: full force on the first pass lifts
    the edge; easing the first passes through the top film and finishing
    at full force did not. This makes that one job instead of a template
    copied onto a second color."""
    staged = []
    for group in groups:
        s = group.settings.clamped(device) if device is not None else group.settings
        count = s.light_passes
        if not count:
            staged.append(dataclasses.replace(group, settings=s))
            continue
        problem = light_pass_problem(group.key, s)
        if problem:
            raise ValueError(problem)
        light = dataclasses.replace(s, passes=count, light_passes=0,
                                    force=s.force if s.light_force is None else s.light_force,
                                    speed=s.speed if s.light_speed is None else s.light_speed,
                                    # Only before a depth of the full passes' own: see CutSettings.clamped.
                                    depth=s.depth if s.light_depth is None or s.depth is None else s.light_depth)
        full = dataclasses.replace(s, passes=s.passes - count, light_passes=0)
        warnings = group.warnings
        if device is not None:
            warnings += tuple(w for w in light.warnings(device) if w not in warnings)
            light = light.clamped(device)
            full = full.clamped(device)
        deeper = light.depth is not None and full.depth is not None and light.depth > full.depth
        if light.force > full.force or light.speed > full.speed or deeper:
            warnings += ("the light passes are not lighter than the full passes",)
        staged.append(CutGroup(f"{group.key} · light passes", group.preset, light, group.paths, warnings))
        staged.append(CutGroup(f"{group.key} · full passes", group.preset, full, group.paths,
                               pause_after=group.pause_after))
    return tuple(staged)


def _paint_key(value: str) -> str:
    return "(none)" if value in ("", "none", "(none)", "transparent") else importer.normalize_color(value)


def key_for(path: CutPath, mode: str) -> str:
    if mode == "line":
        return _paint_key(path.stroke)
    if mode == "fill":
        return _paint_key(path.fill)
    if mode == "layer":
        return " / ".join(path.layer) or "(no layer)"
    raise ValueError(f"Unknown grouped send mode {mode!r}.")


def group_paths(paths, mode: str) -> dict[str, tuple[CutPath, ...]]:
    groups: dict[str, list[CutPath]] = {}
    for path in paths:
        groups.setdefault(key_for(path, mode), []).append(path)
    return {key: tuple(pieces) for key, pieces in groups.items()}


def parse_assignment(value: str) -> Assignment:
    """--group 'GROUP=PRESET', 'GROUP=2:PRESET' for holder 2, and either with
    '@force=7,passes=2' after it for values set over the preset, as a design
    layer's overrides are."""
    key, separator, profile = value.partition("=")
    if not separator or not key.strip():
        raise ValueError("Use --group 'GROUP=PRESET' or 'GROUP=2:PRESET', optionally ending '@force=7,passes=2'.")
    name, at, extra = profile.rpartition("@")
    overrides = ()
    if at and "=" in extra:
        profile = name
        overrides = parse_overrides(extra)
    profile = profile.strip()
    holder, colon, remaining = profile.partition(":")
    if colon and holder.strip().isdigit():
        if int(holder) not in (1, 2):
            raise ValueError("A group can use tool holder 1 or 2.")
        return Assignment(key.strip(), remaining.strip() or CURRENT_SETTINGS, int(holder), overrides)
    return Assignment(key.strip(), profile or CURRENT_SETTINGS, None, overrides)


def parse_overrides(text: str) -> tuple[tuple[str, int], ...]:
    """'force=7,passes=2' as (field, value) pairs, each checked as a layer's are."""
    from .editor_model import LAYER_OVERRIDES
    pairs = []
    for part in text.split(","):
        field, equals, number = part.strip().partition("=")
        field = field.strip()
        if field not in LAYER_OVERRIDES or not equals:
            raise ValueError(f"Set {', '.join(LAYER_OVERRIDES)} after @, as in @force=7,passes=2.")
        low, high = LAYER_OVERRIDES[field]
        if not number.strip().isdigit() or not low <= int(number) <= high:
            raise ValueError(f"{field} must be a whole number from {low} to {high}.")
        if field in dict(pairs):
            raise ValueError(f"{field} is set twice.")
        pairs.append((field, int(number)))
    return tuple(pairs)


def resolve(paths, mode, assignments, preset, current, device, holder_profiles=None,
            *, manual_depth=False) -> tuple[CutGroup, ...]:
    available = group_paths(paths, mode)
    if not assignments:
        raise ValueError("Enable at least one cut group or choose Simple.")
    resolved = []
    seen = set()
    holder_tools = {}
    for item in assignments:
        key = _paint_key(item.key) if mode in ("line", "fill") else item.key
        if key in seen:
            raise ValueError(f"Cut group {key!r} is assigned more than once.")
        if key not in available:
            raise ValueError(f"Cut group {item.key!r} is absent. Available groups are "
                             + ", ".join(available) + ".")
        seen.add(key)
        slot = next((slot for slot, label in HOLDER_SETTINGS.items() if label == item.preset), None)
        if slot is not None:
            # "Tool Holder N settings" names that holder's settings as Send has them, never a
            # saved preset. Without a holder panel (the command line), both holders cut with the
            # current settings, as Send's panel starts.
            if item.holder not in (None, slot):
                raise ValueError(f"Group {key!r} uses Tool Holder {slot} settings. Choose the same holder.")
            group_preset, settings = (holder_profiles[slot] if holder_profiles is not None
                                      else (preset, for_holder(current, slot)))
        else:
            try:
                group_preset = preset if item.preset == CURRENT_SETTINGS else presets.get(item.preset, device.name)
            except KeyError:
                raise ValueError(f"Unknown preset {item.preset!r} in group {key!r}.") from None
            if item.preset != CURRENT_SETTINGS:
                group_preset = presets.for_context(group_preset, device.name,
                                                  item.holder or group_preset.cut_settings().holder)
            settings = current if item.preset == CURRENT_SETTINGS else group_preset.cut_settings()
            if item.holder is not None:
                settings = dataclasses.replace(settings, holder=item.holder)
        overrides = dict(item.overrides)
        pause_after = bool(overrides.pop(PAUSE_AFTER, False))
        if overrides:
            settings = dataclasses.replace(settings, **overrides)
        if manual_depth and settings.holder == 1:
            settings = dataclasses.replace(settings, depth=None)
        # A change of settings can adjust an installed AutoBlade between cuts,
        # but it cannot swap a pen and blade or undo physical manual depth.
        warnings = tuple(settings.warnings(device))
        settings = settings.clamped(device)
        physical_tool = (settings.blade_diameter_mm == 0, settings.depth is not None)
        if holder_tools.setdefault(settings.holder, physical_tool) != physical_tool:
            raise ValueError(f"Groups using holder {settings.holder} require different tools or "
                             "manual and automatic depth. Assign them to separate holders or sends.")
        resolved.append(CutGroup(key, group_preset, settings, available[key], warnings, pause_after))
    return tuple(resolved)
