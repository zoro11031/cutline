"""Names, shortcuts and icons shared by both editors. The icons are the Craft apps'
(VectorCraft and Lucide), from icons.py, on a 24-unit grid."""

from dataclasses import dataclass
import math
from pathlib import Path

from .editor_model import ADD_SHAPE_TIP, ALIGNMENTS, KINDS, bounds, rotate_point
from .geometry import MM_PER_INCH, Rect
from .icons import ICONS
from .sources import EMBROIDERY_SUFFIXES


@dataclass(frozen=True)
class Tool:
    name: str
    shortcut: str
    hint: str
    strokes: tuple[tuple[tuple[float, float], ...], ...]
    widths: tuple[float, ...] = ()   # each stroke's pen width in grid units; empty: ICON_PEN
    fills: tuple = ()                # (polygon, alpha) drawn solid

    @property
    def label(self):
        """What the user sees. The text tool keeps its internal name, Type."""
        return "Text" if self.name == "Type" else self.name

    @property
    def tooltip(self):
        title = f"{self.label} ({self.shortcut})" if self.shortcut else self.label
        return f"{title}\n{self.hint}"

    def pens(self):
        """Each stroke with its pen width, for the painters of both frontends."""
        return tuple(zip(self.strokes, self.widths or (ICON_PEN,) * len(self.strokes)))


ICON_PEN = 1.75


def _icon(key):
    """A Tool's drawing, from the Craft icon set in icons.py."""
    icon = ICONS[key]
    return {"strokes": icon.strokes, "widths": icon.widths, "fills": icon.fills}


RECTANGLE, ROUNDED_RECTANGLE, ELLIPSE, LINE = KINDS
TURN_LEFT = ICONS["turn_left"].strokes
TURN_RIGHT = ICONS["turn_right"].strokes
TRANSFORM_MODES = ("Transform", "Rotate", "Scale")
TRANSFORM_FIELDS = (("x", "X", "X (mm)"), ("y", "Y", "Y (mm)"),
                    ("width", "W", "Width (mm)"), ("height", "H", "Height (mm)"),
                    ("rotation", "°", "Rotation (degrees)"))
ROTATE_MODES = ("Transform", "Rotate")
SCALE_MODES = ("Transform", "Scale")
# Which tools show which selection handles. Select shows them all, as in
# Studio and Qt; the Rotate and Scale tools keep only their own.
HANDLE_ROTATE_MODES = ("Select", *ROTATE_MODES)
HANDLE_SCALE_MODES = ("Select", *SCALE_MODES)

# The first tool in each slot is its default. A slot remembers its last choice.
TOOL_GROUPS = (
    ("Select", (
        Tool("Select", "V", "Select or move objects. Shift-click adds to the selection.",
             **_icon("select")),
    )),
    ("Point Edit", (
        Tool("Point Edit", "A", "Drag a point or handle. Click the outline to insert a point. Use [ or ] to select a point.",
             **_icon("point_edit")),
    )),
    ("Transform tools", (
        Tool("Transform", "", "Drag inside to move, a corner to scale, or the round handle to rotate. "
             "It has no key of its own: Select (V) shows the same handles.",
             **_icon("transform")),
        Tool("Rotate", "R", "Drag an object or the round handle to rotate. Hold Shift for 15° steps.", **_icon("rotate")),
        Tool("Scale", "S", "Drag a corner to scale proportionally from the opposite corner.",
             **_icon("scale")),
    )),
    ("Shape tools", (
        Tool(RECTANGLE, "M", "Drag to draw a rectangle.",
             **_icon("rectangle")),
        Tool(ROUNDED_RECTANGLE, "U", "Drag to draw a rectangle with rounded corners.",
             **_icon("rounded_rectangle")),
        Tool(ELLIPSE, "L", "Drag to draw an ellipse.",
             **_icon("ellipse")),
        Tool(LINE, "\\", "Drag between the endpoints of a straight line.",
             **_icon("line")),
    )),
    ("Path tools", (
        Tool("Polygon", "P", "Click to place corners. Press Enter to close the shape.",
             **_icon("polygon")),
        Tool("Freehand", "N", "Drag to draw a freehand path.",
             **_icon("freehand")),
    )),
)
TOOLS = tuple(tool for _title, group in TOOL_GROUPS for tool in group)
TOOL_NAMES = tuple(tool.name for tool in TOOLS)

