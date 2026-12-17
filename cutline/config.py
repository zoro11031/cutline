"""Defaults and paths."""

from __future__ import annotations

import json
import logging
import math
import os
import pathlib
import threading

from . import files, regmarks

from .geometry import CenteredGridSettings
from .presets import STARTING_NAME

_SETTINGS_LOCK = threading.RLock()


def _moved_forward(new: pathlib.Path, old: pathlib.Path) -> pathlib.Path:
    """Earlier versions kept their files under `old`; move them once.

    Only when `new` does not exist yet, so nothing is ever overwritten, and
    a failed move leaves the old folder where it was."""
    if not new.exists() and old.is_dir():
        try:
            new.parent.mkdir(parents=True, exist_ok=True)
            old.rename(new)
        except OSError:
            return old
    return new


def _settled(new: pathlib.Path, *olds: pathlib.Path) -> pathlib.Path:
    """Move the first earlier folder that exists forward to `new`."""
    for old in olds:
        place = _moved_forward(new, old)
        if place != new:
            return place
    return new


if "CUTLINE_CONFIG" in os.environ:
    CONFIG_DIR = pathlib.Path(os.environ["CUTLINE_CONFIG"])
else:
    CONFIG_DIR = _settled(pathlib.Path.home() / ".config" / "cutline",
                          pathlib.Path.home() / ".config" / "kerf",
                          pathlib.Path.home() / ".config" / "cut-proxies")

if "CUTLINE_TEMPLATES" in os.environ:
    TEMPLATE_DIR = pathlib.Path(os.environ["CUTLINE_TEMPLATES"])
else:
    TEMPLATE_DIR = _settled(pathlib.Path.home() / "Documents" / "Cutline",
                            pathlib.Path.home() / "Documents" / "Kerf",
                            pathlib.Path.home() / "Documents" / "cut-proxies")


# Defaults: Letter landscape, registration on, marks at a 10 mm inset,
# automatic arm length.
DEFAULT_SHEET = "Letter"
DEFAULT_CARD = "standard"

# The sheet this workflow produces: eight 63x88 cards, four across and two
# down, on Letter or A4 turned landscape, with the marks at the standard
# 10 mm inset. Nine-up needs a 3.5 mm inset and a portrait sheet, and the
# stock does not come in a size where nine fit at 10 mm, so eight is not a
# compromise - it is the layout.
DEFAULT_PORTRAIT = False
CARDS_PER_SHEET = 8
DEFAULT_PRESET = STARTING_NAME
DEFAULT_MARK_INSET_MM = regmarks.DEFAULT_INSET_MM
DEFAULT_MARK_THICKNESS_MM = regmarks.DEFAULT_THICKNESS_MM

# The eight-up centered grid. These settings put eight on the paper and place
# every card within 0.07 mm of where Silhouette Card Maker would, which is
# inside the quantization difference between SCM's integer-pixel layout and
# a centered grid computed in floats.
#
# bleed 0.625 and gap 0 is the pair that matters: Card Maker spaces cards
# 1.25 mm apart, and a centered grid expresses that as bleed on both sides.
CARD_SHEET_8UP = CenteredGridSettings(
    card_w_mm=63.0, card_h_mm=88.0, bleed_mm=0.625, gap_mm=0.0,
    margin_mm=10.0, cols=4, rows=2, rotation="upright",
    corner_radius_mm=3.2)

# Registration settings for the eight-up sheet, using standard marks.
CARD_SHEET_MARKS = {
    "silhouette": True,
    "regPattern": 3,
    "regInset": 10,
    "regLen": 0,  # 0 = automatic; stock landscape presets carry the resolved lengths.
    "regThickness": 1,
}

def settings_path() -> pathlib.Path:
    return CONFIG_DIR / "settings.json"


def load_settings() -> dict:
    with _SETTINGS_LOCK:
        path = settings_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _set_aside(path, exc)
            return {}
        if not isinstance(data, dict):
            _set_aside(path, "not a JSON object")
            return {}
        if data.get("engine") == "proxypress":  # the centered grid's earlier name
            data["engine"] = "centered"
        return data


