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
import zipfile

from . import presets

FORMAT = "cutline-2mf"
VERSION = 1
DESIGN = "design.studio3"
MANIFEST = "manifest.json"
# A .2mf is opened from anywhere, so nothing inside is read past this size.
MAX_MEMBER = 64 * 1024 * 1024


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
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
        archive.writestr(DESIGN, studio3)
        for name, preset in zip(names, materials):
            archive.writestr(name, json.dumps(dataclasses.asdict(preset), indent=2) + "\n")


def _member(archive, name):
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise TwoMFError(f"The package has no {name}.") from None
    if info.file_size > MAX_MEMBER:
        raise TwoMFError(f"{name} in the package is too large.")
    return archive.read(info)


def _preset(raw, name) -> presets.Preset:
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
        raise TwoMFError(f"{name} is not a material.")
    fields = {field.name for field in dataclasses.fields(presets.Preset)}
    preset = presets.Preset(**{"description": "", "origin": "derived", "settings": {},
                               **{key: value for key, value in raw.items() if key in fields}})
    try:
        if not isinstance(preset.settings, dict):
            raise TypeError("settings is not a mapping")
        preset.cut_settings()
    except (TypeError, ValueError) as exc:
        raise TwoMFError(f"{name} has unusable cut settings: {exc}") from exc
    return preset


def read(path) -> Package:
    """Read and check a .2mf without changing anything on this machine."""
    try:
        with zipfile.ZipFile(path) as archive:
            try:
                manifest = json.loads(_member(archive, MANIFEST))
            except ValueError as exc:
                raise TwoMFError(f"{MANIFEST} is not valid JSON: {exc}") from exc
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
                raise TwoMFError("This is not a Cutline .2mf package.")
            if manifest.get("version") != VERSION:
                raise TwoMFError(f"This .2mf is version {manifest.get('version')}; "
                                 f"this Cutline reads version {VERSION}. Update Cutline.")
            names = manifest.get("materials")
            if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
                raise TwoMFError("The package lists no materials.")
            design = _member(archive, str(manifest.get("design") or DESIGN))
            materials = []
            for name in names:
                try:
                    raw = json.loads(_member(archive, name))
                except ValueError as exc:
                    raise TwoMFError(f"{name} is not valid JSON: {exc}") from exc
                materials.append(_preset(raw, name))
    except (zipfile.BadZipFile, OSError) as exc:
        raise TwoMFError(f"Could not read the .2mf package: {exc}") from exc
    selected = manifest.get("selected")
    if selected not in {preset.name for preset in materials}:
        raise TwoMFError("The package does not say which of its materials to use.")
    return Package(design, tuple(materials), selected)


def install(package: Package, cutter=presets.DEFAULT_CUTTER, source="package") -> str:
    """Add the package's materials to the local presets; return the name to select.

    A material that matches one already here by name and cut settings is
    reused. Another one is saved as a personal preset, renamed when its name
    is taken, so opening a package never changes a material already saved.
    """
    selected = package.selected
    for preset in package.materials:
        catalog = presets.all_presets(cutter)
        known = {name.casefold(): item for name, item in catalog.items()}
        existing = known.get(preset.name.casefold())
        if existing is not None and existing.cut_settings() == preset.cut_settings():
            name = existing.name
        else:
            name, number = preset.name, 1
            while name.casefold() in known:
                number += 1
                name = f"{preset.name} ({source}{'' if number == 2 else f' {number - 1}'})"
            # Factory links are dropped: they would replace the factory row here.
            presets.save(dataclasses.replace(preset, name=name, factory_id="", factory_group="",
                                             factory_holder=None, factory_tool="", factory_action=""))
        if preset.name == package.selected:
            selected = name
    return selected