COMMAND_ICONS = {
    "layer": Tool("Layer", "", "A layer of objects, with what it cuts with.",
                  **_icon("layer")),
    "new_layer": Tool("New Layer", "", "Add a layer above the others; new objects go on it.",
                      **_icon("new_layer")),
    "new": Tool("New Design", "Ctrl+N", "Start a blank design.",
                **_icon("new")),
    "open": Tool("Open Design", "Ctrl+O", "Open a saved design or artwork.",
                 **_icon("open")),
    "lock_ratio": Tool("Lock aspect ratio", "", "Keep width and height proportional.",
                       **_icon("lock_ratio")),
    "visibility": Tool("Object visibility", "", "Show or hide this object.",
                        **_icon("visibility")),
    "visibility_off": Tool("Hidden object", "", "Show this hidden object.",
                           **_icon("visibility_off")),
    "plus": Tool("Add Shape", "", ADD_SHAPE_TIP,
                 **_icon("plus")),
    "rulers": Tool("Rulers", "", "Show or hide horizontal and vertical rulers.",
                   **_icon("rulers")),
    "guides": Tool("Guides", "", "Show or hide alignment guides.",
                   **_icon("guides")),
    "mat": Tool("Cutting Mat", "", "Show or hide the cutting mat.",
                **_icon("mat")),
    "grid": Tool("Paper Grid", "", "Show or hide the page grid.",
                 **_icon("grid")),
    "save": Tool("Save", "", "Save the design.",
                 **_icon("save")),
    "page_setup": Tool("Page Setup…", "Ctrl+F1", "Set the page size, the cutting mat and registration marks.",
                       **_icon("page_setup")),
    "undo": Tool("Undo", "", "Undo the last change.",
                 **_icon("undo")),
    "redo": Tool("Redo", "", "Redo the last change.",
                 **_icon("redo")),
    "shape": Tool("Add Shape", "", ADD_SHAPE_TIP,
                  **_icon("shape")),
    "text": Tool("Add Text…", "", "Add text to the design.",
                 **_icon("text")),
    "image": Tool("Place Image…", "", "Insert a photo or other image.",
                  **_icon("image")),
    "trace": Tool("Trace and Bleed…", "", "Trace the selected image and create bleed.",
                  **_icon("trace")),
    "fit": Tool("Fit to view", "", "Fit the page in the canvas.",
                **_icon("fit")),
    "color": Tool("Pick Color…", "", "Choose a color.",
                  **_icon("color")),
    "duplicate": Tool("Duplicate", "", "Duplicate the selected objects.",
                      **_icon("duplicate")),
    "delete": Tool("Delete", "", "Delete the selected objects.",
                   **_icon("delete")),
    "more": Tool("Object options", "", "Arrange or group selected objects.",
                 **_icon("more")),
    "snap": Tool("Snap to Grid", "", "Snap drawing and object moves to the grid.",
                 **_icon("snap")),
    "group": Tool("Group", "", "Group the selected objects.",
                  **_icon("group")),
    "ungroup": Tool("Ungroup", "", "Separate the grouped objects.",
                    **_icon("ungroup")),
    "import": Tool("Import…", "", "Add artwork or an image to the page.",
                   **_icon("import")),
    "align": Tool("Align", "", "Align or space the selected objects.",
                  **_icon("align")),
    "lock": Tool("Locked object", "", "Unlock this object.",
                 **_icon("lock")),
    "unlock": Tool("Unlocked object", "", "Lock this object.",
                   **_icon("unlock")),
    "path": Tool("Path", "", "", **_icon("path")),
    "expand": Tool("Expand", "", "Show what is inside.", **_icon("chevron_right")),
    "collapse": Tool("Collapse", "", "Hide what is inside.", **_icon("chevron_down")),
    "send": Tool("Send to Cutter", "", "Cut the job.", **_icon("send")),
    "status_ok": Tool("Checked", "", "The job checks out.", **_icon("check")),
    "status_problem": Tool("Needs attention", "", "Something needs fixing before cutting.", **_icon("warning")),
    "status_open": Tool("Open a file", "", "Open a design or a print file.", **_icon("open")),
    "info": Tool("Information", "", "", **_icon("info")),
}