def _set_aside(path: pathlib.Path, reason) -> None:
    """Keep a settings file that cannot be read as settings.json.bad, so the
    next save does not replace every setting with the one being saved."""
    kept = path.with_name(path.name + ".bad")
    try:
        path.replace(kept)
    except OSError as exc:
        logging.getLogger("cutline.config").warning("could not set aside %s: %s", path, exc)
        return
    logging.getLogger("cutline.config").warning("%s could not be read (%s); kept as %s", path, reason, kept)


def save_settings(data: dict) -> pathlib.Path:
    with _SETTINGS_LOCK:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        path = settings_path()
        return files.write(path, json.dumps(data, indent=2) + "\n", private=True)


# The standing blade-vs-sensor correction, in mm, measured once per machine
# with `cutline calibrate` and kept in settings.json. Positive x moves
# the cut right, positive y moves it down - the same sense as every other
# coordinate in this project.
def cut_offset() -> tuple[float, float]:
    s = load_settings().get("cut_offset_mm")
    if not isinstance(s, (list, tuple)) or len(s) < 2:
        return 0.0, 0.0
    try:
        x, y = float(s[0]), float(s[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            return 0.0, 0.0
        return x, y
    except (TypeError, ValueError, IndexError):
        return 0.0, 0.0


def save_cut_offset(dx: float, dy: float) -> pathlib.Path:
    try:
        x, y = float(dx), float(dy)
    except (TypeError, ValueError):
        raise ValueError(f"cut_offset must be numbers, got ({dx!r}, {dy!r})") from None
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"cut_offset must be finite numbers, got ({dx!r}, {dy!r})")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["cut_offset_mm"] = [round(x, 3), round(y, 3)]
        return save_settings(data)


# Where a cut that scans no marks is put: (right, down) in mm, and the least distance from the top
# at which such a job may start. Like the scan offset below, they belong to how a sheet sits in
# this cutter, not to a design.
def start_offset() -> tuple[float, float]:
    from . import graphtec
    stored = load_settings().get("start_offset_mm")
    if not isinstance(stored, (list, tuple)) or len(stored) != 2 or not graphtec.start_offset_allowed(stored):
        return 0.0, 0.0
    return float(stored[0]), float(stored[1])


def save_start_offset(right: float, down: float) -> pathlib.Path:
    from . import graphtec
    if not graphtec.start_offset_allowed((right, down)):
        raise ValueError(f"Set each cut start offset from {graphtec.START_OFFSET_MM.low:g} to "
                         f"{graphtec.START_OFFSET_MM.high:g} mm.")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["start_offset_mm"] = [round(float(right), 3), round(float(down), 3)]
        return save_settings(data)


def min_start_y() -> float:
    from . import graphtec
    stored = load_settings().get("min_start_y_mm")
    return float(stored) if graphtec.min_start_y_allowed(stored) else 0.0


def save_min_start_y(height: float) -> pathlib.Path:
    from . import graphtec
    if not graphtec.min_start_y_allowed(height):
        raise ValueError(f"Set the minimum start height from {graphtec.MIN_START_Y_MM.low:g} to "
                         f"{graphtec.MIN_START_Y_MM.high:g} mm.")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["min_start_y_mm"] = round(float(height), 3)
        return save_settings(data)


# How far the start of the registration-mark scan is moved, in mm: (right, down). It belongs to how
# a sheet sits in this cutter (on a mat Cutline has no setup for, the scan can start too far to one
# side and miss the first mark), not to a design, so it is kept here and every registered job starts
# its scan there.
def scan_offset() -> tuple[float, float]:
    from . import graphtec
    stored = load_settings().get("scan_offset_mm")
    if not isinstance(stored, (list, tuple)) or len(stored) != 2 or not graphtec.scan_offset_allowed(stored):
        return 0.0, 0.0
    return float(stored[0]), float(stored[1])


def save_scan_offset(right: float, down: float) -> pathlib.Path:
    from . import graphtec
    if not graphtec.scan_offset_allowed((right, down)):
        raise ValueError(f"Set each scan start offset from {graphtec.SCAN_OFFSET_MM.low:g} to "
                         f"{graphtec.SCAN_OFFSET_MM.high:g} mm.")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["scan_offset_mm"] = [round(float(right), 3), round(float(down), 3)]
        return save_settings(data)


# The kerf each kind of blade cuts with, in mm, by its key in tooling.BLADE_TYPES. A blade
# not listed has none. Send's cut settings read it, and a tool holder can override it.
MAX_BLADE_KERF_MM = 10.0        # kerf.MAX_WIDTH_MM


def _blade_kerf_mm(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and 0 <= value <= MAX_BLADE_KERF_MM else None


def blade_kerf() -> dict[str, float]:
    raw = load_settings().get("blade_kerf_mm")
    if not isinstance(raw, dict):
        return {}
    return {key: _blade_kerf_mm(value) for key, value in raw.items()
            if isinstance(key, str) and _blade_kerf_mm(value)}


def save_blade_kerf(blade: str, width_mm: float) -> pathlib.Path:
    width = _blade_kerf_mm(width_mm)
    if not isinstance(blade, str) or not blade or width is None:
        raise ValueError(f"A blade's kerf must be from 0 to {MAX_BLADE_KERF_MM:g} mm.")
    with _SETTINGS_LOCK:
        data = load_settings()
        table = {key: value for key, value in blade_kerf().items() if key != blade}
        if width:
            table[blade] = round(width, 3)
        data["blade_kerf_mm"] = table
        return save_settings(data)


def kerf_corners() -> tuple[str, float]:
    from . import kerf
    raw = load_settings()
    join = raw.get("kerf_join")
    if join not in kerf.JOINS:
        join = kerf.DEFAULT_JOIN
    limit = raw.get("kerf_limit")
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit) or not (1.0 <= limit <= 100.0):
        limit = kerf.DEFAULT_LIMIT
    return join, float(limit)


def save_kerf_corners(join: str, limit: float) -> pathlib.Path:
    from . import kerf
    if join not in kerf.JOINS:
        raise ValueError(f"Unknown kerf corner style: {join!r}")
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit) or not (1.0 <= limit <= 100.0):
        raise ValueError(f"Kerf miter limit must be from 1 to 100, got {limit!r}")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["kerf_join"] = join
        data["kerf_limit"] = round(float(limit), 2)
        return save_settings(data)


