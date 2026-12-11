"""What the menus held before they took the Craft apps' order (Cutline at 06115c3),
read from that commit's menu code, as `menu_label` spells a label. The menus may
move these, but none may go: both frontends' tests check every one is still in
some menu. One has a new name: Switch to Send is Send, since Send became a tab of
Design's dock and there is nothing to switch (operator, 2026-12-11)."""

from cutline.design_tools import menu_label

CRAFT_ORDER = ("File", "Edit", "Object", "Type", "Select", "Effect", "Cutter", "View", "Window", "Help")
"""StencilCraft's menu bar, with Cutline's Cutter menu in the place of its Machine menu."""

CUTTER = ("Refresh Cutters", "Check Status", "Scan for Cutters", "Dial In a Material", "Corner Test Cut",
          "Calibrate Cutter")
HELP = ("Setup Guide", "Troubleshoot a Cut", "Save Debug Log")

DESIGN = (
    # File
    "New", "Open", "Clear Recent", "Save", "Save As", "Save Selection", "Import", "Library", "Page Setup",
    "Export Print & Cut",
    # Edit
    "Undo", "Redo", "Select All", "Deselect", "Line Color", "Fill Color", "Cut", "Copy", "Paste", "Paste in Front",
    "Duplicate", "Delete",
    # View
    "Zoom In", "Zoom Out", "Fit to Page", "Fit to Mat", "Fit to Selection", "Fit All", "Left", "Right",
    "Millimetres (mm)", "Inches (in)", "Rulers", "Paper Grid", "Guides", "Cutting Mat", "Mat Grid", "Cut Border",
    "Print Border", "Crosshairs", "Page Focus", "Snap to Grid", "Smart Snapping", "Grid Settings",
    "Show or Hide Panels", "Send",
    # Object
    "Group", "Ungroup", "Rotate 90° Counterclockwise", "Rotate 90° Clockwise", "Flip Horizontally",
    "Flip Vertically", "Transform", "Bring to Front", "Bring Forward", "Send Backward", "Send to Back",
    "Align Left", "Center Horizontally", "Align Right", "Align Top", "Center Vertically", "Align Bottom",
    "Space Horizontally", "Space Vertically", "Replicate", "Nest", "Add Shape", "Triangle", "Right Triangle",
    "Diamond", "Pentagon", "Hexagon", "Octagon", "Star", "Heart", "Arrow", "Double Arrow", "Cross",
    "Add or Edit Text", "Rename", "Lock / Unlock", "Use Current Settings", "Tool Holder 1", "Tool Holder 2",
    # Path
    "Weld", "Subtract", "Subtract All", "Intersect", "Divide", "Crop", "Make Compound Path",
    "Release Compound Path", "Offset", "Simplify", "Convert to Path", "Text to Path", "Release Path",
    # Image
    "Place Image", "Import PixScan Photo", "Trace", "Trace and Bleed", "Image Effects",
    *CUTTER, *HELP,
)

SEND = (
    "Open", "Close Print File", "Save Paired Cut File", "Save Design and Material as .2mf", "Edit in Design",
    "Use Card Layout", "Export Cut Templates",
    "Design", "Layout", "Cut Job", "Cut Settings", "Advanced Send Settings", "Zoom In", "Zoom Out", "Fit Preview",
    *CUTTER, *HELP,
)
# The Send page Qt calls Printed Sheet and GTK calls Sheet.
SEND_SHEET = {"qt": "Printed Sheet", "gtk": "Sheet"}

# Design's panels before the dock became tabs (Cutline at f6605d6): the sections
# Properties showed and the panels its picker opened as windows. Each must still
# be reachable: as a Properties section or as a tab under Properties | Layers.
PANELS = {
    "qt": ("Cut and Fill", "Text", "Image", "Arrange", "Page Setup", "Grid and Guides", "Transform", "Replicate",
           "Path Operations", "Offset", "Trace", "Nest"),
    "gtk": ("Cut and Fill", "Image", "Page Setup", "Transform", "Replicate", "Trace", "Nest"),
}
# Each panel's command, where the menus have one: it selects the panel's tab now.
PANEL_COMMANDS = {
    "qt": {"Page Setup": "page", "Grid Settings": "grid", "Transform": "transform", "Replicate": "replicate",
           "Nest": "nesting", "Offset": "offset", "Trace": "trace", "Image Effects": "effects"},
    "gtk": {"Page Setup": "page", "Transform": "transform", "Replicate": "replicate", "Nest": "nesting",
            "Trace": "trace", "Image Effects": "effects"},
}


# What the StencilCraft work (agent/stencilcraft-reader at 56892b8) added. None of it is a
# menu command: controls in Design's Page tab (Page Setup) and Send's kerf controls, as the
# names desktop_help gives them, and a file type that Open, Import, drops and Save As take.
# Both frontends' tests (tests/test_stencilcraft_qt.py and _gtk.py) check each is still there.
PAGE_TAB_CONTROLS = ("Square (mm)", "L marks at the inset")
# Kerf is a cut setting: under Blade in Send's Cut Settings, and each blade's own in Advanced Options.
SEND_KERF_CONTROLS = ("Kerf (mm)", "Kerf corner join", "Kerf corner limit")
SEND_KERF_GROUP = "Blade kerf"
DESIGN_SUFFIXES = (".stencilcraft",)


def missing(found, expected):
    """The expected commands no label in `found` names, in their order."""
    have = {menu_label(label) for label in found}
    return [name for name in expected if name not in have]


def in_craft_order(titles):
    """Whether menu titles keep StencilCraft's order (any it lacks may be absent)."""
    names = [menu_label(title).replace("&", "") for title in titles]
    return names == [name for name in CRAFT_ORDER if name in names] and len(set(names)) == len(names)
