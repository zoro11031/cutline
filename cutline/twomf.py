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

A StencilCraft design travels byte for byte as `design.stencilcraft`, alone:
that is version 3, which releases before it refuse by version rather than
misread. Its layers' materials, holders and overrides are the ones Cutline
wrote into the document's own "cutline" member (cutline/stencilcraft.py).
"""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path
import zipfile

from . import config, files, graphtec, presets, toolpath
from .graphtec import CutSettings

FORMAT = "cutline-2mf"
VERSION = 1
PROJECT_VERSION = 2   # a package whose design is a Cutline project and no Studio3 document
STENCILCRAFT_VERSION = 3   # a package whose design is a StencilCraft document, and nothing else
VERSIONS = (VERSION, PROJECT_VERSION, STENCILCRAFT_VERSION)
DESIGN = "design.studio3"
PROJECT = "design.cutline.json"
STENCILCRAFT = "design.stencilcraft"
MANIFEST = "manifest.json"
# A .2mf is opened from anywhere, so the whole package is read within this size
# and material count.
MAX_BYTES = 64 * 1024 * 1024
MAX_MATERIALS = 64
_SETTING_TYPES = {field.name: set(field.type.replace(" ", "").split("|"))
                  for field in dataclasses.fields(CutSettings)}
# What a packaged material may hold: the widest any cutter takes (Send clamps to the one in use).
_PRESSURE = max(device.max_pressure for device in graphtec.DEVICES)
_SPEED = max(device.max_speed for device in graphtec.DEVICES)
_SETTING_RANGES = {"force": (1, _PRESSURE), "light_force": (1, _PRESSURE), "speed": (1, _SPEED),
                   "light_speed": (1, _SPEED), "passes": (1, graphtec.MAX_PASSES),
                   "light_passes": (0, graphtec.MAX_PASSES), "depth": (0, 10), "light_depth": (0, 10), "acceleration": (0, 3),
                   "holder": (1, 2), "blade_diameter_mm": (0, 10), "corner_start_mm": (0, 10),
                   "corner_end_mm": (0, 10), "overcut_mm": (0, 10)}
_SETTING_CHOICES = {"path_order": set(toolpath.PATH_ORDERS), "pass_order": set(toolpath.PASS_ORDERS)}
SEND_MODES = ("line", "fill", "layer")


class TwoMFError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Package:
    studio3: bytes | None
    materials: tuple[presets.Preset, ...]
    selected: str
    project: object = None   # an editor_model.Project, with its layers, or None
    cutter: str = ""         # the cutter its materials were saved for; "" in packages from before it was recorded
    # Send's groups as saved: (mode, ((key, material, holder, on, order), ...)), or None
    send: tuple | None = None
    stencilcraft: bytes | None = None   # a StencilCraft document, byte for byte

    @property
    def design(self):
        """The design document as packed: Studio3 or StencilCraft bytes, or None."""
        return self.studio3 if self.studio3 is not None else self.stencilcraft


def is_stencilcraft(data) -> bool:
    """Whether design bytes are a StencilCraft document (JSON) rather than Studio3."""
    return isinstance(data, (bytes, bytearray)) and data.lstrip()[:1] == b"{"


def _stencilcraft_project(data):
    """A StencilCraft document's layers, with what Cutline wrote about them."""
    from . import stencilcraft
    try:
        project = stencilcraft.layer_project(None, data=bytes(data))
    except ValueError as exc:   # ImportError_ is a ValueError
        raise TwoMFError(f"{STENCILCRAFT} is not a usable StencilCraft design: {exc}") from exc
    from . import editor_model
    # Layers with no settings of their own send as one job, as the document itself does.
    return project if any(editor_model._configured(layer) for layer in project.layers) else None


def design_parts(path, package=None):
    """What Send keeps to save a design again as a .2mf: its document bytes and,
    where it has layers with settings, its project."""
    path = Path(path)
    if package is not None:
        return package.design, package.project
    suffix = path.suffix.lower()
    if suffix == ".studio3":
        return path.read_bytes(), None
    if suffix == ".stencilcraft":
        data = path.read_bytes()
        return data, _stencilcraft_project(data)
    return None, None