def template_dir() -> pathlib.Path:
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    return TEMPLATE_DIR


def tested_presets() -> set[str]:
    """Return preset names the user has confirmed as tested on this stock."""
    raw = load_settings().get("tested_presets")
    if not isinstance(raw, list):
        return set()
    return {item.strip() for item in raw if isinstance(item, str) and item.strip()}


def set_presets_tested(names, tested: bool = True) -> pathlib.Path:
    """Persist one or more preset names as user-tested (or clear them) in settings.json."""
    cleaned = [name.strip() for name in names if isinstance(name, str) and name.strip()]
    with _SETTINGS_LOCK:
        current = tested_presets()
        if tested:
            current.update(cleaned)
        else:
            current.difference_update(cleaned)
        data = load_settings()
        if current:
            data["tested_presets"] = sorted(current)
        else:
            data.pop("tested_presets", None)
        return save_settings(data)


def set_preset_tested(name: str, tested: bool = True) -> pathlib.Path:
    """Persist a single preset name as user-tested (or clear it) in settings.json."""
    return set_presets_tested((name,), tested=tested)


def is_preset_tested(preset, tested: set[str] | frozenset[str] | None = None) -> bool:
    """True when a preset is measured or explicitly marked tested by the user."""
    if preset is None:
        return False
    if getattr(preset, "origin", None) == "measured":
        return True
    known = tested_presets() if tested is None else tested
    name = getattr(preset, "name", preset)
    return isinstance(name, str) and name in known


FAVORITE_PREFIX = "★ "


def favorite_presets() -> set[str]:
    """Return preset names pinned near the top of the material list."""
    raw = load_settings().get("favorite_presets")
    if not isinstance(raw, list):
        return set()
    return {item.strip() for item in raw if isinstance(item, str) and item.strip()}