# Right-edge inspector panel icons, shared by Qt and GTK.
PANEL_ICONS = {
    "properties": Tool("Properties", "", "Cut, line, fill, text, and image properties for the selection.",
                       (((4, 7), (20, 7)), ((8, 5), (8, 9)),
                        ((4, 12), (20, 12)), ((15, 10), (15, 14)),
                        ((4, 17), (20, 17)), ((10, 15), (10, 19)))),
    "page": Tool("Page Setup", "", "Page size, cutting mat, and registration marks.",
                 (((6, 3), (14, 3), (18, 7), (18, 21), (6, 21), (6, 3)),
                  ((14, 3), (14, 7), (18, 7)),
                  ((9, 11), (11, 11)), ((9, 11), (9, 13)),
                  ((15, 17), (13, 17)), ((15, 17), (15, 15)))),
    "transform": Tool("Transform", "", "Position, size, rotation, scale, and shear.",
                      (((6, 6), (18, 6), (18, 18), (6, 18), (6, 6)),
                       ((3, 3), (6, 3), (6, 6), (3, 6), (3, 3)),
                       ((18, 3), (21, 3), (21, 6), (18, 6), (18, 3)),
                       ((3, 18), (6, 18), (6, 21), (3, 21), (3, 18)),
                       ((18, 18), (21, 18), (21, 21), (18, 21), (18, 18)))),
    "offset": Tool("Offset", "", "Create an outer or inner offset around selected shapes.",
                   (((7, 7), (17, 7), (17, 17), (7, 17), (7, 7)),
                    ((3.5, 3.5), (20.5, 3.5), (20.5, 20.5), (3.5, 20.5), (3.5, 3.5)))),
    "warp": Tool("Warp", "", "Bend text and shapes into an arc, arch, bulge, or wave.",
                 (((3, 9), (7.5, 5.5), (12, 4.5), (16.5, 5.5), (21, 9), (21, 19), (16.5, 15.5), (12, 14.5),
                   (7.5, 15.5), (3, 19), (3, 9)),
                  ((12, 4.5), (12, 14.5)))),
    "rhinestone": Tool("Rhinestones", "", "Place rhinestone holes along an edge or as a fill.",
                       (((14.5, 5.0), (13.8, 6.8), (12.0, 7.5), (10.2, 6.8), (9.5, 5.0), (10.2, 3.2), (12.0, 2.5), (13.8, 3.2), (14.5, 5.0)),
                        ((8.0, 10.0), (7.3, 11.8), (5.5, 12.5), (3.7, 11.8), (3.0, 10.0), (3.7, 8.2), (5.5, 7.5), (7.3, 8.2), (8.0, 10.0)),
                        ((21.0, 10.0), (20.3, 11.8), (18.5, 12.5), (16.7, 11.8), (16.0, 10.0), (16.7, 8.2), (18.5, 7.5), (20.3, 8.2), (21.0, 10.0)),
                        ((10.5, 18.0), (9.8, 19.8), (8.0, 20.5), (6.2, 19.8), (5.5, 18.0), (6.2, 16.2), (8.0, 15.5), (9.8, 16.2), (10.5, 18.0)),
                        ((18.5, 18.0), (17.8, 19.8), (16.0, 20.5), (14.2, 19.8), (13.5, 18.0), (14.2, 16.2), (16.0, 15.5), (17.8, 16.2), (18.5, 18.0)))),
    "emboss": Tool("Emboss", "", "Press lines along or inside shapes with an embossing tool.",
                   (((12.0, 2.5), (14.2, 7.9), (20.1, 8.4), (15.6, 12.2), (17.0, 17.9), (12.0, 14.8), (7.0, 17.9), (8.4, 12.2), (3.9, 8.4), (9.8, 7.9), (12.0, 2.5)),
                    ((4, 21), (20, 21)))),
    "replicate": Tool("Replicate", "", "Duplicate in rows, columns, presets, or along a path.",
                      (((4, 4), (10, 4), (10, 10), (4, 10), (4, 4)),
                       ((14, 4), (20, 4), (20, 10), (14, 10), (14, 4)),
                       ((4, 14), (10, 14), (10, 20), (4, 20), (4, 14)),
                       ((14, 14), (20, 14), (20, 20), (14, 20), (14, 14)))),
    "modify": Tool("Path Operations", "", "Weld, subtract, intersect, divide, crop, compound, and detach lines.",
                   (((4, 4), (14, 4), (14, 14), (4, 14), (4, 4)),
                    ((10, 10), (20, 10), (20, 20), (10, 20), (10, 10)))),
    "trace": Tool("Trace", "", "Trace cut lines around a placed image.", COMMAND_ICONS["trace"].strokes),
    "nesting": Tool("Nest", "", "Pack selected shapes tightly to save material.",
                    (((3, 4), (21, 4), (21, 20), (3, 20), (3, 4)),
                     ((5, 6), (12, 6), (12, 13), (5, 13), (5, 6)),
                     ((14, 6), (19, 6), (19, 11), (14, 11), (14, 6)),
                     ((14, 13), (19, 13), (19, 18), (14, 18), (14, 13)),
                     ((5, 15), (12, 15), (12, 18), (5, 18), (5, 15)))),
    "grid": Tool("Grid and Guides", "", "Grid spacing, style, snapping, rulers, and borders.",
                 COMMAND_ICONS["grid"].strokes),
}
PANEL_ORDER = ("properties", "page", "transform", "offset", "warp", "rhinestone", "emboss", "replicate", "modify", "trace", "nesting", "grid")

def _tool(name):
    return TOOLS[TOOL_NAMES.index(name)]


# The Qt workspace's toolbox, laid out as Photoshop's: one Select tool whose
# selection always carries its transform box, so moving, scaling and rotating
# need no tools of their own, and a Type tool beside the drawing tools.
# GTK retains its separate Transform tools and shares the drawing tools it supports.
SELECT_TOOL = Tool("Select", "V", "Drag to move, corner to scale, top grip to rotate. Shift-click adds.",
                   **_icon("select"))
TYPE_TOOL = Tool("Type", "T", "Click to place text, or click existing text to edit.",
                 **_icon("type"))
POINT_EDIT_TOOL = Tool("Point Edit", "A", "Drag a point or handle. Click the outline to add a point. Use [ or ] to choose a point.",
                       **_icon("point_edit"))