def write(path, studio3: bytes | None, materials, selected: str, project=None, *, cutter="", send=None) -> None:
    """Write a .2mf holding this Studio3 document and/or Cutline project, and these presets. A material named
    twice is packed once, as first given (Send's edited copy goes first). `cutter` names the model the materials
    are for; `send` is Send's groups, (mode, rows) as Package.send. Design bytes that are a StencilCraft
    document are packed alone, byte for byte, as version 3; their layers come from the document."""
    from . import editor_model, studio3_paths
    from .studio3 import Studio3Error
    stencilcraft = None
    if is_stencilcraft(studio3):
        stencilcraft, studio3 = bytes(studio3), None
        project = _stencilcraft_project(stencilcraft)
    if studio3 is None and project is None and stencilcraft is None:
        raise TwoMFError("A .2mf needs a design.")
    if studio3 is not None:
        try:
            studio3_paths.load_vectors(studio3)
        except Studio3Error as exc:
            raise TwoMFError(f"The design is not a readable Studio3 document: {exc}") from exc
    first = {}
    for preset in materials:
        first.setdefault(preset.name, preset)
    materials = list(first.values())
    if send is not None:
        send = _send(send)
    if selected not in {preset.name for preset in materials}:
        raise TwoMFError(f"The selected material {selected!r} is not in the package.")
    missing = sorted({layer.material for layer in getattr(project, "layers", ()) if layer.material}
                     - {preset.name for preset in materials})
    if missing:
        raise TwoMFError(f"The package lacks the material {missing[0]!r} a layer cuts with.")
    names = [f"materials/{number:02d}.json" for number in range(1, len(materials) + 1)]
    manifest = {"format": FORMAT, "version": (STENCILCRAFT_VERSION if stencilcraft is not None else
                                              VERSION if studio3 is not None else PROJECT_VERSION),
                "materials": names, "selected": selected}
    if stencilcraft is not None:
        manifest["stencilcraft"] = STENCILCRAFT
    elif studio3 is not None:
        manifest["design"] = DESIGN
    if project is not None and stencilcraft is None:
        manifest["project"] = PROJECT
    if cutter:
        manifest["cutter"] = cutter
    if send is not None:
        manifest["send"] = {"mode": send[0], "groups": [list(row) for row in send[1]]}
    path = Path(path)
    # Written beside the target and moved over it, so a failed save keeps the old file.
    with files.replacing(path) as temp:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
            if stencilcraft is not None:
                archive.writestr(STENCILCRAFT, stencilcraft)
            elif studio3 is not None:
                archive.writestr(DESIGN, studio3)
            if project is not None and stencilcraft is None:
                archive.writestr(PROJECT, json.dumps(editor_model.project_document(project)) + "\n")
            for name, preset in zip(names, materials):
                archive.writestr(name, json.dumps(preset.document(), indent=2) + "\n")
        read(temp)  # Apply the same format and size checks before replacing an existing file.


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


def _in_range(key, value) -> bool:
    """A value any cutter could take, for the settings that have a range or a set of choices."""
    if value is None or isinstance(value, bool):
        return True
    if key in _SETTING_RANGES:
        low, high = _SETTING_RANGES[key]
        return low <= value <= high
    if key in _SETTING_CHOICES:
        return value in _SETTING_CHOICES[key]
    return True


def _send(value):
    """Send's groups as a package keeps them, every field checked: (mode, ((key, material, holder, on, order), ...))."""
    try:
        mode, rows = value
        rows = tuple(tuple(row) for row in rows)
    except (TypeError, ValueError):
        raise TwoMFError("Invalid Send group entries in manifest.json.") from None
    if mode not in SEND_MODES or len(rows) > 500:
        raise TwoMFError("Invalid Send group entries in manifest.json.")
    keys = set()
    for row in rows:
        if (len(row) != 5 or not isinstance(row[0], str) or not 0 < len(row[0]) <= 200 or row[0] in keys
                or not isinstance(row[1], str) or len(row[1]) > 100
                or not (row[2] is None or (type(row[2]) is int and row[2] in (1, 2)))
                or type(row[3]) is not bool or type(row[4]) is not int or not 1 <= row[4] <= len(rows)):
            raise TwoMFError("Invalid Send group entries in manifest.json.")
        keys.add(row[0])
    return mode, rows


