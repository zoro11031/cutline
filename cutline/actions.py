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


def staged_passes_button_label(stage_count: int) -> str:
    return f"Staged Passes ({stage_count} stages)…" if stage_count > 1 else "Staged Passes…"


EXCESS_STAGE_THRESHOLD = 3
HEAD_STAGE_COUNT = 2


def staged_passes_summary_title(total_passes: int, stage_count: int | None = None) -> str:
    word = "pass" if total_passes == 1 else "passes"
    if stage_count is not None:
        return f"{stage_count} stages · {total_passes} {word}"
    return f"Stages · {total_passes} {word}"


def visible_stage_entries(stages, *, expanded: bool = False):
    """Return (visible_indexed_stages, hidden_count) for the inline stage list."""
    indexed = tuple(enumerate(stages))
    if expanded or len(indexed) <= EXCESS_STAGE_THRESHOLD:
        return indexed, 0
    head = indexed[:HEAD_STAGE_COUNT]
    tail = indexed[-1:]
    hidden_count = len(indexed) - len(head) - len(tail)
    return (*head, *tail), hidden_count


def staged_passes_toggle_label(hidden_count: int) -> str:
    if hidden_count > 0:
        word = "stage" if hidden_count == 1 else "stages"
        return f"▸ Show {hidden_count} more {word}"
    return "▾ Show fewer stages"


def stage_has_varying_depth(stages) -> bool:
    return len({stage.depth for stage in stages}) > 1


def format_stage_row(index: int, stage, *, show_depth: bool = False) -> tuple[str, str, str]:
    """Return (stage number, settings summary, pass count) for one stage row."""
    parts = [f"Force {stage.force}", f"Speed {stage.speed}"]
    if show_depth:
        parts.append("Manual" if stage.depth is None else f"Depth {stage.depth}")
    word = "pass" if stage.passes == 1 else "passes"
    return str(index), " · ".join(parts), f"{stage.passes} {word}"


def format_stage_accessible_label(index: int, stage, *, show_depth: bool = False) -> str:
    _number, settings, passes = format_stage_row(index, stage, show_depth=show_depth)
    return f"Edit Stage {index}: {settings.replace(' · ', ', ')}, {passes}"


def stage_range_warnings(stages, device, short_name: str) -> list[str]:
    """Warn when any stage exceeds the selected cutter's pressure or speed range."""
    warnings = []
    if len(stages) <= 1:
        stage = stages[0]
        if stage.force > device.max_pressure:
            warnings.append(f"Force {stage.force} exceeds {short_name} maximum ({device.max_pressure}); clamped when sent.")
        if stage.speed > device.max_speed:
            warnings.append(f"Speed {stage.speed} exceeds {short_name} maximum ({device.max_speed}); clamped when sent.")
        return warnings
    for index, stage in enumerate(stages, 1):
        if stage.force > device.max_pressure:
            warnings.append(f"Stage {index} force {stage.force} exceeds {short_name} maximum ({device.max_pressure}); clamped when sent.")
        if stage.speed > device.max_speed:
            warnings.append(f"Stage {index} speed {stage.speed} exceeds {short_name} maximum ({device.max_speed}); clamped when sent.")
    return warnings


def stage_note(count: int, total: int, force: int, speed: int,
               light_force: int | None, light_speed: int | None,
               depth: int | None = None, light_depth: int | None = None) -> str:
    """Legacy two-stage note helper retained until frontends switch to staged_passes_note."""
    light_force = force if light_force is None else light_force
    light_speed = speed if light_speed is None else light_speed
    light_depth = depth if depth is None or light_depth is None else light_depth
    if not count:
        return "Every pass uses Force and Speed."
    if count >= total:
        return f"Set Passes above {count}."
    if (light_force, light_speed, light_depth) == (force, speed, depth):
        if depth is None:
            return "Light passes match Force and Speed."
        return "Light passes match Force, Speed, and Blade depth."

    def span(first, last, capital):
        word = "Pass" if first == last else "Passes"
        word = word if capital else word.lower()
        return f"{word} {first}" if first == last else f"{word} {first}-{last}"
    light_at, full_at = f"force {light_force}, speed {light_speed}", f"force {force}, speed {speed}"
    if light_depth != depth:
        light_at, full_at = f"{light_at}, depth {light_depth}", f"{full_at}, depth {depth}"
    return f"{span(1, count, True)} at {light_at}; {span(count + 1, total, False)} at {full_at}."


def stage_passes(groups, *, device=None) -> tuple[CutGroup, ...]:
    """Send each stage over the same paths; a design pause follows the last one."""
    staged = []
    for group in groups:
        s = group.settings.clamped(device) if device is not None else group.settings
        if not (s.pass_stages or s.light_passes):
            staged.append(dataclasses.replace(group, settings=s))
            continue
        stages = s.stages()
        warnings = group.warnings
        if s.light_passes:
            light, full = stages
            if (light.force > full.force or light.speed > full.speed
                    or (light.depth is not None and full.depth is not None and light.depth > full.depth)):
                warnings += ("the light passes are not lighter than the full passes",)
        else:
            final = stages[-1]
            if final.depth is not None:
                for number, stage in enumerate(stages[:-1], 1):
                    if stage.depth is not None and stage.depth > final.depth:
                        warnings += (f"Stage {number} depth ({stage.depth}) is deeper than the final stage ({final.depth})",)
        for index, stage in enumerate(stages, 1):
            label = f"Stage {index}"
            if s.light_passes:
                label = "light passes" if index == 1 else "full passes"
            staged.append(CutGroup(f"{group.key} · {label}", group.preset, s.with_stages((stage,)),
                                   group.paths, warnings if index == 1 else (),
                                   pause_after=group.pause_after and index == len(stages)))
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
        raise ValueError("Use --group 'GROUP=PRESET' or 'GROUP=2:PRESET', with optional '@force=7,passes=2'.")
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
            raise ValueError(f"Cut group {item.key!r} not found. Available: "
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