LINE_TOOL = Tool(LINE, "\\", "Drag to draw a line. Hold Shift for 45° steps.", **_icon("line"))
RECT_TOOL = Tool(RECTANGLE, "M", "Drag to draw a rectangle. Shift draws a square; Alt centers.",
                 **_icon("rectangle"))
ROUNDED_TOOL = Tool(ROUNDED_RECTANGLE, "U", "Drag to draw a rounded rectangle. Shift draws a square; Alt centers.",
                    **_icon("rounded_rectangle"))
ELLIPSE_TOOL = Tool(ELLIPSE, "L", "Drag to draw an ellipse. Shift draws a circle; Alt centers.",
                    **_icon("ellipse"))
REGULAR_POLYGON_TOOL = Tool("Regular Polygon", "G", "Drag to draw a polygon. Shift keeps it regular; Alt centers.",
                            **_icon("regular_polygon"))
POLYGON_TOOL = Tool("Polygon", "P", "Click points; double-click to finish open or click start to close.",
                    **_icon("polygon"))
CURVE_TOOL = Tool("Curve", "C", "Click points for a smooth curve; double-click or click start to close.",
                  **_icon("curve"))
ARC_TOOL = Tool("Arc", "", "Drag from one end of the arc to the other.",
                **_icon("arc"))
FREEHAND_TOOL = Tool("Freehand", "N", "Drag to draw. End at the start point to close.",
                     **_icon("freehand"))
SMOOTH_FREEHAND_TOOL = Tool("Smooth Freehand", "", "Drag to draw a smooth line. End at the start point to close.",
                            **_icon("smooth_freehand"))
KNIFE_TOOL = Tool("Knife", "K", "Drag across shapes to split them into separate pieces.",
                  **_icon("knife"))
ERASER_TOOL = Tool("Eraser", "E", "Drag over shapes to erase.",
                   **_icon("eraser"))
EYEDROPPER_TOOL = Tool("Eyedropper", "I", "Click a shape to copy its action, line, and fill to the selection.",
                       **_icon("eyedropper"))
MEASURE_TOOL = Tool("Measure", "", "Drag across a known distance, then scale the selection to match.",
                    **_icon("measure"))
HAND_TOOL = Tool("Hand", "H", "Drag to pan the page. Hold Space with any tool to pan.",
                 **_icon("hand"))
ZOOM_TOOL = Tool("Zoom", "Z", "Click to zoom in; Alt-click to zoom out.",
                 **_icon("zoom"))
WORKSPACE_TOOL_GROUPS = (
    ("Select", (SELECT_TOOL,)),
    ("Point Edit", (POINT_EDIT_TOOL,)),
    ("Shape tools", (RECT_TOOL, ROUNDED_TOOL, ELLIPSE_TOOL, REGULAR_POLYGON_TOOL, LINE_TOOL)),
    ("Path tools", (POLYGON_TOOL, CURVE_TOOL, ARC_TOOL, FREEHAND_TOOL, SMOOTH_FREEHAND_TOOL)),
    ("Type", (TYPE_TOOL,)),
    ("Cut tools", (KNIFE_TOOL, ERASER_TOOL)),
    ("Sample tools", (EYEDROPPER_TOOL, MEASURE_TOOL)),
    ("View tools", (HAND_TOOL, ZOOM_TOOL)),
)
GTK_TOOL_GROUPS = (
    *TOOL_GROUPS[:3],
    ("Shape tools", (RECT_TOOL, ROUNDED_TOOL, ELLIPSE_TOOL, REGULAR_POLYGON_TOOL, LINE_TOOL)),
    ("Path tools", (POLYGON_TOOL, CURVE_TOOL, ARC_TOOL, FREEHAND_TOOL, SMOOTH_FREEHAND_TOOL)),
    ("Type", (TYPE_TOOL,)),
    ("Cut tools", (KNIFE_TOOL, ERASER_TOOL)),
    ("Sample tools", (EYEDROPPER_TOOL, MEASURE_TOOL)),
    ("View tools", (HAND_TOOL, ZOOM_TOOL)),
)
GTK_TOOLS = tuple(tool for _, group in GTK_TOOL_GROUPS for tool in group)
GTK_TOOL_NAMES = tuple(tool.name for tool in GTK_TOOLS)
GTK_TOOL_KEYS = {ord(tool.shortcut): index for index, tool in enumerate(GTK_TOOLS) if tool.shortcut}

CLICK_PATH_TOOLS = ("Polygon", "Curve")
WORKSPACE_TOOLS = tuple(tool for _title, group in WORKSPACE_TOOL_GROUPS for tool in group)
WORKSPACE_TOOL_NAMES = tuple(tool.name for tool in WORKSPACE_TOOLS)
WORKSPACE_KEYS = {ord(tool.shortcut): index for index, tool in enumerate(WORKSPACE_TOOLS) if tool.shortcut}
DRAWING_TOOLS = (*KINDS, "Regular Polygon", "Polygon", "Curve", "Arc", "Freehand", "Smooth Freehand", "Type")

