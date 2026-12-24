"""Export saved material presets to a file, and import them from one.

A presets file is JSON: {"format": "cutline-presets", "version": 1,
"cutter": ..., "materials": [preset, ...]}, each preset as `presets.save`
writes it, without a factory link. Importing adds the materials as
`twomf.install_materials` does: a material already saved is never changed,
a taken name gets a renamed copy, and every imported material is saved as
untested on this machine.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib

from . import files, presets, twomf

FORMAT = "cutline-presets"
VERSION = 1
SUFFIX = ".json"
MAX_BYTES = 4 * 1024 * 1024
MAX_PRESETS = 1024
IMPORT_NOTE = "Imported from a presets file. Not cut on this machine."


class PresetFileError(ValueError):
    pass


def exportable(cutter=presets.DEFAULT_CUTTER) -> dict[str, presets.Preset]:
    """The presets saved on this machine, as the material list names them for *cutter*:
    personal presets and saved changes to factory and built-in ones."""
    return {name: preset for name, (preset, path) in presets._catalog_entries(cutter).items()
            if path is not None}


def export(path, names=None, cutter=presets.DEFAULT_CUTTER) -> list[str]:
    """Write the named saved presets (all of them when *names* is None) to *path*;
    return the names written."""
    saved = exportable(cutter)
    chosen = sorted(saved) if names is None else list(dict.fromkeys(names))
    if not chosen:
        raise PresetFileError("There are no saved presets to export.")
    unknown = [name for name in chosen if name not in saved]
    if unknown:
        raise PresetFileError(f"‘{unknown[0]}’ is not a saved preset.")
    materials = []
    for name in chosen:
        fields = dataclasses.asdict(saved[name])
        materials.append({key: value for key, value in fields.items() if not key.startswith("factory_")})
    document = {"format": FORMAT, "version": VERSION, "cutter": cutter, "materials": materials}
    files.write(pathlib.Path(path), json.dumps(document, indent=2, ensure_ascii=False) + "\n")
    return chosen


def read(path) -> tuple[tuple[presets.Preset, ...], str]:
    """The materials in a presets file and the cutter they were saved for,
    every field checked, without changing anything on this machine."""
    path = pathlib.Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise PresetFileError(f"{path.name} is too large to be a presets file.")
        document = files.parse_json(path.read_text(encoding="utf-8"))
    except PresetFileError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise PresetFileError(f"Could not read {path.name}: {exc}") from exc
    except ValueError as exc:
        raise PresetFileError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise PresetFileError(f"{path.name} is not a Cutline presets file.")
    version = document.get("version")
    if type(version) is not int or version != VERSION:
        raise PresetFileError(f"{path.name} is version {version}; this Cutline reads version {VERSION}. "
                              "Update Cutline.")
    cutter = document.get("cutter", "")
    if not isinstance(cutter, str) or len(cutter) > 100:
        raise PresetFileError(f"{path.name} names its cutter in a form Cutline cannot read.")
    raw = document.get("materials")
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_PRESETS:
        raise PresetFileError(f"{path.name} has no usable list of presets.")
    try:
        materials = tuple(twomf.material(item, f"Preset {number}") for number, item in enumerate(raw, 1))
    except twomf.TwoMFError as exc:
        raise PresetFileError(str(exc)) from exc
    if len({preset.name for preset in materials}) != len(materials):
        raise PresetFileError(f"{path.name} has duplicate preset names.")
    return materials, cutter


@dataclasses.dataclass(frozen=True)
class Imported:
    names: dict[str, str]    # each preset's name here, by its name in the file
    added: tuple[str, ...]   # names newly saved; the rest matched presets already here
    cutter: str              # the cutter the file was saved for

    def summary(self, cutter: str) -> str:
        count = len(self.names)
        text = f"Imported {count} preset{'' if count == 1 else 's'}"
        same = count - len(self.added)
        if same:
            text += f"; {same} {'was' if same == 1 else 'were'} already saved"
        text += "."
        if self.cutter and self.cutter != cutter:
            text += (f" They were saved for the {self.cutter.removeprefix('Silhouette ')}; "
                     f"check their settings on the {cutter.removeprefix('Silhouette ')}.")
        return text


def import_file(path, cutter=presets.DEFAULT_CUTTER) -> Imported:
    """Add the presets in *path* to this machine without changing any saved one."""
    materials, saved_for = read(path)
    before = set(presets.all_presets(cutter))
    names = twomf.install_materials(materials, cutter, "imported", IMPORT_NOTE)
    added = tuple(name for name in names.values() if name not in before)
    return Imported(names, added, saved_for)
