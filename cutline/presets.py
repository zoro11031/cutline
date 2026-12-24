"""Factory, starting, and locally saved blade presets."""

from __future__ import annotations

import dataclasses
from datetime import date
from functools import lru_cache
import hashlib
import json
import logging
import pathlib
import re
import tempfile

from . import files, graphtec
from .geometry import UnknownName
from .graphtec import CutSettings

_log = logging.getLogger("cutline.presets")


@dataclasses.dataclass(frozen=True)
class Preset:
    name: str
    description: str
    origin: str                 # silhouette | recovered | derived | measured
    settings: dict
    note: str = ""
    factory_id: str = ""
    factory_group: str = ""
    factory_holder: int | None = None
    factory_tool: str = ""
    factory_action: str = ""

    def cut_settings(self) -> CutSettings:
        return CutSettings(**self.settings)

    def document(self) -> dict:
        # Keep plain presets and packages readable by versions without pass stages.
        data = dataclasses.asdict(self)
        if data["settings"].get("pass_stages") in ((), []):
            del data["settings"]["pass_stages"]
        return data


STARTING_NAME = "Silhouette starting point"
SAVED_NOTE = "Untested."
# Notes earlier versions wrote into saved presets, in today's wording.
_NOTE_WORDING = {
    "Saved without a recorded test. Never cut as part of this project’s verification.": SAVED_NOTE,
    "Your saved settings. Not marked as tested yet.": SAVED_NOTE,
    "Never cut in this project.": "Untested.",
}


def display_note(preset: Preset | None, *, tested: bool = False) -> str:
    """Short provenance line under Material. Hides untested notes once marked tested."""
    if preset is None:
        return ""
    text = preset.note or preset.description
    if preset.origin == "measured":
        return text
    if tested:
        lower = text.casefold()
        if (text == SAVED_NOTE
                or "not tested" in lower
                or "not marked as tested" in lower
                or "untested" in lower
                or "never cut" in lower):
            return ""
    return text

DEFAULT_CUTTER = "Silhouette Cameo 4"

# Keep former names usable by existing projects and command lines.
_LEGACY: tuple[Preset, ...] = (
    Preset(
        name="310 gsm black-core",
        description="Older settings for 310 gsm black-core stock.",
        origin="derived",
        settings=dict(force=35, speed=25, depth=7, passes=4,
                      blade_diameter_mm=0.9,
                      sharpen_corners=False, media=135, acceleration=1),
        note="Untested.",
    ),
    Preset(
        name="330 gsm black-core",
        description="Older settings for 330 gsm black-core stock.",
        origin="derived",
        settings=dict(force=35, speed=25, depth=7, passes=4,
                      blade_diameter_mm=0.9,
                      sharpen_corners=False, media=135, acceleration=1),
        note="Untested.",
    ),
    Preset(
        name="Coverstock (Silhouette)",
        description="Factory preset for heavy cardstock.",
        origin="silhouette",
        settings=dict(force=33, speed=1, depth=7, passes=2,
                      blade_diameter_mm=0.9, media=135,
                      acceleration=1),
        note="From Silhouette Studio.",
    ),
    Preset(
        name="300 gsm cardstock",
        description="Older settings for 300 gsm cardstock.",
        origin="derived",
        settings=dict(force=32, speed=2, depth=6, passes=2,
                      blade_diameter_mm=0.9, media=135,
                      acceleration=1),
        note="Derived from Studio cardstock (untested).",
    ),
    Preset(
        name="Cardstock (Silhouette)",
        description="Factory preset for plain cardstock.",
        origin="silhouette",
        settings=dict(force=20, speed=4, depth=3, passes=1,
                      blade_diameter_mm=0.9, media=122,
                      acceleration=3),
        note="From Silhouette Studio.",
    ),
    Preset(
        name="Card Maker reference (cardstock + laminate)",
        description="Settings for laminated cardstock.",
        origin="guide",
        settings=dict(force=33, speed=25, depth=7, passes=4,
                      blade_diameter_mm=0.9, media=135,
                      acceleration=3),
        note="From Alan Cha's Silhouette Card Maker guide.",
    ),
    Preset(
        name="Card Maker starting point",
        description="One pass for a material test.",
        origin="guide",
        settings=dict(force=25, speed=25, depth=7, passes=1,
                      blade_diameter_mm=0.9, media=135,
                      acceleration=3),
        note="From the Silhouette Card Maker guide.",
    ),
    Preset(
        name="Cameo 4 starting point",
        description="One pass for a material test.",
        origin="guide",
        settings=dict(force=25, speed=25, depth=7, passes=1,
                      blade_diameter_mm=0.9, media=135,
                      acceleration=3),
        note="From the Silhouette Card Maker guide.",
    ),
    Preset(
        name="Deep-cut blade, 330 gsm",
        description="Older settings for a deep-cut blade and heavy card.",
        origin="derived",
        settings=dict(force=30, speed=1, passes=2, blade_diameter_mm=2.0,
                      media=135, acceleration=1),
        note="Untested.",
    ),
    Preset(
        name="Plain paper test",
        description="Cut a sample from ordinary paper.",
        origin="silhouette",
        settings=dict(force=15, speed=10, depth=2, passes=1,
                      blade_diameter_mm=0.9, media=132,
                      acceleration=3),
        note="Studio Print Paper preset.",
    ),
    Preset(
        name="Pen, no blade",
        description="Draw the cut lines with a sketch pen.",
        origin="silhouette",
        settings=dict(force=18, speed=10, passes=1, blade_diameter_mm=0.0,
                      media=132, acceleration=3),
        note="Studio Silhouette Sketch Pen preset.",
    ),
)