OBJECT_ICONS = {tool.name: tool for tool in TOOLS if tool.name in (*KINDS, "Polygon")}
OBJECT_ICONS.update(Path=COMMAND_ICONS["path"], Compound=COMMAND_ICONS["group"],
                    Text=COMMAND_ICONS["text"], Sticker=COMMAND_ICONS["image"])
TRANSFORM_ICONS = {
    "left": Tool("Rotate 90° counterclockwise", "", "Rotate the selected objects around their shared center.", **_icon("turn_left")),
    "right": Tool("Rotate 90° clockwise", "", "Rotate the selected objects around their shared center.", **_icon("turn_right")),
    "horizontal": Tool("Flip horizontally", "", "Mirror the selection left to right.", **_icon("flip_horizontal")),
    "vertical": Tool("Flip vertically", "", "Mirror the selection top to bottom.",
                     **_icon("flip_vertical")),
}

ALIGNMENT_ROWS = tuple(
    tuple(Tool(ALIGNMENTS[i], "", "Align or space the selected objects.", **_icon(key)) for i, key in row)
    for row in (((0, "align_left"), (1, "align_hcenter"), (2, "align_right"), (6, "space_horizontal")),
                ((3, "align_top"), (4, "align_vcenter"), (5, "align_bottom"), (7, "space_vertical"))))


@dataclass(frozen=True)
class RotationHandle:
    box: Rect
    scale: float

    @property
    def center(self):
        return self.box.x + self.box.w / 2, self.box.y + self.box.h / 2

    def positions(self, angle=0):
        x, _ = self.center
        top = self.box.y
        return (rotate_point((x, top), self.center, angle),
                rotate_point((x, top - 23 / self.scale), self.center, angle))

    def hit(self, point):
        return math.dist(point, self.positions()[1]) <= 11 / self.scale

    def corners(self):
        box = self.box
        return ((box.x, box.y), (box.x2, box.y), (box.x2, box.y2), (box.x, box.y2))

    def sides(self):
        box = self.box
        return ((box.x + box.w / 2, box.y), (box.x2, box.y + box.h / 2),
                (box.x + box.w / 2, box.y2), (box.x, box.y + box.h / 2))

    def side_at(self, point):
        """(anchor, axis) for dragging a side handle: the opposite side stays
        put and the box stretches along one axis only."""
        box = self.box
        opposite = ((box.x, box.y2), (box.x, box.y), (box.x, box.y), (box.x2, box.y))
        axes = (1, 0, 1, 0)
        for (x, y), anchor, axis in zip(self.sides(), opposite, axes):
            if math.dist(point, (x, y)) <= 8 / self.scale and (box.h if axis else box.w) >= 4 / self.scale:
                return anchor, axis
        return None

    def opposite_corner(self, point):
        corners = self.corners()
        index = min(range(4), key=lambda i: math.dist(point, corners[i]))
        corner, opposite = corners[index], corners[(index + 2) % 4]
        if math.dist(point, corner) <= 8 / self.scale and math.dist(corner, opposite) >= 4 / self.scale:
            return opposite
        return None

    def angle(self, start, end, *, snap=False):
        cx, cy = self.center
        if min(math.dist(start, self.center), math.dist(end, self.center)) <= 3 / self.scale:
            return None
        first = math.atan2(start[1] - cy, start[0] - cx)
        last = math.atan2(end[1] - cy, end[0] - cx)
        angle = (math.degrees(last - first) + 180) % 360 - 180
        return 15 * round(angle / 15) if snap else round(angle, 3)


def turn_angle(center, start, end, *, snap=False):
    """Degrees turned about *center* from *start* to *end*, rounded to
    0.001 or snapped to 15."""
    turn = math.degrees(math.atan2(end[1] - center[1], end[0] - center[0])
                        - math.atan2(start[1] - center[1], start[0] - center[0]))
    return 15 * round(turn / 15) if snap else round(turn, 3)


