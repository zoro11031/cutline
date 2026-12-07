"""Cutline's .2mf package: a design with the materials it cuts with.

Like a 3MF project carries a slicer's print settings, a .2mf is a ZIP that
holds the design as `design.studio3`, each material as the preset JSON that
`presets.save` writes, under `materials/`, and `manifest.json` naming the
material Send should select. Opening one imports the design, adds its
materials to the local presets and selects the named one.

A design made in Cutline's Design travels as its project, `design.cutline.json`,
with its layers and every material they name. Beside a Studio3 design the
package stays version 1, which older releases open, ignoring the project; a
project alone makes it version 2, which they refuse by version.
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
PROJECT_VERSION = 2   # a package whose design is a Cutline project and no Studio3 document
DESIGN = "design.studio3"
PROJECT = "design.cutline.json"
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
    studio3: bytes | None
    materials: tuple[presets.Preset, ...]
    selected: str
    project: object = None   # an editor_model.Project, with its layers, or None


def write(path, studio3: bytes | None, materials, selected: str, project=None) -> None:
    """Write a .2mf holding this Studio3 document and/or Cutline project, and these presets."""
    from . import editor_model, studio3_paths
    from .studio3 import Studio3Error
    if studio3 is None and project is None:
        raise TwoMFError("A .2mf needs a design.")
    if studio3 is not None:
        try:
            studio3_paths.load_vectors(studio3)
        except Studio3Error as exc:
            raise TwoMFError(f"The design is not a readable Studio3 document: {exc}") from exc
    materials = list({preset.name: preset for preset in materials}.values())
    if selected not in {preset.name for preset in materials}:
        raise TwoMFError(f"The selected material {selected!r} is not in the package.")
    missing = sorted({layer.material for layer in getattr(project, "layers", ()) if layer.material}
                     - {preset.name for preset in materials})
    if missing:
        raise TwoMFError(f"The package lacks the material {missing[0]!r} a layer cuts with.")
    names = [f"materials/{number:02d}.json" for number in range(1, len(materials) + 1)]
    manifest = {"format": FORMAT, "version": VERSION if studio3 is not None else PROJECT_VERSION,
                "materials": names, "selected": selected}
    if studio3 is not None:
        manifest["design"] = DESIGN
    if project is not None:
        manifest["project"] = PROJECT
    path = Path(path)
    # Written beside the target and moved over it, so a failed save keeps the old file.
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
            if studio3 is not None:
                archive.writestr(DESIGN, studio3)
            if project is not None:
                archive.writestr(PROJECT, json.dumps(editor_model.project_document(project)) + "\n")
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
            version = manifest.get("version")
            if version not in (VERSION, PROJECT_VERSION):
                raise TwoMFError(f"This .2mf is version {version}; "
                                 f"this Cutline reads versions {VERSION} and {PROJECT_VERSION}. Update Cutline.")
            names = manifest.get("materials")
            design_name = manifest.get("design", DESIGN if version == VERSION else None)
            project_name = manifest.get("project")
            if (not isinstance(names, list) or not 0 < len(names) <= MAX_MATERIALS
                    or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names)
                    or not all(isinstance(n, (str, type(None))) for n in (design_name, project_name))
                    or (design_name is None and project_name is None)):
                raise TwoMFError("The package's list of materials is not usable.")
            parts = [name for name in (MANIFEST, design_name, project_name, *names) if name]
            if sum(sizes.get(name, 0) for name in parts) > MAX_BYTES:
                raise TwoMFError("The package is too large.")
            design = member(design_name) if design_name else None
            project = _project(member(project_name)) if project_name else None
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
    missing = sorted({layer.material for layer in getattr(project, "layers", ()) if layer.material}
                     - {preset.name for preset in materials})
    if missing:
        raise TwoMFError(f"The package lacks the material {missing[0]!r} a layer cuts with.")
    return Package(design, tuple(materials), selected, project)


def layer_materials(project, cutter=presets.DEFAULT_CUTTER):
    """The saved materials a project's layers cut with, to pack beside it."""
    out = []
    for layer in getattr(project, "layers", ()):
        if layer.material:
            try:
                out.append(presets.get(layer.material, cutter))
            except KeyError:
                raise TwoMFError(f"Layer {layer.name!r} cuts with {layer.material!r}, "
                                 "which is not saved here. Choose a saved material for it.") from None
    return out


def _project(data):
    from . import editor_model
    try:
        return editor_model.project_from_document(json.loads(data))
    except ValueError as exc:   # JSON errors are ValueErrors too
        raise TwoMFError(f"{PROJECT} is not a usable Cutline design: {exc}") from exc


def install(package: Package, cutter=presets.DEFAULT_CUTTER, source="package") -> str:
    """Add the package's materials; return the name to select (see install_all)."""
    return install_all(package, cutter, source)[package.selected]


def project_for(package: Package, names):
    """The package's project with each layer's material under the name it was
    installed as (install_all), or None."""
    if package.project is None:
        return None
    return dataclasses.replace(package.project, layers=tuple(
        dataclasses.replace(layer, material=names.get(layer.material, layer.material))
        for layer in package.project.layers))


def install_all(package: Package, cutter=presets.DEFAULT_CUTTER, source="package") -> dict[str, str]:
    """Add the package's materials to the local presets; return each one's
    name here, by its name in the package.

    A material already here with the same cut settings, under its name, its
    "Name · Personal" listing or an earlier "Name (…)" rename, is reused.
    Another one is saved as a personal preset, renamed when its name is taken,
    so opening a package never changes a material already saved.
    """
    installed = {}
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
        installed[preset.name] = name
    return installed
