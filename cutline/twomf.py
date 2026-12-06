"""Cutline's .2mf package: a Studio3 design with the materials it cuts with.

Like a 3MF project carries a slicer's print settings, a .2mf is a ZIP that
holds the design as `design.studio3`, each material as the preset JSON that
`presets.save` writes, under `materials/`, and `manifest.json` naming the
material Send should select. Opening one imports the design, adds its
materials to the local presets and selects the named one.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
from pathlib import Path
import tempfile
import zipfile
import zlib

from . import presets
from .graphtec import CutSettings

FORMAT = "cutline-2mf"
VERSION = 1
DESIGN = "design.studio3"
MANIFEST = "manifest.json"
# A .2mf is opened from anywhere, so the whole package is read within this size
# and material count.
MAX_BYTES = 64 * 1024 * 1024
MAX_MATERIALS = 64
_SETTING_TYPES = {field.name: set(field.type.replace(" ", "").split("|"))
                  for field in dataclasses.fields(CutSettings)}


class TwoMFError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Package:
    studio3: bytes
    materials: tuple[presets.Preset, ...]
    selected: str


def write(path, studio3: bytes, materials, selected: str) -> None:
    """Write a .2mf holding this Studio3 document and these presets."""
    from . import studio3_paths
    from .studio3 import Studio3Error
    try:
        studio3_paths.load_vectors(studio3)
    except Studio3Error as exc:
        raise TwoMFError(f"The design is not a readable Studio3 document: {exc}") from exc
    materials = list({preset.name: preset for preset in materials}.values())
    if selected not in {preset.name for preset in materials}:
        raise TwoMFError(f"The selected material {selected!r} is not in the package.")
    names = [f"materials/{number:02d}.json" for number in range(1, len(materials) + 1)]
    manifest = {"format": FORMAT, "version": VERSION, "design": DESIGN,
                "materials": names, "selected": selected}
    path = Path(path)
    # Written beside the target and moved over it, so a failed save keeps the old file.
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
            archive.writestr(DESIGN, studio3)
            for name, preset in zip(names, materials):
                archive.writestr(name, json.dumps(dataclasses.asdict(preset), indent=2) + "\n")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _fits(value, allowed) -> bool:
    if value is None:
        return "None" in allowed
    if isinstance(value, bool):
        return "bool" in allowed
    if isinstance(value, int):
        return "int" in allowed or "float" in allowed
    if isinstance(value, float):
        return "float" in allowed and math.isfinite(value)
    return isinstance(value, str) and "str" in allowed


def _preset(raw, name) -> presets.Preset:
    """A material from the package, every field checked. Factory links are not
    read: they would replace the factory row they point at."""
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
        raise TwoMFError(f"{name} is not a material.")
    text = {key: raw.get(key, default) for key, default in
            (("description", ""), ("origin", "derived"), ("note", ""))}
    settings = raw.get("settings", {})
    if not all(isinstance(value, str) for value in text.values()) or not isinstance(settings, dict):
        raise TwoMFError(f"{name} has a field of the wrong type.")
    for key, value in settings.items():
        if key not in _SETTING_TYPES:
            raise TwoMFError(f"{name} has an unknown cut setting {key!r}.")
        if not _fits(value, _SETTING_TYPES[key]):
            raise TwoMFError(f"{name} has an unusable value for {key}: {value!r}.")
    return presets.Preset(raw["name"], settings=settings, **text)


def read(path) -> Package:
    """Read and check a .2mf without changing anything on this machine."""
    try:
        with zipfile.ZipFile(path) as archive:
            sizes = {info.filename: info.file_size for info in archive.infolist()}

            def member(name):
                if name not in sizes:
                    raise TwoMFError(f"The package has no {name}.")
                return archive.read(name)

            try:
                manifest = json.loads(member(MANIFEST)) if sizes.get(MANIFEST, 0) <= MAX_BYTES else None
            except ValueError as exc:
                raise TwoMFError(f"{MANIFEST} is not valid JSON: {exc}") from exc
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
                raise TwoMFError("This is not a Cutline .2mf package.")
            if manifest.get("version") != VERSION:
                raise TwoMFError(f"This .2mf is version {manifest.get('version')}; "
                                 f"this Cutline reads version {VERSION}. Update Cutline.")
            names = manifest.get("materials")
            design_name = manifest.get("design", DESIGN)
            if (not isinstance(names, list) or not 0 < len(names) <= MAX_MATERIALS
                    or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names)
                    or not isinstance(design_name, str)):
                raise TwoMFError("The package's list of materials is not usable.")
            if sum(sizes.get(name, 0) for name in (MANIFEST, design_name, *names)) > MAX_BYTES:
                raise TwoMFError("The package is too large.")
            design = member(design_name)
            materials = []
            for name in names:
                try:
                    raw = json.loads(member(name))
                except ValueError as exc:
                    raise TwoMFError(f"{name} is not valid JSON: {exc}") from exc
                materials.append(_preset(raw, name))
    except TwoMFError:
        raise
    # RuntimeError covers encrypted members, unknown compression and nesting too deep.
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, zlib.error) as exc:
        raise TwoMFError(f"Could not read the .2mf package: {exc}") from exc
    selected = manifest.get("selected")
    if selected not in {preset.name for preset in materials}:
        raise TwoMFError("The package does not say which of its materials to use.")
    return Package(design, tuple(materials), selected)


def install(package: Package, cutter=presets.DEFAULT_CUTTER, source="package") -> str:
    """Add the package's materials to the local presets; return the name to select.

    A material already here with the same cut settings, under its name, its
    "Name · Personal" listing or an earlier "Name (…)" rename, is reused.
    Another one is saved as a personal preset, renamed when its name is taken,
    so opening a package never changes a material already saved.
    """
    selected = package.selected
    for preset in package.materials:
        catalog = presets.all_presets(cutter)
        base = preset.name.casefold()
        name = next((label for label, item in catalog.items()
                     if label.casefold() in (base, f"{base} · personal") or label.casefold().startswith(f"{base} (")
                     if item.cut_settings() == preset.cut_settings()), None)
        if name is None:
            taken = {label.casefold() for label in catalog}
            name, number = preset.name, 1
            while name.casefold() in taken:
                number += 1
                name = f"{preset.name} ({source}{'' if number == 2 else f' {number - 1}'})"
            presets.save(dataclasses.replace(preset, name=name))
        if preset.name == package.selected:
            selected = name
    return selected