def set_preset_favorite(name: str, favorite: bool = True) -> pathlib.Path:
    """Persist a preset name as a favorite (or clear it) in settings.json."""
    cleaned = name.strip() if isinstance(name, str) else ""
    with _SETTINGS_LOCK:
        current = favorite_presets()
        if cleaned:
            if favorite:
                current.add(cleaned)
            else:
                current.discard(cleaned)
        data = load_settings()
        if current:
            data["favorite_presets"] = sorted(current)
        else:
            data.pop("favorite_presets", None)
        return save_settings(data)


def ordered_preset_choices(names, favorites: set[str] | frozenset[str] | None = None) -> list[tuple[str, str]]:
    """Return (preset_name, display_label) pairs: STARTING_NAME first, then
    favorited presets alphabetically, then remaining presets alphabetically."""
    pinned = favorite_presets() if favorites is None else favorites
    ordered = sorted(
        set(names),
        key=lambda name: (name != STARTING_NAME, name not in pinned, name.lower(), name),
    )
    return [(name, f"{FAVORITE_PREFIX}{name}" if name in pinned else name) for name in ordered]


def estimate_cut_job(job) -> tuple[int, float, int] | None:
    """Return (path_count, total_meters, rough_seconds) for a built Job without
    modifying the job or stream. Returns None when there are no paths to cut."""
    if job is None:
        return None
    paths = getattr(job, "paths", ())
    if not paths:
        return None
    action_groups = getattr(job, "action_groups", ())
    groups = ([(group.settings, group.paths) for group in action_groups]
              if action_groups else [(job.settings, paths)])
    origin = job.marks.origin_mm if getattr(job, "registration", False) and getattr(job, "marks", None) else (0.0, 0.0)
    pos = (float(origin[0]), float(origin[1]))
    total_cut_mm = 0.0
    total_travel_mm = 0.0
    total_seconds = 0.0
    # Silhouette speed indices are unitless; ~10 mm/s per step and ~150 mm/s
    # pen-up rapid travel give a consistent rough estimate for the UI.
    travel_mm_per_s = 150.0
    pen_overhead_s = 0.25
    for settings, group_paths in groups:
        passes = max(0, int(getattr(settings, "passes", 1) or 0))
        if passes <= 0 or not group_paths:
            continue
        pass_cut_mm = sum(path.length_mm() for path in group_paths)
        group_travel_mm = 0.0
        group_moves = 0
        for _ in range(passes):
            for path in group_paths:
                pts = getattr(path, "points", ())
                if not pts:
                    continue
                start_pt = pts[0]
                end_pt = pts[0] if getattr(path, "closed", False) else pts[-1]
                group_travel_mm += math.dist(pos, start_pt)
                pos = end_pt
                group_moves += 1
        total_cut_mm += pass_cut_mm * passes
        total_travel_mm += group_travel_mm
        speed_idx = max(1, int(getattr(settings, "speed", 5) or 5))
        light_passes = min(passes, max(0, int(getattr(settings, "light_passes", 0) or 0)))
        full_passes = passes - light_passes
        light_speed = max(1, int(getattr(settings, "light_speed", None) or speed_idx))
        cut_time_s = (
            (pass_cut_mm * light_passes) / (light_speed * 10.0)
            + (pass_cut_mm * full_passes) / (speed_idx * 10.0)
        )
        total_seconds += cut_time_s + (group_travel_mm / travel_mm_per_s) + (group_moves * pen_overhead_s)
    total_mm = total_cut_mm + total_travel_mm
    if total_mm <= 0.0:
        return None
    return len(paths), total_mm / 1000.0, max(1, int(round(total_seconds)))


def format_cut_estimate(job, *, include_paths: bool = False) -> str:
    """Format a concise read-only travel and duration estimate for Send."""
    est = estimate_cut_job(job)
    if est is None:
        return ""
    path_count, total_m, seconds = est
    dist = f"{total_m:.1f} m" if total_m >= 0.1 else f"{total_m:.2f} m"
    if seconds < 60:
        duration = f"~{seconds} s"
    else:
        minutes, rem = divmod(seconds, 60)
        duration = f"~{minutes} min" if rem == 0 else f"~{minutes}m {rem}s"
    if include_paths:
        paths_label = f"{path_count} {'path' if path_count == 1 else 'paths'}"
        return f"{paths_label} · {dist} · {duration}"
    return f"{dist} · {duration}"