def constrain_angle(start, end):
    """Snap a segment direction to the nearest 45° increment from `start`."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
    return round(start[0] + length * math.cos(angle), 4), round(start[1] + length * math.sin(angle), 4)


def scale_from_corner(start, end, anchor):
    """Project the pointer onto the corner diagonal to keep proportions."""
    x, y = start[0] - anchor[0], start[1] - anchor[1]
    dx, dy = end[0] - anchor[0], end[1] - anchor[1]
    return round((x * dx + y * dy) / (x * x + y * y), 5)


def rotation_handle(shapes, indices, scale):
    if any(shapes[i].visible for i in indices):
        return RotationHandle(bounds(shapes[i] for i in indices), scale)
    return None


def segment_measurement(start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    return math.hypot(dx, dy), math.degrees(math.atan2(-dy, dx))


def contextual_hint(tool, *, shape_count, selected_count, is_sticker=False, is_text=False,
                    needs_trace=False, node_selected=False):
    """Short next-step cue for the options bar based on document and tool state."""
    if tool.name == "Select":
        if shape_count == 0:
            return "Draw a shape, click Add Shape, or import artwork."
        if selected_count == 0:
            return "Click an object to select, or drag to select multiple."
        if selected_count == 1 and is_sticker:
            return ("Image selected. Click Trace and Bleed… to create a cut outline."
                    if needs_trace else "Image selected. Drag to place, or Trace and Bleed… to adjust.")
        if selected_count == 1 and is_text:
            return "Text selected. Click Edit Text or double-click to edit."
        if selected_count >= 2:
            return f"{selected_count} selected. Group, align, or drag to move."
    elif tool.name == "Point Edit":
        if selected_count != 1:
            return "Click an outline to edit its points."
        if not node_selected:
            return "Use [ or ] to select a point."
        return "Press [ or ] to select a point, and arrow keys to move it."
    return tool.hint


# The notice over the canvas shows this many lines of a message; the rest scrolls inside it.
NOTICE_LINES = 3


def status_line(text, *, kind=""):
    """What Design's one-line status bar says while the notice over the canvas shows `text`
    in full. Notes (a message of several lines, or any message of a `kind` such as
    "import") are only counted there, as "4 import notes"; a one-line message is itself."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    if not lines:
        return ""
    if kind or len(lines) > 1:
        noun = f"{kind} note" if kind else "note"
        return f"{len(lines)} {noun}{'' if len(lines) == 1 else 's'}"
    return lines[0]


PROJECT_SUFFIX = ".scc-template"
PROJECT_SUFFIXES = (PROJECT_SUFFIX, ".2mf")   # opened (replacing the design), never imported
ARTWORK_SUFFIXES = (".svg", ".dxf", ".gsd", ".studio3", ".pdf", ".ai", ".eps", ".stencilcraft", *EMBROIDERY_SUFFIXES)
from .sticker_assets import SUFFIXES as IMAGE_SUFFIXES  # noqa: E402


@dataclass(frozen=True)
class Drop:
    """Files dropped on the canvas, sorted by the command that opens them.

    Artwork is imported, images placed, and a
    project through Open, as in Studio's File menu."""

    project: Path | None = None
    artwork: tuple[Path, ...] = ()
    images: tuple[Path, ...] = ()
    skipped: tuple[Path, ...] = ()
    refusal: str = ""

    @property
    def notice(self):
        if not self.skipped:
            return ""
        names = ", ".join(path.name for path in self.skipped)
        return f"Skipped {names}. Unsupported file type. Drop vector artwork, an image, or a design file."


def drop_refusal(projects, others):
    """Opening a project replaces the design, so it must arrive on its own."""
    if projects > 1 or (projects and others):
        return "Drop a design project or .2mf on its own to open it."
    return ""


def sort_drop(paths):
    projects, artwork, images, skipped = [], [], [], []
    for path in map(Path, paths):
        suffix = path.suffix.casefold()
        if suffix in PROJECT_SUFFIXES:
            projects.append(path)
        elif suffix in ARTWORK_SUFFIXES:
            artwork.append(path)
        elif suffix in IMAGE_SUFFIXES:
            images.append(path)
        else:
            skipped.append(path)
    refusal = drop_refusal(len(projects), len(artwork) + len(images))
    if refusal:
        return Drop(skipped=tuple(skipped), refusal=refusal)
    return Drop(projects[0] if projects else None, tuple(artwork), tuple(images), tuple(skipped))


def zoom_percent(pixels_per_mm, dpi=96):
    """Zoom as print tools show it: 100% is actual size on a screen of this dpi."""
    return max(1, round(pixels_per_mm * MM_PER_INCH / max(1, dpi) * 100))


GRID_STYLES = {"square": "Square", "isometric": "Isometric"}


def _clip(a, b, width, height):
    """A segment clipped to the page rectangle (Liang-Barsky), or None."""
    (x1, y1), (x2, y2) = a, b
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1), (dx, width - x1), (-dy, y1), (dy, height - y1)):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
    if t0 > t1:
        return None
    return (x1 + dx * t0, y1 + dy * t0), (x1 + dx * t1, y1 + dy * t1)


def grid_lines(width, height, spacing, divisions=1, style="square"):
    """Studio's page grid as segments in page millimeters: (start, end, major).

    Square grids draw a major line every `spacing` and `divisions - 1` minor
    lines between. Isometric grids draw horizontals `spacing` × √3/2 apart
    and two families of 60° lines `spacing` apart, all major."""
    if spacing <= 0 or width <= 0 or height <= 0:
        return []
    lines = []
    if style == "isometric":
        rise = spacing * math.sqrt(3) / 2
        row = 1
        while row * rise < height:
            lines.append(((0.0, row * rise), (width, row * rise), True))
            row += 1
        span = height / math.tan(math.radians(60))
        k = -span
        while k <= width + span:
            for direction in (1, -1):
                clipped = _clip((k, 0.0), (k + direction * span, height), width, height)
                if clipped and clipped[0] != clipped[1]:
                    lines.append((*clipped, True))
            k += spacing
        return lines
    divisions = max(1, int(divisions))
    step = spacing / divisions
    for tick in range(1, int(width / step) + 1):
        x = tick * step
        if x < width:
            lines.append(((x, 0.0), (x, height), tick % divisions == 0))
    for tick in range(1, int(height / step) + 1):
        y = tick * step
        if y < height:
            lines.append(((0.0, y), (width, y), tick % divisions == 0))
    return lines