_LEGACY_BY_NAME = {p.name: p for p in _LEGACY}

# The bundled subset is documented against Studio's material database.
# Loading the factory file adds its complete catalog and current revisions.
_STARTING = dataclasses.replace(
    _LEGACY_BY_NAME["Card Maker starting point"], name=STARTING_NAME,
    settings={**_LEGACY_BY_NAME["Card Maker starting point"].settings, "track_enhancing": True},
    description="One pass to see how your material cuts.",
    note="From the Silhouette Card Maker guide. Test on an offcut first.")

_FACTORY_REFERENCE = {
    "Coverstock": "Coverstock (Silhouette)",
    "Cardstock": "Cardstock (Silhouette)",
    "Print Paper": "Plain paper test",
    "Silhouette Sketch Pen": "Pen, no blade",
}

_FORMER_BUILTIN = (_STARTING, *(dataclasses.replace(
    _LEGACY_BY_NAME[previous], name=name,
    settings={**_LEGACY_BY_NAME[previous].settings, "track_enhancing": name in ("Cardstock", "Coverstock")},
    note="From Silhouette Studio factory settings.")
    for name, previous in _FACTORY_REFERENCE.items()),
    # Studio's factory settings, as its own material table records them.
    *(Preset(name, "Silhouette Studio factory setting.", "silhouette",
             dict(force=force, speed=speed, passes=passes, depth=depth, track_enhancing=True),
             "From Silhouette Studio factory settings.")
      for name, force, speed, passes, depth in (
          ("Adhesive-Backed Cardstock", 29, 3, 1, 4), ("Textured Cardstock", 30, 4, 1, 3),
          ("Glitter Cardstock", 33, 3, 2, 6), ("Chipboard", 33, 1, 2, 5))))
BUILTIN = (_STARTING,)
_LEGACY_BY_NAME.update((preset.name, preset) for preset in _FORMER_BUILTIN if preset != _STARTING)
BUILTIN_BY_NAME = {preset.name: preset for preset in BUILTIN}


@lru_cache(maxsize=4)
def _factory_rows(path, signature):
    from . import materials
    return materials.load(path)


def factory_presets(cutter=DEFAULT_CUTTER):
    from . import materials

    path = materials.find_condition_csv()
    if path is None:
        return {}
    try:
        stat = path.stat()
        rows = _factory_rows(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size))
    except (OSError, ValueError):
        return {}
    return {name: Preset(**materials.as_preset(row, name))
            for name, row in materials.cutter_divisions(rows, cutter, False).items()}


def user_dir() -> pathlib.Path:
    from . import config
    return config.CONFIG_DIR / "presets"


