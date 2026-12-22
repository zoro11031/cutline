"""StencilCraft documents in the GTK Design window: Import and drops bring the whole
design in (layers, curves, fills, holders), not plain outlines. Kept apart from
editor.py so that file only calls in here."""

from __future__ import annotations

from . import editor_model, stencilcraft


def import_design(design, path):
    """Import… or a drop of a StencilCraft document: merged into the open design as one
    undo step. Returns True when the file was one this handles, whatever came of it."""
    if path.suffix.casefold() != ".stencilcraft":
        return False
    try:
        project, added, notes = editor_model.import_design(design.project, path)
    except (OSError, ValueError) as error:
        design.show_message(f"Could not import {path.name}: {error}", level="warning")
        return True
    design.history.commit(project)
    design.refresh_objects(added)
    design.refresh_page()
    design.refresh_status()
    unit = "object" if len(added) == 1 else "objects"
    if notes:
        design.show_message(notes, kind="import")
    else:
        design.show_message(f"Imported {len(added)} {unit} from {path.name}.")
    return True


def opened(design, path):
    """After File > Open: a StencilCraft document's grid and snap settings shown in Design."""
    from . import design_tools
    if path.suffix.casefold() != ".stencilcraft":
        return
    view = stencilcraft.view_settings(design.project)
    if "spacing" in view:
        design.grid_spacing.set_value(view["spacing"])
    if "divisions" in view:
        design.grid_divisions.set_value(view["divisions"])
    if "style" in view:
        design.grid_style.set_selected(list(design_tools.GRID_STYLES).index(view["style"]))
        design.show_grid.set_active(view["shown"])
    if "snap" in view:
        design.snap.set_active(view["snap"])
        design.smart_snap.set_active(view["smart"])
    design.canvas.queue_draw()


def save_design(design, path):
    """Save the design; a StencilCraft document takes Design's grid and snap settings."""
    from . import design_tools
    project = design.project
    if path.suffix.casefold() == ".stencilcraft":
        project = stencilcraft.with_view(project, spacing=design.grid_spacing.get_value(),
                                         divisions=design.grid_divisions.get_value(),
                                         style=list(design_tools.GRID_STYLES)[design.grid_style.get_selected()],
                                         shown=design.show_grid.get_active(), snap=design.snap.get_active(),
                                         smart=design.smart_snap.get_active())
    return editor_model.save_design(path, project)