def material(raw, name) -> presets.Preset:
    """A material from the package, every field checked. Factory links are not
    read: they would replace the factory row they point at."""
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
        raise TwoMFError(f"{name} is not a material.")
    text = {key: raw.get(key, default) for key, default in
            (("description", ""), ("origin", "derived"), ("note", ""))}
    settings = raw.get("settings", {})
    if not all(isinstance(value, str) for value in text.values()):
        raise TwoMFError(f"{name}: description, origin, and note must be strings.")
    if not isinstance(settings, dict):
        raise TwoMFError(f"{name}: settings must be an object.")
    settings = presets.with_stage_names(settings)
    for key, value in settings.items():
        if key == "pass_stages":
            continue  # validated with the total and the final settings below
        if key not in _SETTING_TYPES:
            raise TwoMFError(f"{name} has an unknown cut setting {key!r}.")
        if not _fits(value, _SETTING_TYPES[key]) or not _in_range(key, value):
            raise TwoMFError(f"{name} has an unusable value for {key}: {value!r}.")
    try:
        CutSettings(**settings).stages()
    except ValueError as exc:
        raise TwoMFError(f"{name} has unusable pass stages: {exc}") from exc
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
            if type(version) is not int or version not in VERSIONS:
                raise TwoMFError(f"This .2mf is version {version}; this Cutline reads versions "
                                 f"{', '.join(map(str, VERSIONS))}. Update Cutline.")
            stencilcraft_name = manifest.get("stencilcraft")
            if version == STENCILCRAFT_VERSION:
                # A StencilCraft design comes alone, under exactly its own name.
                if "design" in manifest or "project" in manifest:
                    raise TwoMFError("The package holds a StencilCraft design and another design; it is not usable.")
                if stencilcraft_name != STENCILCRAFT:
                    raise TwoMFError(f"The package's StencilCraft design must be {STENCILCRAFT}.")
                limit = _stencilcraft_limit()
                if sizes.get(STENCILCRAFT, 0) > limit:
                    raise TwoMFError(f"{STENCILCRAFT} is larger than the {limit // (1024 * 1024)} MiB a "
                                     "StencilCraft document may be.")
            elif stencilcraft_name is not None:
                raise TwoMFError(f"A version {version} package cannot hold a StencilCraft design.")
            names = manifest.get("materials")
            design_name = manifest.get("design", DESIGN if version == VERSION else None)
            project_name = manifest.get("project")
            if (not isinstance(names, list) or not 0 < len(names) <= MAX_MATERIALS
                    or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names)
                    or not all(isinstance(n, (str, type(None))) for n in (design_name, project_name))
                    or (version == VERSION and not design_name) or (version == PROJECT_VERSION and not project_name)
                    or (version == STENCILCRAFT_VERSION and not stencilcraft_name)):
                raise TwoMFError("Invalid material list in manifest.json (expected 1 to 64 unique paths).")
            parts = [name for name in (MANIFEST, design_name, project_name, stencilcraft_name, *names) if name]
            if sum(sizes.get(name, 0) for name in parts) > MAX_BYTES:
                raise TwoMFError(f"Package exceeds the {MAX_BYTES // (1024 * 1024)} MiB limit.")
            design = member(design_name) if design_name else None
            project = _project(member(project_name)) if project_name else None
            stencilcraft = None
            if stencilcraft_name:
                if stencilcraft_name not in sizes:
                    raise TwoMFError(f"The package has no {stencilcraft_name}.")
                # Read no further than the cap, whatever the member's header claims.
                with archive.open(stencilcraft_name) as stream:
                    stencilcraft = stream.read(_stencilcraft_limit() + 1)
                if len(stencilcraft) > _stencilcraft_limit():
                    raise TwoMFError(f"{STENCILCRAFT} is larger than a StencilCraft document may be.")
                project = _stencilcraft_project(stencilcraft)
            materials = []
            for name in names:
                try:
                    raw = json.loads(member(name))
                except ValueError as exc:
                    raise TwoMFError(f"{name} is not valid JSON: {exc}") from exc
                materials.append(material(raw, name))
    except TwoMFError:
        raise
    # The archive errors include RuntimeError, which also covers JSON nested too deep.
    except (OSError, *files.ARCHIVE_ERRORS) as exc:
        raise TwoMFError(f"Could not read the .2mf package: {exc}") from exc
    selected = manifest.get("selected")
    if len({preset.name for preset in materials}) != len(materials):
        raise TwoMFError("The package has duplicate material names.")
    if not isinstance(selected, str) or selected not in {preset.name for preset in materials}:
        raise TwoMFError("The package does not say which of its materials to use.")
    cutter = manifest.get("cutter", "")
    if not isinstance(cutter, str) or len(cutter) > 100:
        raise TwoMFError("The package names its cutter in a form Cutline cannot read.")
    send = manifest.get("send")
    if send is not None:
        if not isinstance(send, dict):
            raise TwoMFError("Invalid Send group entries in manifest.json.")
        send = _send((send.get("mode"), send.get("groups")))
    missing = sorted({layer.material for layer in getattr(project, "layers", ()) if layer.material}
                     - {preset.name for preset in materials})
    if missing:
        raise TwoMFError(f"The package lacks the material {missing[0]!r} a layer cuts with.")
    return Package(design, tuple(materials), selected, project, cutter, send, stencilcraft)