def bundled_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent / "profiles"


_READ: dict = {}


def _read_presets(folder: pathlib.Path):
    """(path, Preset) for each preset file in *folder*. A folder is read again
    only when a file in it is added, removed or changed."""
    paths = sorted(folder.glob("*.json"))
    try:
        stamp = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in paths)
    except OSError:
        stamp = None
    cached = _READ.get(folder)
    if stamp is not None and cached is not None and cached[0] == stamp:
        return cached[1]
    presets = tuple(_parse_presets(paths))
    if stamp is not None:
        _READ[folder] = (stamp, presets)
    return presets


def with_stage_names(settings):
    """Settings saved by a fork build before upstream's Staged Passes, which called the stages pass_layers."""
    if "pass_layers" not in settings:
        return settings
    rest = {key: value for key, value in settings.items() if key != "pass_layers"}
    return {"pass_stages": settings["pass_layers"], **rest}
def _unusable(raw) -> str:
    """Which field of a preset file holds a value of the wrong type, or ""."""
    from . import twomf  # twomf imports this module
    for key in ("description", "origin", "note", "factory_id", "factory_group", "factory_tool", "factory_action"):
        if not isinstance(raw.get(key, ""), str):
            return key
    if type(raw.get("factory_holder")) not in (type(None), int):
        return "factory_holder"
    for key, value in raw.get("settings", {}).items():
        if key == "pass_stages":
            continue  # checked with the finished settings
        if key not in twomf._SETTING_TYPES or not twomf._fits(value, twomf._SETTING_TYPES[key]) \
                or (isinstance(value, int) and abs(value) > 10**6):  # too large for a float, or for any setting
            return f"settings.{key}"
    return ""


def _parse_presets(paths):
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            _log.warning("skipped preset %s: %s", path, exc)
            continue
        name = (raw.get("name") or path.stem) if isinstance(raw, dict) else None
        if not isinstance(name, str) or not isinstance(raw.get("settings", {}), dict):
            _log.warning("skipped preset %s: not a preset file", path)
            continue
        settings = raw["settings"] = with_stage_names(raw.get("settings", {}))
        if field := _unusable(raw):
            _log.warning("skipped preset %s: unusable %s", path, field)
            continue
        if "pass_stages" in settings or settings.get("light_passes"):
            # The old sliders allowed zero, which the cutter received as one.
            for key in ("light_force", "light_speed"):
                if type(settings.get(key)) is int and settings[key] == 0:
                    settings[key] = 1
            try:
                CutSettings(**settings).stages()
            except (TypeError, ValueError) as exc:
                _log.warning("skipped preset %s: %s", path, exc)
                continue
        yield path, Preset(
            name=name,
            description=raw.get("description", ""),
            origin=raw.get("origin", "derived"),
            settings=settings,
            note=_NOTE_WORDING.get(raw.get("note", ""), raw.get("note", "")),
            factory_id=raw.get("factory_id", ""),
            factory_group=raw.get("factory_group", ""),
            factory_holder=raw.get("factory_holder"),
            factory_tool=raw.get("factory_tool", ""),
            factory_action=raw.get("factory_action", ""),
        )


def _catalog_entries(cutter, *, include_user=True):
    """Map each displayed name to its preset and optional user file."""
    out = {name: (preset, None) for name, preset in
           {**BUILTIN_BY_NAME, **factory_presets(cutter)}.items()}
    for folder, user in ((bundled_dir(), False), (user_dir(), True)):
        if user and not include_user:
            break
        by_factory = {}
        for label, (factory, _) in out.items():
            by_factory.setdefault(factory.factory_id, label)
        for path, preset in _read_presets(folder):
            if preset.factory_id:
                label = by_factory.get(preset.factory_id)
                if label is not None:
                    out[label] = dataclasses.replace(preset, name=label), path if user else None
            else:
                label = preset.name
                if label in out and out[label][0].factory_id:
                    label += " · Personal"
                out[label] = dataclasses.replace(preset, name=label), path if user else None
    return out


def all_presets(cutter=DEFAULT_CUTTER) -> dict[str, Preset]:
    """Starting point, factory materials for this cutter, and local presets."""
    return {name: preset for name, (preset, _) in _catalog_entries(cutter).items()}