def mm_per_unit(unit: str) -> float:
    """Millimeters in one display unit: 25.4 for inches, otherwise 1."""
    return MM_PER_INCH if unit == "in" else 1.0


def ruler_scale(unit, pixels_per_mm):
    """Ruler ticks for a zoom: (mm per unit, tick step, label step), in units.
    Ticks sit at least 7 px apart and labels at least 48 px, on a multiple of
    the tick step."""
    unit_mm = mm_per_unit(unit)
    px_per_unit = pixels_per_mm * unit_mm
    if unit == "in":
        steps = (0.125, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0)
        labels = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0)
    else:
        steps = (1, 2, 5, 10, 20, 50, 100, 200)
        labels = (5, 10, 20, 50, 100, 200, 500)
    step = next((s for s in steps if s * px_per_unit >= 7), steps[-1])
    label_every = next((s for s in labels if s * px_per_unit >= 48 and abs((s / step) - round(s / step)) < 1e-6),
                       labels[-1])
    return unit_mm, step, label_every


def guide_at(guides, point, tolerance):
    """The guide within `tolerance` of a page point, front-most first, or None."""
    x, y = point
    for index in reversed(range(len(guides))):
        orient, position = guides[index]
        if abs((y if orient == "h" else x) - position) <= tolerance:
            return index
    return None


def place_guide(guides, index, orient, position, width, height):
    """Studio's ruler guides: drop a new guide (index None) or move one.
    A guide dropped off the page, back on its ruler, is removed."""
    guides = list(guides)
    limit = height if orient == "h" else width
    if not 0 <= position <= limit:
        if index is not None:
            del guides[index]
        return tuple(guides)
    guide = (orient, round(position, 4))
    if index is None:
        guides.append(guide)
    else:
        guides[index] = guide
    return tuple(guides)


def radius_handle(shapes, selection):
    """Studio's red control point on one selected rounded rectangle, or None."""
    if len(selection) != 1:
        return None
    shape = shapes[selection[0]]
    if shape.kind != "Rounded rectangle" or not shape.visible:
        return None
    r = max(0.0, min(shape.radius, shape.width / 2, shape.height / 2))
    return shape._cut_path(((shape.x + r, shape.y),), False).points[0]


def radius_at(shape, point):
    """The corner radius the red control point sets when dragged to `point`."""
    local = shape.local_point(point)
    return round(max(0.0, min(local[0] - shape.x, shape.width / 2, shape.height / 2)), 3)


def stretch_factor(start, point, anchor, axis):
    """How far a side handle has stretched the box along one axis."""
    reach = start[axis] - anchor[axis]
    return (point[axis] - anchor[axis]) / reach if reach else 1


def _polygon(sides, rotation=-90.0, inner=None):
    """Points of a regular polygon, or a star when `inner` sets the inner radius."""
    points = []
    count = sides * (2 if inner else 1)
    for k in range(count):
        radius = inner if inner and k % 2 else 1.0
        angle = math.radians(rotation + 360 * k / count)
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    return points


def _heart():
    points = []
    for k in range(96):
        t = 2 * math.pi * k / 96
        points.append((16 * math.sin(t) ** 3,
                       -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))))
    return points


# Studio's Basic Shapes library: closed outlines placed as editable paths.
# Each is (outline, width:height of its box).
BASIC_SHAPES = {
    "Triangle": ([(0.5, 0), (1, 1), (0, 1)], 1.15),
    "Right Triangle": ([(0, 0), (1, 1), (0, 1)], 1.0),
    "Diamond": ([(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5)], 0.75),
    "Pentagon": (_polygon(5), 1.05),
    "Hexagon": (_polygon(6, rotation=0), 1.15),
    "Octagon": (_polygon(8, rotation=22.5), 1.0),
    "Star": (_polygon(5, inner=0.4), 1.05),
    "Heart": (_heart(), 1.1),
    "Arrow": ([(0, 0.3), (0.6, 0.3), (0.6, 0), (1, 0.5), (0.6, 1), (0.6, 0.7), (0, 0.7)], 1.6),
    "Double Arrow": ([(0, 0.5), (0.3, 0), (0.3, 0.3), (0.7, 0.3), (0.7, 0), (1, 0.5), (0.7, 1), (0.7, 0.7),
                      (0.3, 0.7), (0.3, 1)], 2.0),
    "Cross": ([(0.35, 0), (0.65, 0), (0.65, 0.35), (1, 0.35), (1, 0.65), (0.65, 0.65), (0.65, 1),
               (0.35, 1), (0.35, 0.65), (0, 0.65), (0, 0.35), (0.35, 0.35)], 1.0),
}


