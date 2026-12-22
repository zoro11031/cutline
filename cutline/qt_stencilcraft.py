"""StencilCraft documents in the Qt Design window: Import and drops bring the whole
design in (layers, curves, fills, holders), not plain outlines. Kept apart from
qt_design so that file only calls in here."""

from __future__ import annotations

from . import editor_model as model, stencilcraft


def import_design(design, path):
    """Import… or a drop of a StencilCraft document: merged into the open design as one
    undo step. Returns True when the file was one this handles, whatever came of it."""
    if path.suffix.casefold() != ".stencilcraft":
        return False
    try:
        project, added, notes = model.import_design(design.project, path)
    except (OSError, ValueError) as error:
        design.message(f"Could not import {path.name}: {error}", level="warning")
        return True
    design.history.commit(project)
    design.refresh(added)
    design.sync_page()
    design.canvas.redraw()
    design.refresh_status()
    unit = "object" if len(added) == 1 else "objects"
    if notes:
        design.message(notes, kind="import")
    else:
        design.message(f"Imported {len(added)} {unit} from {path.name}.")
    return True


def opened(design, path):
    """After File > Open: a StencilCraft document's grid and snap settings shown in Design."""
    if path.suffix.casefold() != ".stencilcraft":
        return
    view = stencilcraft.view_settings(design.project)
    if "spacing" in view:
        design.spacing.setValue(view["spacing"])
    if "divisions" in view:
        design.grid_divisions.setValue(view["divisions"])
    if "style" in view:
        design.grid_style.setCurrentIndex(design.grid_style.findData(view["style"]))
        design.show_grid.setChecked(view["shown"])
    if "snap" in view:
        design.snap.setChecked(view["snap"])
        design.smart_snap.setChecked(view["smart"])
    design.canvas.redraw()


def save_design(design, path):
    """Save the design; a StencilCraft document takes Design's grid and snap settings."""
    project = design.project
    if path.suffix.casefold() == ".stencilcraft":
        project = stencilcraft.with_view(project, spacing=design.spacing.value(),
                                         divisions=design.grid_divisions.value(),
                                         style=design.grid_style.currentData(), shown=design.show_grid.isChecked(),
                                         snap=design.snap.isChecked(), smart=design.smart_snap.isChecked())
    return model.save_design(path, project)