def known_wireless_cutters() -> set[tuple[str, str]]:
    """Return (mode, identifier) pairs for wireless cutters verified before."""
    raw = load_settings().get("known_wireless_cutters")
    if not isinstance(raw, list):
        return set()
    found = set()
    for item in raw:
        if (isinstance(item, (list, tuple)) and len(item) == 2
                and isinstance(item[0], str) and isinstance(item[1], str)):
            mode, identifier = item[0].strip(), item[1].strip()
            if mode and identifier:
                found.add((mode, identifier))
    return found


def remember_wireless_cutter(mode: str, identifier: str) -> pathlib.Path | None:
    """Record a verified wireless cutter endpoint in settings.json."""
    mode = (mode or "").strip()
    identifier = (identifier or "").strip()
    if not mode or not identifier:
        return None
    with _SETTINGS_LOCK:
        current = known_wireless_cutters()
        if any(m == mode and i.casefold() == identifier.casefold() for m, i in current):
            return None
        current.add((mode, identifier))
        data = load_settings()
        data["known_wireless_cutters"] = [[m, i] for m, i in sorted(current)]
        return save_settings(data)


DESIGN_UI_DEFAULTS = {
    "sidebar_width": 300,
    "sidebar_width_user": False,
    "sidebar_collapsed": False,
    "properties_ratio": 0.45,
    "sidebar_split_user": False,
    "active_panel": "transform",
    "units": "mm",
    "rulers": True,
    "grid": False,
    "guides": True,
    "mat": True,
    "mat_grid": True,
    "cut_border": True,
    "print_border": False,
    "snap": False,
    "smart_snap": False,
}


def load_design_ui() -> dict:
    """Return persisted Design workspace layout and view preferences."""
    raw = load_settings().get("design_ui")
    state = dict(DESIGN_UI_DEFAULTS)
    if not isinstance(raw, dict):
        return state
    if isinstance(raw.get("sidebar_width"), (int, float)) and not isinstance(raw.get("sidebar_width"), bool):
        state["sidebar_width"] = max(220, min(560, int(round(raw["sidebar_width"]))))
    if isinstance(raw.get("properties_ratio"), (int, float)) and not isinstance(raw.get("properties_ratio"), bool):
        ratio = float(raw["properties_ratio"])
        if math.isfinite(ratio):
            state["properties_ratio"] = max(0.15, min(0.85, round(ratio, 3)))
    if isinstance(raw.get("active_panel"), str) and raw["active_panel"]:
        state["active_panel"] = raw["active_panel"]
    if raw.get("units") in ("mm", "in"):
        state["units"] = raw["units"]
    for key in ("sidebar_width_user", "sidebar_collapsed", "sidebar_split_user",
                "rulers", "grid", "guides", "mat", "mat_grid",
                "cut_border", "print_border", "snap", "smart_snap"):
        if isinstance(raw.get(key), bool):
            state[key] = raw[key]
    return state


def save_design_ui(updates: dict) -> pathlib.Path:
    """Persist Design workspace layout and view preferences into settings.json."""
    with _SETTINGS_LOCK:
        data = load_settings()
        current = load_design_ui()
        for key, value in updates.items():
            if key not in DESIGN_UI_DEFAULTS:
                continue
            if key == "sidebar_width" and isinstance(value, (int, float)) and not isinstance(value, bool):
                current[key] = max(220, min(560, int(round(value))))
            elif key == "properties_ratio" and isinstance(value, (int, float)) and not isinstance(value, bool):
                if math.isfinite(float(value)):
                    current[key] = max(0.15, min(0.85, round(float(value), 3)))
            elif key == "active_panel" and isinstance(value, str) and value:
                current[key] = value
            elif key == "units" and value in ("mm", "in"):
                current[key] = value
            elif isinstance(DESIGN_UI_DEFAULTS[key], bool) and isinstance(value, bool):
                current[key] = value
        data["design_ui"] = current
        return save_settings(data)