def basic_shape(name, page_width, page_height, size=40.0):
    """One of BASIC_SHAPES as an editable closed path at the center of the page."""
    from .editor_model import Shape

    outline, aspect = BASIC_SHAPES[name]
    xs, ys = zip(*outline)
    left, top = min(xs), min(ys)
    span_x, span_y = max(xs) - left, max(ys) - top
    points = tuple((round((x - left) / span_x, 6), round((y - top) / span_y, 6)) for x, y in outline)
    width = min(size, page_width * 0.8)
    height = min(width / aspect, page_height * 0.8)
    return Shape("Path", (page_width - width) / 2, (page_height - height) / 2, width, height,
                 points=points, closed=True, name=name)


# Every Design command both frontends must offer in their menus, by label
# (a trailing "…" aside). Tests in both frontends check their menus against
# it, so a command added to one window and not the other fails a test.
SHARED_DESIGN_COMMANDS = frozenset((
    'Import PixScan Photo',
    'Add Shape', 'Add or Edit Text', 'Align Bottom', 'Align Left', 'Align Right', 'Align Top',
    'Align to Page', 'Align to Selection', 'Arrow',
    'Bring Forward', 'Bring to Front', 'Center Horizontally', 'Center Vertically', 'Center on Page',
    'Clear Recent',
    'Convert to Path', 'Copy', 'Crop', 'Cross', 'Crosshairs', 'Cut', 'Cut Border', 'Cutting Mat', 'Delete',
    'Deselect', 'Diamond', 'Divide', 'Double Arrow', 'Duplicate', 'Emboss', 'Export Print & Cut',
    'Fill Color', 'Fit All', 'Fit to Mat', 'Fit to Page', 'Fit to Selection', 'Flip Horizontally',
    'Flip Vertically', 'Grid Settings', 'Group', 'Guides', 'Heart', 'Hexagon', 'Image Effects', 'Import', 'Inches (in)',
    'Intersect', 'Left', 'Library', 'Line Color', 'Lock / Unlock', 'Make Compound Path', 'Mat Grid',
    'Millimeters (mm)', 'Nest', 'New', 'Octagon', 'Offset', 'Open', 'Page Focus', 'Page Setup', 'Paper Grid', 'Paste',
    'Paste in Front', 'Pentagon', 'Place Image', 'Print Border', 'Redo',
    'Release Compound Path', 'Release Path', 'Rename', 'Replicate', 'Rhinestones', 'Right', 'Right Triangle',
    'Rotate 90° Clockwise', 'Rotate 90° Counterclockwise', 'Rulers', 'Save', 'Save As', 'Save Selection',
    'Select All', 'Send', 'Send Backward', 'Send to Back', 'Show or Hide Panels', 'Simplify', 'Smart Snapping',
    'Snap to Grid', 'Space Horizontally', 'Space Vertically', 'Star', 'Subtract', 'Subtract All',
    'Text to Path', 'Tool Holder 1', 'Tool Holder 2', 'Trace', 'Trace and Bleed', 'Transform', 'Triangle', 'Undo',
    'Ungroup', 'Use Current Settings', 'Warp', 'Weld', 'Zoom In', 'Zoom Out',
))


def menu_label(label):
    """A menu label as SHARED_DESIGN_COMMANDS spells it."""
    return label.replace("&&", "&").replace("_", "").rstrip("…")


# Studio's Image Effects panel: (field on the sticker, label, lowest, highest).
IMAGE_EFFECTS = (("brightness", "Brightness (%)", -100, 100), ("contrast", "Contrast (%)", -100, 100),
                 ("saturation", "Saturation (%)", -100, 100), ("hue", "Hue (°)", -180, 180))


PREVIEW_LABEL = "Show preview"
WARP_HINT = "Warped text becomes a path and can no longer be retyped."
# The dashed outline of an operation's result before it is applied: the accent.
PREVIEW_COLOR = "#4c64ad"
UNSENT_OUTLINE_COLOR = "#9aa3ab"     # an outline left out of the job: a sketch fill without one
PATH_OPERATION_HINT = "Select two or more shapes to combine them."
# The path operations that work on one selected shape; the rest need two.
SINGLE_SHAPE_OPERATIONS = ("Release Compound Path", "Detach Lines")
# Shown on the tool options bar while two or more shapes are selected; the
# rest of the path operations are in its More menu.
TOOLBAR_PATH_OPERATIONS = ("Weld", "Subtract", "Intersect")


def path_operation_need(operation):
    """What a path operation needs selected, for its disabled tooltip."""
    if operation == "Release Compound Path":
        return "Select one compound path."
    if operation == "Detach Lines":
        return "Select one or more shapes."
    return "Select two or more shapes."


# Trace and Image Effects show one line until an image is selected.
TRACE_HINT = "Select a placed image to trace it."
EFFECTS_HINT = "Select a placed image to adjust it."
EFFECTS_NOTE = "Changes show and print. Tracing reads the original."