def predates_software_overcut(name: str, cutter=DEFAULT_CUTTER) -> bool:
    """True for a preset you saved before Software Overcut existed.

    Its file has no software_overcut entry, so it now gets the option's
    default (on, as in Studio) instead of the uncut-over seams it was saved with.
    """
    entry = _catalog_entries(cutter).get(name)
    return bool(entry and entry[1] is not None and "software_overcut" not in entry[0].settings)


SOFTWARE_OVERCUT_NOTICE = (
    "Software Overcut is now on for {name}. To cut as before, turn it off in More Cut Options "
    "and update the preset.")


def describe(preset: Preset, settings: CutSettings) -> str:
    depth = "Manual / off" if settings.depth is None else str(settings.depth)
    summary = (f"Blade depth {depth} · Force {settings.force} · Speed {settings.speed}"
               f" · Passes {settings.passes}")
    return "\n".join(filter(None, (preset.note or preset.description, summary)))


def for_context(preset, cutter, holder, *, tool=None, action=None):
    """Resolve one compatible variant of a selected factory material."""
    if not preset.factory_group:
        if preset.factory_holder not in (None, holder):
            raise ValueError(f"No compatible variant of {preset.name} for Holder {holder}.")
        return preset
    matches = [item for item in all_presets(cutter).values()
               if item.factory_group == preset.factory_group
               and item.factory_holder in (None, holder)
               and (not tool or item.factory_tool in ("", tool))
               and (not action or item.factory_action in ("", action))]
    if not matches:
        raise ValueError(f"No compatible variant of {preset.name} for Holder {holder}.")
    def specificity(item):
        return (item.factory_holder == holder, bool(tool and item.factory_tool == tool),
                bool(action and item.factory_action == action))
    best = max(map(specificity, matches))
    choices = [item for item in matches if specificity(item) == best]
    if preset in choices:
        return preset
    if len(choices) == 1:
        return choices[0]
    raise ValueError(f"Choose a {preset.name} variant for Holder {holder}.")


ALIASES = {
    "card maker reference": "Card Maker reference (cardstock + laminate)",
    "card maker": "Card Maker reference (cardstock + laminate)",
    "cardstock + laminate": "Card Maker reference (cardstock + laminate)",
    "cardstock and laminate": "Card Maker reference (cardstock + laminate)",
    "scm reference": "Card Maker reference (cardstock + laminate)",
    "scm starting point": STARTING_NAME,
    "starting point": STARTING_NAME,
}


def get(name: str, cutter=DEFAULT_CUTTER) -> Preset:
    presets = all_presets(cutter)
    if name in presets:
        return presets[name]
    # Be forgiving about case and spacing, since these get typed.
    want = name.lower().strip()
    for catalog in (presets, _LEGACY_BY_NAME):
        if ALIASES.get(want) in catalog:
            return catalog[ALIASES[want]]
        for key, value in catalog.items():
            if key.lower() == want:
                return value
    raise UnknownName(f"unknown preset {name!r}; known: "
                   + ", ".join(sorted(presets)))


def save_blade_settings(name: str, *, force: int, speed: int, depth: int | None,
                        passes: int, blade_options=None, new_name: str | None = None,
                        cutter=DEFAULT_CUTTER) -> pathlib.Path | None:
    """Save edited blade settings, retaining any unspecified preset options."""
    preset = get(name, cutter)
    settings = dict(preset.settings, force=force, speed=speed, depth=depth, passes=passes)
    settings.update(blade_options or {})
    if "pass_stages" in settings:
        CutSettings(**settings).stages()
    # Record Software Overcut, so a preset saved now is never taken for one that predates it.
    settings.setdefault("software_overcut", preset.cut_settings().software_overcut)
    if new_name is not None:
        new_name = new_name.strip()
        if not new_name:
            raise ValueError("Enter a preset name.")
        if any(new_name.casefold() == name.casefold() for name in all_presets(cutter)):
            raise ValueError("A preset with that name already exists.")
        preset = dataclasses.replace(preset, name=new_name, factory_id="", factory_group="",
                                     factory_holder=None, factory_tool="", factory_action="")
    elif (CutSettings(**settings) == preset.cut_settings()
          and not ("software_overcut" in settings and predates_software_overcut(name, cutter))):
        return None
    elif not preset.factory_id and preset.name.endswith(" · Personal"):
        entry = _catalog_entries(cutter).get(preset.name)
        if entry is not None and entry[1] is not None:
            stored_name = next((stored.name for path, stored in _read_presets(user_dir())
                                if path == entry[1]), preset.name)
            preset = dataclasses.replace(preset, name=stored_name)
    return save(dataclasses.replace(
        preset, origin="derived", settings=settings, description="Settings you saved.",
        note=SAVED_NOTE))