def _stencilcraft_limit():
    from . import stencilcraft
    return stencilcraft.MAX_BYTES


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
    name here, by its name in the package (see install_materials)."""
    return install_materials(package.materials, cutter, source, PACKAGE_NOTE)


PACKAGE_NOTE = "Added from a .2mf package. Not cut on this machine."


def install_materials(materials, cutter=presets.DEFAULT_CUTTER, source="package",
                      note=PACKAGE_NOTE) -> dict[str, str]:
    """Add materials to the local presets; return each one's name here, by its given name.

    A material already here with the same cut settings, under its name, its
    "Name · Personal" listing or an earlier "Name (…)" rename, is reused.
    Another one is saved as a personal preset, renamed when its name is taken,
    so adding materials never changes one already saved. It is saved as
    derived whatever it claims: a cut measured elsewhere was not measured on
    this machine, and "measured" silences the untested warning.
    """
    # save() updates by raw identity, including edits hidden on this cutter.
    # A removed material may also have left its tested flag behind.
    reserved = {item.factory_id or item.name for _, item in presets._read_presets(presets.user_dir())}
    reserved.update(config.tested_presets())
    installed = {}
    for preset in materials:
        catalog = presets.all_presets(cutter)
        base = preset.name.casefold()
        name = next((label for label, item in catalog.items()
                     if label.casefold() in (base, f"{base} · personal") or label.casefold().startswith(f"{base} (")
                     if item.cut_settings() == preset.cut_settings()), None)
        if name is None:
            taken = {label.casefold() for label in catalog}
            name, number = preset.name, 1
            while name in reserved or name.casefold() in taken:
                number += 1
                name = f"{preset.name} ({source}{'' if number == 2 else f' {number - 1}'})"
            presets.save(_installed_copy(preset, name, note))
        installed[preset.name] = name
    return installed


def _installed_copy(preset: presets.Preset, name: str, note: str = PACKAGE_NOTE) -> presets.Preset:
    """The material as it is saved here: derived, whatever it claims, since a
    cut checked on another machine was not checked on this one."""
    return dataclasses.replace(preset, name=name, origin="derived",
                               note=f"{note} {preset.note}" if preset.note else note)


def cutter_note(package, cutter):
    """What to tell the user when the package's materials were saved for another cutter, or ""."""
    if package.cutter and package.cutter != cutter:
        model = cutter.removeprefix("Silhouette ")
        return (f"Its materials were saved for the {package.cutter.removeprefix('Silhouette ')}; "
                f"check their settings on the {model}.")
    return ""