# Appearance: Dark, Light, or follow the system. A new install starts Dark,
# as the Craft apps do; a saved choice always wins.
THEMES = ("Dark", "Light", "System")
DEFAULT_THEME = "Dark"


def theme() -> str:
    """The saved theme, or Dark when none was ever chosen (or the file holds nonsense)."""
    saved = load_settings().get("theme")
    return saved if saved in THEMES else DEFAULT_THEME


def save_theme(name: str) -> pathlib.Path:
    if name not in THEMES:
        raise ValueError(f"unknown theme {name!r}; known: {', '.join(THEMES)}")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["theme"] = name
        return save_settings(data)


# Text size: the Craft apps' four steps, which scale the interface's type and
# nothing else. Default is the theme's own size; a saved value that is not one
# of these reads as Default.
TEXT_SIZES = {"Small": 0.83, "Default": 1.0, "Large": 1.17, "Larger": 1.33}
DEFAULT_TEXT_SIZE = "Default"


def text_size() -> str:
    """The saved text size, or Default when none was ever chosen (or the file holds nonsense)."""
    saved = load_settings().get("text_size")
    return saved if isinstance(saved, str) and saved in TEXT_SIZES else DEFAULT_TEXT_SIZE


def text_scale(name: str) -> float:
    """The factor a text size applies to the theme's type: 1 for Default and for anything unknown."""
    return TEXT_SIZES.get(name, 1.0) if isinstance(name, str) else 1.0


def save_text_size(name: str) -> pathlib.Path:
    if not isinstance(name, str) or name not in TEXT_SIZES:
        raise ValueError(f"unknown text size {name!r}; known: {', '.join(TEXT_SIZES)}")
    with _SETTINGS_LOCK:
        data = load_settings()
        data["text_size"] = name
        return save_settings(data)


RECENT_LIMIT = 10


def recent_designs() -> list[pathlib.Path]:
    """Studio's Open Recent: designs opened or saved, newest first, that still exist."""
    raw = load_settings().get("recent_designs")
    if not isinstance(raw, list):
        return []
    found = []
    for item in raw:
        if isinstance(item, str) and item:
            path = pathlib.Path(item)
            if path.is_file() and path not in found:
                found.append(path)
    return found[:RECENT_LIMIT]


def remember_design(path) -> pathlib.Path:
    """Put a design at the top of Open Recent."""
    path = pathlib.Path(path).resolve()
    with _SETTINGS_LOCK:
        data = load_settings()
        raw = data.get("recent_designs")
        previous = [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else []
        data["recent_designs"] = [str(path), *(item for item in previous if item != str(path))][:RECENT_LIMIT]
        return save_settings(data)


def clear_recent_designs() -> pathlib.Path:
    with _SETTINGS_LOCK:
        data = load_settings()
        data["recent_designs"] = []
        return save_settings(data)


def downloads_dir() -> pathlib.Path:
    """The desktop's Downloads folder: XDG user-dirs on Linux, ~/Downloads
    elsewhere, the home folder when neither exists."""
    home = pathlib.Path.home()
    user_dirs = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
    try:
        for line in user_dirs.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "XDG_DOWNLOAD_DIR":
                folder = pathlib.Path(value.strip().strip('"').replace("$HOME", str(home)))
                if folder.is_dir():
                    return folder
    except OSError:
        pass
    folder = home / "Downloads"
    return folder if folder.is_dir() else home


def save_folder() -> pathlib.Path:
    """Where a sheet or file save starts: the last folder saved to, else Downloads."""
    last = load_settings().get("last_save_folder")
    if isinstance(last, str) and last and pathlib.Path(last).is_dir():
        return pathlib.Path(last)
    return downloads_dir()


def remember_save_folder(path) -> pathlib.Path | None:
    folder = str(pathlib.Path(path).resolve().parent)
    with _SETTINGS_LOCK:
        data = load_settings()
        if data.get("last_save_folder") == folder:
            return None
        data["last_save_folder"] = folder
        try:
            return save_settings(data)
        except OSError:
            return None


def design_folder() -> pathlib.Path:
    """Where a new design is first saved: Cutline's templates folder."""
    try:
        return template_dir()
    except OSError:
        return pathlib.Path.home()