def save_tested_settings(name, settings, cutter):
    name = name.strip()
    if not name:
        raise ValueError("Enter a material name.")
    if any(name.casefold() == existing.casefold() for existing in all_presets(cutter)):
        raise ValueError("That preset name already exists. Add a detail such as the weight or finish.")
    preset = Preset(name, f"Tested on {cutter}.", "measured", dataclasses.asdict(settings),
                    f"Clean cut checked on {date.today().isoformat()} with {cutter}.")
    return save(preset)


def restore_default_materials() -> tuple[int, pathlib.Path | None]:
    """Restore shipped presets and back up the overridden user files."""
    folder = user_dir()
    shipped = set(BUILTIN_BY_NAME) | {preset.name for preset in _FORMER_BUILTIN}
    for device in graphtec.DEVICES:
        shipped.update(factory_presets(device.name))
    shipped.update(preset.name for _, preset in _read_presets(bundled_dir()))
    overrides = [path for path, preset in _read_presets(folder)
                 if preset.factory_id or (preset.name in shipped and preset.origin == "derived"
                                          and preset.description == "Settings you saved.")]
    if not overrides:
        return 0, None
    backup = pathlib.Path(tempfile.mkdtemp(prefix="material-backup-", dir=folder))
    moved = []
    try:
        for path in overrides:
            path.rename(backup / path.name)
            moved.append(path)
    except OSError:
        for path in reversed(moved):
            (backup / path.name).rename(path)
        backup.rmdir()
        raise
    return len(moved), backup


def removal_action(name: str, cutter=DEFAULT_CUTTER) -> str:
    """Return the action available for the selected catalog entry."""
    entry = _catalog_entries(cutter).get(name)
    if entry is None or entry[1] is None:
        return ""
    return "restore" if name in _catalog_entries(cutter, include_user=False) else "delete"


@dataclasses.dataclass(frozen=True)
class RemovalPrompt:
    """The confirmation for removing a preset, and what to say once it is done."""
    title: str
    body: str
    confirm: str
    done: str


def removal_prompt(name: str, action: str) -> RemovalPrompt:
    """Wording for removal_action's "restore" or "delete", shared by both windows."""
    if action == "restore":
        return RemovalPrompt("Revert to Default",
                             f"Remove saved changes to '{name}' and restore the original settings?",
                             "Revert", f"Restored '{name}'.")
    return RemovalPrompt("Delete Preset", f"Delete the saved preset '{name}'?", "Delete Preset", f"Deleted '{name}'.")


def delete_preset(name: str, cutter=DEFAULT_CUTTER) -> bool:
    """Remove only the user file that supplies this displayed preset."""
    entry = _catalog_entries(cutter).get(name)
    if entry is None or entry[1] is None:
        return False
    try:
        entry[1].unlink()
    except OSError:
        return False
    return True


def save(preset: Preset) -> pathlib.Path:
    folder = user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    identity = preset.factory_id or preset.name
    existing = {(item.factory_id or item.name): path for path, item in _read_presets(folder)}
    path = existing.get(identity)
    if path is None:
        slug = re.sub(r"[^a-z0-9._-]+", "-", preset.name.lower().replace(",", ""))
        slug = slug.strip(".-")[:100] or "preset"
        path = folder / f"{slug}.json"
        if path.exists():
            suffix = hashlib.sha256(identity.encode()).hexdigest()[:12]
            path = folder / f"{slug}-{suffix}.json"
    return files.write(path, json.dumps(preset.document(), indent=2) + "\n")