def send_rows(package, names):
    """The package's Send groups as Send's rows {key: (on, material, holder, order)}, each material under the
    name it was installed as; None when the package carries none. A material not saved here stays as named, so
    Send holds that group off and says so."""
    if package.send is None:
        return None
    mode, rows = package.send
    return mode, {key: (on, names.get(material, material), holder, order) for key, material, holder, on, order in rows}


def from_send(project, studio3, mode, rows, edited, cutter):
    """What Save Design and Material packs, as Send shows it now: (studio3, materials, project, send).

    `rows` are Send's groups {key: (on, material, holder, order)} for `mode`. A design's layers take their
    group's material, holder, on/off and order; groups by line or fill color (or by layer in a Studio3
    file) travel as `send`. `edited` is the selected material with Send's edits, packed first so it wins over
    the saved copy of the same name. A design also gets a Studio3 document beside its project when one can be
    written, so releases that read only Studio3 still open it. One with Score lines or uncut objects does not:
    those releases read every outline in a Studio3 document as a cut."""
    from . import actions, editor_model, studio3_export
    rows = dict(rows or {})
    labels = {actions.CURRENT_SETTINGS, *actions.HOLDER_SETTINGS.values()}
    send = None
    if (project is not None and mode == "layer" and project.layers
            and rows.keys() <= {layer.name for layer in project.layers}
            and all(row[1] not in actions.HOLDER_SETTINGS.values() for row in rows.values())):
        by_name = rows
        listed = editor_model.layer_list(project)
        layers = []
        for layer in listed:
            if layer.name in by_name:
                on, material, holder, _ = by_name[layer.name]
                layer = dataclasses.replace(layer, cut=bool(on), holder=holder,
                                            material="" if material in labels else material)
            layers.append(layer)
        order = {key: row[3] for key, row in by_name.items()}
        layers.sort(key=lambda layer: order.get(layer.name, len(order) + 1))
        project = dataclasses.replace(project, layers=tuple(layers))
    elif mode in SEND_MODES and rows:
        send = (mode, tuple((key, material, holder, bool(on), order)
                            for key, (on, material, holder, order) in sorted(rows.items(), key=lambda kv: kv[1][3])))
    if project is not None and studio3 is None and studio3_export.cuts_every_outline(project):
        try:
            studio3, _ = studio3_export.document(project, images=False)
        except studio3_export.ExportError:
            studio3 = None   # the project alone: a version 2 package
    named = [material for _key, (_on, material, _holder, _order) in sorted(rows.items(), key=lambda kv: kv[1][3])
             if material not in labels and material != edited.name]
    materials = [edited]
    for name in dict.fromkeys(named):
        try:
            materials.append(presets.get(name, cutter))
        except KeyError:
            raise TwoMFError(f"A group cuts with {name!r}, which is not saved here. Choose a saved material for it.") \
                from None
    materials += layer_materials(project, cutter)
    return studio3, materials, project, send


@dataclasses.dataclass(frozen=True)
class OpenedCutFile:
    """A cut file as Send opens it. The package fields are None unless it is a .2mf."""
    artwork: object
    design: bytes | None
    package: object = None
    names: dict | None = None
    material: str | None = None
    project: object = None


def open_cut_file(path, cutter, page=None) -> OpenedCutFile:
    """Read a cut file for Send. A .2mf installs its materials for *cutter*;
    a .studio3 keeps its bytes so it can be saved into a .2mf later."""
    from . import importer
    path = Path(path)
    suffix = path.suffix.lower()
    package = read(path) if suffix == ".2mf" else None
    if package is None:
        artwork = importer.load(path, page=page)
        design, project = design_parts(path)
        return OpenedCutFile(artwork, design, project=project)
    names = install_all(package, cutter, path.stem)
    return OpenedCutFile(importer.package_artwork(path, package), package.design, package, names,
                         names[package.selected], project_for(package, names))
