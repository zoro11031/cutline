"""Help shared by the native desktop frontends."""

BLADE_VALUE_TEXT = {"depth": "Manual", "acceleration": "Auto"}

# One line under each group of More Cut Options, saying what the group is for.
GROUP_HELP = {
    "Blade": "Blade steering and movement.",
    "Overcut": "Extra travel past corners and start points.",
    "Cut Order": "Path order and pass direction.",
    "Feed and Mat": "Cutting mat and post-cut sheet position.",
    "Weed Settings": "Waste-removal cuts around vinyl and stickers.",
    "Connection": "USB and Bluetooth connection.",
}

# Design's Page tab: the mark shape (with the registration marks), each control's help,
# by the same keys as PAGE_CONTROL_NAMES.
PAGE_HELP = {
    "mark_square_mm": "The size of the square mark at the top left.",
    "mark_anchor": "Which part of each L mark sits at the inset: its center lines or its outer edge.",
}

# Send's kerf controls: Kerf (mm) under Blade in Cut Settings, and the Blade kerf group in
# More Cut Options. Names and help for both frontends.
KERF_NAMES = {
    "kerf": "Kerf (mm)",
    "blade_kerf": "Blade kerf",
    "kerf_join": "Kerf corner join",
    "kerf_limit": "Kerf corner limit",
}
KERF_FROM_BLADE_TEXT = "Blade's kerf"
KERF_HELP = {
    "kerf": "Width of material the blade removes. Outlines expand and holes shrink by half the kerf. "
            "Blade's kerf uses the saved value for this holder's blade; 0 cuts on the drawn lines.",
    "blade_kerf": "Saved kerf per blade type. Used when Kerf is set to Blade's kerf.",
    "kerf_join": "Corner style for offset outlines: Miter (sharp), Round, or Bevel (flat).",
    "kerf_limit": "Maximum miter extension as a multiple of the offset; sharper corners bevel.",
}

# Saved mark scan start offset, shown under Registration in Send in both frontends.
SCAN_OFFSET_NAMES = {"right": "Scan start offset right (mm)", "down": "Scan start offset down (mm)"}
SCAN_OFFSET_HELP = {
    "right": "Moves the mark scan start right in mm. Negative values move it left.",
    "down": "Moves the mark scan start down in mm. Negative values move it up.",
}
SCAN_OFFSET_NOT_SAVED = "Scan start offset was not saved"

# Saved cut placement for jobs without a mark scan, shown under Registration in Send in both frontends.
START_SHIFT_NAMES = {
    "right": "Cut start offset right (mm)",
    "down": "Cut start offset down (mm)",
    "min_y": "Minimum start height (mm)",
}
START_SHIFT_HELP = {
    "right": "Moves cuts right in mm when no marks are scanned. Negative values move them left.",
    "down": "Moves cuts down in mm when no marks are scanned. Negative values move them up.",
    "min_y": "Minimum distance from the top edge for cuts without a mark scan. 0 turns this off.",
}
START_SHIFT_NOT_SAVED = "Cut start offset was not saved"

# The names those controls have in both frontends, which the glossary uses too.
PAGE_CONTROL_NAMES = {
    "mark_square_mm": "Square (mm)",
    "mark_anchor": "L marks at the inset",
}
# L mark placement, by regmarks.ANCHORS: center lines (regmarks.CENTER) or outer edge (regmarks.OUTER).
ANCHOR_LABELS = {"center": "Center lines", "outer": "Outer edge"}
KERF_JOIN_LABELS = {"miter": "Miter", "round": "Round", "bevel": "Bevel"}



def glossary_is_group(node):
    """True for a group of settings, whose children are (term, text) pairs; False for a chapter."""
    return isinstance(node[1][0][1], str)


def glossary_tree(query=""):
    """The glossary with only the terms whose name or text contains every word of `query`
    (any case). Chapters and groups left with no term are dropped. An empty query keeps all."""
    words = query.casefold().split()
    if not words:
        return GLOSSARY

    def keep(node):
        title, children = node
        if glossary_is_group(node):
            kept = tuple((term, text) for term, text in children
                         if all(word in f"{term} {text}".casefold() for word in words))
        else:
            kept = tuple(child for child in map(keep, children) if child)
        return (title, kept) if kept else None

    return tuple(node for node in map(keep, GLOSSARY) if node)


def glossary_groups(node, path=()):
    """Every group of settings at or under `node`, as (path of titles, terms), in order."""
    path = (*path, node[0])
    if glossary_is_group(node):
        return ((path, node[1]),)
    return tuple(group for child in node[1] for group in glossary_groups(child, path))


WEED_VISIBILITY_HELP = "Auto shows them only for artwork and designs."
CONNECTION_HELP = "Automatic finds USB and Bluetooth cutters."

AFTER_CUTTING = {"below": "Feed the sheet out", "start": "Return to start"}

# Layer Options in both Designs.
LAYER_HELP = {
    "cut_edge": "Cut only the outline of this layer's overlapping objects. Holes are still cut.",
    "pause_after": "Stop after this layer until Resume is pressed.",
}

CONTROL_HELP = {
    "force": "How hard the tool presses.",
    "speed": "How fast the tool moves.",
    "passes": "Number of passes over each cut; updates the final stage when staged passes are enabled.",
    "depth": "AutoBlade tip extension. Manual keeps the hand-set depth.",
    "holder": "Tool holder slot.",
    "acceleration": "How quickly the cutter speeds up and slows down.",
    "blade_diameter_mm": "How far the blade tip sits off center, for steering around corners.",
    "lift_head": "Lifts the blade at sharp corners to turn above the material.",
    "sharpen_corners": "Runs straight cuts slightly past their corners.",
    "corner_start_mm": "How far each straight cut starts before its corner.",
    "corner_end_mm": "How far each straight cut runs past its corner.",
    "track_enhancing": "Rolls the sheet back and forth first to prevent slipping between passes.",
    "path_order": "Drawing order, shortest travel, or top to bottom.",
    "pass_order": "Repeat the whole sheet, or finish each shape.",
    "interior_first": "Cuts holes before outer edges.",
    "delicate_media": "Alternates cut direction to hold thin material.",
    "overcut_mm": "How far to cut again along each closed shape.",
    "software_overcut": "Cuts 0.1 mm past the start of each closed shape.",
    "alternate_direction": "Cuts every second pass in reverse.",
    "weed_border_mm": "How far out to cut a frame around the design. 0 for none.",
    "weed_lines": "Cuts lines through the waste between shapes.",
    "staged_passes": "Cut the same paths in order across stages with independent force, speed, and pass counts.",
    "registration": "Use printed marks to line up the cut.",
    "auto_search": "Detect the first mark automatically.",
    "mark_inset_mm": "Distance from the paper edge to the marks.",
    "separate_insets": "Set left, top, right, and bottom insets separately.",
    "mark_length_mm": "Length of the marks. Auto fits them around the cards.",
    "mark_thickness_mm": "Width of the printed mark lines.",
    "bleed_mm": "How far the artwork extends past each card edge.",
    "mat": "Automatic picks the mat from the page size.",
    "end_position": "Feed the sheet out, or move it back to the start.",
    "end_feed_mm": "How far past the last cut to feed.",
}

# Design controls, shared by both Designs (CONTROL_HELP is Send's).
DESIGN_HELP = {
    "object_layer": "The layer the selected objects are on. Its material and settings decide how they cut.",
    "rotate_objects": "Rotate objects with the page when orientation changes: "
                      "clockwise into landscape, counterclockwise into portrait.",
    "sketch_fill": "Fill closed shapes with lines or dots, cut or drawn with the object's action, layer and tool.",
    "sketch_edge": "Replace the outline with hand-drawn strokes or dots, cut or drawn with the object's action, layer "
                   "and tool.",
    "line_corner": "Sets how corners of the line look and print. The cut does not change.",
    "line_cap": "Sets how open ends of the line look and print. The cut does not change.",
    "print_line": "Prints the line at its width on the Print & Cut sheet. A hairline becomes 0.35 mm wide.",
    "sketch_outline": "Cut or draw the outline as well as the fill inside it.",
    "stone_hole": "The diameter cut for each stone. Follows the stone size until changed. "
                  "Make it larger if stones do not drop in.",
    "stone_spacing": "The least material left between two holes.",
    "stone_new": "Saves a stone of your own, with its hole, to choose in any design.",
    "stone_delete": "Deletes a stone you saved. Standard sizes cannot be deleted.",
    "stone_pattern": "Adds the stone and hole above to a pattern that repeats along each row.",
    "stone_single": "Click the page to add one stone, or a stone to remove it. Escape stops.",
    "stone_add": "Adds the holes and sets the selected shapes to None, so only the holes cut.",
    "emboss_score": "Score the outline with the blade in Tool Holder 1, then press just inside it with the "
                    "embossing tool in Tool Holder 2.",
    "emboss_tip": "Match the tool in the holder. The wide tip presses farther from the scored edge.",
    "emboss_passes": "How many lines to press inside the scored edge, each farther in than the last.",
    "emboss_add": "Adds the lines. Unless the edge is scored, the selected shapes are set to None, so only the "
                  "lines are pressed.",
    "emboss_mirror": "Flip the whole design left to right in Send, to press the back of a sheet loaded face "
                     "down. The design is then raised on the front. Off presses it into the front.",
}

# The Tool Path view of the sheet preview: the same words in both frontends.
TOOL_PATH_HELP = {
    "view": "Preview the cut order, travel moves, and overcut extensions.",
    "play": "Play or restart from the current position. Crosshair = cutting, triangle = lifted.",
    "position": "Drag to any point in the cut.",
    "speed": "Playback speed for the preview only.",
    "color": "Color cuts by order, pass, or tool settings. Click a legend box to toggle visibility.",
    "travel": "Show the moves the tool makes lifted, between cuts.",
}

# Colorblind mode, in Preferences and the Send preview's options: the same words in both frontends.
COLORBLIND_HELP = "Use blue and orange. Failed checks also get a label or dashed outline."

# Text size, in Preferences beside Theme: the same name and help in both frontends.
# Its choices are config.TEXT_SIZES, by name.
TEXT_SIZE_NAME = "Text size"
TEXT_SIZE_HELP = "Make the interface text smaller or larger. Controls, icons and the design keep their size."

# Adapted from the Silhouette Card Maker cutting guide and troubleshooting pages:
# https://alan-cha.github.io/silhouette-card-maker/tutorial/guide/
# https://alan-cha.github.io/silhouette-card-maker/tutorial/troubleshooting/
# The coated, core and foil stock advice is reported by other users, not measured
# here: see docs/how-it-works.md, "Materials and presets".
# Each entry is (advice, action); the action opens the controls the advice refers to.
OPEN_SHEET = "Open Printed Sheet"
DIAL_IN = "Dial In a Material"
CUT_SETTINGS = "Cut Settings"
CALIBRATE = "Calibrate Cutter…"
TRACK_OFF = "If Track Enhancing is on in Cut Settings, try once with it off."
CUT_PROBLEMS = {
    "Registration marks won't scan": (
        "1. Print at Actual size (100%) and align paper edges to the preview.\n"
        "2. If nearby dark artwork confuses the sensor, mask it with a light sticky note.\n"
        "3. Reduce glare with diffuse light, or close the cutter lid.\n"
        "4. In Printed Sheet, choose Check PDF Marks. Then choose Test Registration in Cut Job.\n"
        + TRACK_OFF, OPEN_SHEET),
    "Registration fails on foil or glossy stock": (
        "1. Reduce glare: close the lid or use indirect light.\n"
        "2. Place clear matte tape flat over the marks to stop reflections.\n"
        "3. Or print marks on opaque matte tape placed over the stock.\n"
        "4. Run Test Registration with the sheet loaded.", OPEN_SHEET),
    "Cut is too shallow or still attached": (
        "1. Verify the blade is fully seated and a material preset is selected.\n"
        "2. In Dial In a Material, cut one pass and lift a corner while loaded.\n"
        "3. If close, repeat on the same spot; if barely scored, add force or depth.\n"
        "4. If still inconsistent, replace the blade or cutting mat.", DIAL_IN),
    "Cut edges are rough or laminate ripples": (
        "1. Reduce force first on a fresh spot (excess force tears laminate).\n"
        "2. Keep speed moderate; speed matters much less than force.\n"
        "3. If the cleaner cut holds, repeat a pass at that spot.\n"
        "4. Check the blade tip for wear or adhesive buildup.", DIAL_IN),
    "Printed coating chips or tears at the edge": (
        "1. Cut light first: the printed coating is weaker than the core.\n"
        "2. Run gentle first passes to cut the coating, then full-force passes to finish.\n"
        "3. In Dial In a Material, test light Settings A then full Settings B.\n"
        "4. In Cut Settings, open Staged Passes and set a gentler Stage 1.", DIAL_IN),
    "Fibers left on the back of the card": (
        "1. Coating cut cleanly but core base is holding: add one full pass.\n"
        "2. Or increase force slightly on full passes only (keep light passes low).\n"
        "3. Trim any stray fibers with a hobby knife.\n"
        "4. If dull cuts persist, install a fresh blade.", DIAL_IN),
    "Carriage skips during a cut": (
        "1. Power-cycle the cutter after motion stops to rehome it.\n"
        "2. Reduce force or speed on a fresh spot (blade is catching).\n"
        "3. Reduce blade depth to the minimum exposure needed for your stock.\n"
        "4. Add a pass if the lighter cut stays attached.", DIAL_IN),
    "Cuts are angled or the mat slips": (
        "1. Stop the job and confirm both pinch rollers grip the mat edges.\n"
        "2. Align the mat against the cutter's loading guide.\n"
        "3. Mask cards near corner marks so the scan does not mistake them.\n"
        "4. If carriage skipped, power-cycle after motion stops to rehome.\n"
        + TRACK_OFF, OPEN_SHEET),
    "Cut is in the wrong place": (
        "1. Verify cut file and PDF match (compare Overlay preview in Printed Sheet).\n"
        "2. Check paper edge and feed arrow, then run Test Registration.\n"
        "3. If every cut is off by the same amount, use Cutter → Calibrate Cutter….\n"
        + TRACK_OFF, CALIBRATE),
    "Front and back are offset": (
        "1. Check printer duplex settings: Card Maker layouts use long-edge flip.\n"
        "2. To measure and align back offset, follow Silhouette Card Maker's alignment guide: "
        "https://alan-cha.github.io/silhouette-card-maker/docs/offset/\n"
        "3. If both sides shift against the cut, check registration and template placement.",
        OPEN_SHEET),
    "Cards print or cut at the wrong size": (
        "1. Print at Actual size (100%) and verify selected sheet size matches.\n"
        "2. Measure mark spacing with a ruler in both directions.\n"
        "3. Fix printer scaling at 100% before adjusting cutter calibration.\n"
        "4. If the cuts are still the wrong size, use Distance in Cutter → Calibrate Cutter….",
        CALIBRATE),
    "Laminate lifts or the sheet curls": (
        "1. Test pouches on offcuts with different heat and speed settings.\n"
        "2. If layers lift, increase heat slightly or run through laminator twice.\n"
        "3. If sheet curls, reduce heat and cool flat under a heavy book.", None),
    "Rollers shift, skew or mark the sheet": (
        "1. Turn off Track Enhancing in Cut Settings and try again.\n"
        "2. Keep it on only if the mat slips without it.\n"
        "3. Check Cut Settings again after selecting a material, as some presets enable it.",
        CUT_SETTINGS),
}
REGISTRATION_PROBLEM = next(iter(CUT_PROBLEMS))


# Machine calibration, stored in the cutter as Silhouette Studio stores it.
# Closing while the cutter is busy: allowed, after one plain warning.
QUIT_BUSY = ("Quit while the cutter is busy?", "Cutline stops sending. The cutter may finish what it already received.", "Quit Anyway")

MACHINE_CALIBRATION = {
    "status": "Not read yet.",
    "unsupported": "This cutter can't store a calibration yet.",
    "reading": "Reading…",
    "storing": "Saving…",
    "sheet_saved": "Saved. Print at 100% scale (disable fit to page).",
    "map_saved": "Saved. Use it to check the slits; don't cut it.",
    "squares_title": "Cut the calibration squares?",
    "squares_prompt": "Load the printed sheet face up. The cutter reads the marks, then cuts 8 squares.\n"
                      "It ends with Return to Origin, regardless of Feed and Mat.",
    "squares_hint": "+ moves cuts right (X) and down (Y); − moves them left and up. Average the crosses.",
    "lines_title": "Cut the distance lines?",
    "lines_prompt": "Load a plain sheet in the mat's top-left corner. No marks are read.\n"
                    "Cuts two pairs of slits 200 mm apart: A and B across, 1 and 2 along.\n"
                    "It ends with Return to Origin, regardless of Feed and Mat.",
    "lines_hint": "Enter what you measure with no adjustment stored. Saving 200 mm clears the stored adjustment.",
    "offset_title": "Save offset to the cutter?",
    "offset_prompt": "The cutter uses it for every cut, in any program.",
    "distance_title": "Save distances to the cutter?",
    "distance_prompt": "The cutter uses it for every cut, in any program.",
    "reset_title": "Reset the cutter's calibration?",
    "reset_prompt": "Sets offset and distance back to zero.",
    "nothing_measured": "Enter a change first.",
    "distance_unchanged": "The cutter already has these distances.",
    "refine_title": "Still off? Add an adjusted measurement",
    "refine_confirm": "Add to the cutter's distances?",
    "refine_hint": "Measured with the adjustment already stored. The difference from 200 mm is added to it.",
    "unread": "Choose Read first. This is added to the cutter's values.",
    "changed": "The cutter's values have changed. Choose Read, then try again.",
    "stored": "Saved to the cutter. Cut again to check.",
    "reset_done": "Calibration reset.",
    "read": "Read from the cutter.",
    "software_offset_warning": "Cutline also shifts every job by X {dx:+g}, Y {dy:+g} mm. "
                               "Clear it once the cutter is calibrated.",
    "software_offset_hint": "Shifts every job on this computer. Only for cutters that can't store a calibration.",
}


GLOSSARY_TITLE = "Glossary"
# Help > Glossary, set out like a manual: the Send and Design tabs, then the pages, panels and
# windows in each, then the groups of settings as they appear there. A node is (title, children);
# a group's children are (term, text) pairs. Terms use the names the controls show.
GLOSSARY = (
    ("Send", (
        ("Nest Job", (
            ("Rotations", "Sets the angles objects may be turned by to fit them. None keeps the grain of the "
                          "material."),
            ("Padding", "Sets the space left between objects."),
            ("Edge margin", "Sets how far the objects stay from the edge of the sheet."),
            ("Interlock shapes", "Fits small shapes into the gaps and holes of larger ones. Off keeps the "
                                 "boxes around objects apart."),
        )),
        ("Matrix Copy", (
            ("Columns and Rows", "Set how many copies of the whole job are cut across and down."),
            ("Horizontal spacing and Vertical spacing", "Set the gaps between copies, measured between the "
                                                        "outermost cut lines."),
            ("Fill page", "Cuts as many copies as fit on the sheet, starting at its top left."),
            ("Edge margin", "Sets how far the copies stay from the edge of the sheet when Fill page is on."),
            ("Use more sheets", "Cuts the total number of copies on as many sheets as they need. Cutline asks for "
                                "each sheet before cutting it."),
            ("Total copies", "Sets how many copies are cut on all sheets together."),
            ("Sheet to cut", "Chooses which of those sheets is shown and cut next."),
        )),
        ("Card Layout", (
            ("Media and Cards", (
                ("Layout preset", "A saved set of the sheet, orientation, card size and mark settings. Custom "
                                  "keeps the values as they are."),
                ("Sheet", "Sets the paper size."),
                ("Orientation", "Sets portrait or landscape. Best fit chooses the one that holds more cards."),
                ("Card size", "Sets the size of each card on the sheet."),
            )),
            ("Cut Layout", (
                ("Layout engine", "Sets how cards are placed. Silhouette Card Maker places them as Card Maker "
                                  "does, so the cuts match its PDFs. Centered grid centers the cards on the sheet."),
                ("Cut mode", "Sets the cut around each card. Rounded and Square cut each card on its own. "
                             "Cross-cuts cuts straight lines across the whole sheet between rows and columns."),
                ("Corner radius", "Sets how round each card's corners are cut when Cut mode is Rounded."),
                ("Line color", "Cuts only the paths of one color from an opened cut file. All colors cuts every "
                               "path."),
            )),
            ("Registration Marks", (
                ("Pattern", "Sets how many marks are printed: three, or four."),
                ("Inset", "Sets how far the marks sit from the edge of the sheet."),
                ("Separate insets", "Sets a different inset for each side of the sheet: Left, Top, Right and "
                                    "Bottom."),
                ("Arm length", "Sets the length of each arm of the L-shaped marks. Auto fits the marks around "
                               "the cards."),
                ("Thickness", "Sets the width of the printed mark lines."),
                ("Bleed", "Sets how far the artwork extends past each card edge."),
                ("Skip slots", "Leaves the listed card slots uncut. Slots are numbered from 0 at the top left, "
                               "separated by commas."),
            )),
        )),
        ("Printed Sheet", (
            ("Print File", (
                ("PDF page", "Sets which page of the printed PDF the cut is matched to."),
                ("Measurement resolution", "Sets the resolution, in pixels per inch, at which Check PDF Marks "
                                           "reads the PDF. A higher value measures more finely and takes longer."),
            )),
        )),
        ("Cut Job", (
            ("Cutter", (
                ("Cutter model", "Sets the cutter model. Auto Detect uses the model the connected cutter "
                                 "reports."),
                ("Selected cutter", "Chooses which connected cutter receives the job."),
            )),
            ("Send By", (
                ("Mode", "Sets how the job is split into groups that each get their own settings. Standard "
                         "cuts everything with the current settings. Line groups paths by line color, Fill by "
                         "fill color, and Layer by layer."),
                ("Send this group", "Includes the group in the job. Turn it off to leave the group uncut."),
                ("Preset", "Sets the material settings the group is cut with."),
                ("Tool holder", "Sets which holder cuts the group. Use preset takes the holder from the preset."),
                ("Send order", "Sets when the group is cut. Group 1 is cut first."),
            )),
            ("Cut Settings", (
                ("Tool holder", "Chooses which of the cutter's two slots these settings are for. Holder 1 is on "
                                "the left."),
                ("Blade", "Shows the tool in that holder. Cutline detects it when the cutter connects. If the "
                          "detection is wrong, choose the tool here."),
                ("Material", "A saved set of Force, Speed, Passes and the other cut settings for one kind of "
                             "paper, card or vinyl."),
                ("Tested on this stock", "Marks the material as tested on this cutter. This stops the warning "
                                         "about an untested material."),
                ("Force", "Sets how hard the blade presses. With too little force the shape stays attached. "
                          "With too much, the blade scores the mat and can tear coated stock."),
                ("Speed", "Sets how fast the blade moves. A slower speed cuts thick or delicate stock more "
                          "cleanly."),
                ("Passes", "Sets how many times the blade goes over every cut. Thick card often needs 2 to 4 "
                           "passes."),
                ("Staged Passes", "Each stage repeats the same cuts with its own force, speed, and pass count. "
                                  "Stages run from top to bottom (Stage 1, Stage 2, ...). For example, use a "
                                  "gentle Stage 1 to score a coating, then a stronger stage to cut through. "
                                  "When more than one stage is set, Cut Settings lists each stage in order "
                                  "with the total pass count; click a stage or Edit… to change it."),
                ("Allow different blade depths (advanced)", "Off by default. Enables per-stage AutoBlade depth in "
                                                            "Staged Passes when the final stage sets an AutoBlade "
                                                            "depth in holder 1. Changing depth between passes is "
                                                            "rarely needed and not yet verified on hardware; set "
                                                            "depth for the stock and adjust force and speed first. "
                                                            "Manual depth applies to all stages."),
                ("Kerf", KERF_HELP["kerf"]),
                ("Blade depth", "Sets how far the tip of an AutoBlade sticks out, from 1 to 10. Manual leaves "
                                "the depth that was set by hand on the blade."),
                ("Line Segment Overcut", "Lifts the blade at sharp corners and lowers it again facing the new "
                                         "direction, so the blade does not twist in the material. This makes "
                                         "cleaner corners on thick card."),
                ("Track Enhancing", "Rolls the sheet back and forth before the cut so the rollers grip it. "
                                    "This stops the sheet from slipping between passes."),
            )),
            ("Registration", (
                ("Scan for printed marks", "The cutter reads the marks printed on the sheet and lines up the "
                                           "cuts with the print."),
                ("Find marks automatically", "The cutter locates the first mark automatically. Turn off to "
                                             "position the blade over the first mark manually."),
                ("Scan start offset right", "Moves the mark scan start right in mm when Find marks "
                                            "automatically is on. Negative values move it left. Saved "
                                            "for every cut, test cut, and calibration that scans marks."),
                ("Scan start offset down", "Moves the mark scan start down in mm when Find marks "
                                           "automatically is on. Negative values move it up. The scan "
                                           "cannot start past the top or left edge of the mat."),
                ("Cut start offset right", "Moves cuts right in mm when no marks are scanned. Negative "
                                           "values move them left. Saved for every unregistered cut, "
                                           "test cut, and calibration distance line. Cuts that scan "
                                           "marks ignore this setting."),
                ("Cut start offset down", "Moves cuts down in mm when no marks are scanned. Negative "
                                          "values move them up. Jobs moved past an edge of the cutting "
                                          "area are blocked."),
                ("Minimum start height", "Minimum distance in mm from the top edge for a job without "
                                         "a mark scan. Jobs above this height shift down as a whole. "
                                         "Jobs that already start lower do not move. 0 turns this off."),
            )),
        )),
        ("More Cut Options", (
            ("Blade", (
                ("Acceleration", "Sets how quickly the cutter speeds up and slows down. A lower value is gentler "
                                 "on delicate or loosely held material. Auto uses the value saved with the "
                                 "material."),
                ("Tool Offset", "Sets how far the blade tip sits behind the center of the holder. The cutter "
                                "uses it to steer the blade around corners. Use 0.9 mm for a standard blade and "
                                "0 for a pen."),
                ("Blade kerf", KERF_HELP["blade_kerf"]),
                ("Kerf corner join", KERF_HELP["kerf_join"]),
                ("Kerf corner limit", KERF_HELP["kerf_limit"]),
            )),
            ("Overcut", (
                ("Software Overcut", "Starts the cut of each closed shape 0.1 mm early and ends it 0.1 mm late. "
                                     "The shape then comes free at the point where its cut begins and ends."),
                ("Point Overcut", "Makes the cutter run each straight cut a little past its corners."),
                ("Start Point Overcut", "Sets how far before its corner each straight cut starts."),
                ("End Point Overcut", "Sets how far past its corner each straight cut ends."),
                ("Seam Overcut", "Keeps cutting along the outline of each closed shape for this distance past "
                                 "where the cut started, so that part is cut twice. Use it when shapes stay "
                                 "attached at one spot."),
            )),
            ("Cut Order", (
                ("Cut Order Sorting", "Sets the order in which shapes are cut. No Sort cuts them in the order "
                                      "they were drawn. Maximize Speed shortens the travel between shapes. "
                                      "Minimize Roller Movement works down the sheet, so the sheet moves in one "
                                      "direction."),
                ("Sort Interior Contours First", "Cuts holes and inner shapes before the outline around them, so "
                                                 "the piece is still held while its inside is cut."),
                ("Delicate Media Path", "Also changes the direction of every second closed cut, which keeps "
                                        "thin material from shifting."),
                ("Pass order", "Applies when there is more than one pass. Repeat the sheet cuts every shape "
                               "once and then starts again. Finish each path cuts all the passes of one shape "
                               "before the next."),
                ("Alternate pass direction", "Cuts every second pass in the opposite direction."),
            )),
            ("Feed and Mat", (
                ("Cutting mat", "Sets the mat the sheet is on. Automatic chooses a mat from the page size. "
                                "Choose No cutting mat for backed material that goes into the cutter without a "
                                "mat."),
                ("After cutting", "Sets where the sheet goes when the cut is done. Feed the sheet out moves it "
                                  "out by the Feed Distance past the last cut. Return to start moves it back to "
                                  "where it began."),
                ("Feed Distance", "Sets how far past the last cut the sheet is fed out."),
            )),
            ("Weed Settings", (
                ("Weeding", "Removing waste material after cutting vinyl or stickers. These settings "
                            "add cuts inside the waste area."),
                ("Show Weed Settings", "Sets when Weed Border Padding and Weed Lines appear. Auto shows them for "
                                       "imported artwork and designs. Always and Never override that."),
                ("Weed Border Padding", "Cuts a rectangle this far around the whole design, so the waste comes "
                                        "away in one piece. A value of 0 cuts no rectangle."),
                ("Weed Lines", "Cuts straight lines through the waste between shapes, so the waste peels off "
                               "in strips."),
            )),
            ("Connection", (
                ("Connection method", "Sets how Cutline reaches the cutter. Automatic finds USB and Bluetooth "
                                      "cutters. A Bluetooth method connects to the cutter named in Bluetooth "
                                      "identifier."),
                ("Bluetooth identifier", "The address or name of the Bluetooth cutter to connect to."),
                ("Channel", "The Bluetooth Classic channel. Cutters usually use channel 1."),
            )),
        )),
        ("Dial In a Material", (
            ("Test Spot", (
                ("Test shape", "Sets the shape that is cut. Changing it after a cut moves to a fresh spot."),
                ("Sample size", "Sets the size of the test shape."),
                ("Test spot", "Selects the spot on the sheet to cut, or click a spot in the preview."),
                ("Cut Settings A and B", "Two sets of Force, Speed and Blade depth to compare on one spot."),
                ("Cut with", "Sets whether the next pass uses Cut Settings A or B."),
                ("Passes to cut", "Sets how many passes are cut on the spot in one run."),
            )),
            ("Test Options", (
                ("Use Registration Marks", "Prints marks on the test sheet and scans them, so each test lands "
                                           "on its printed spot."),
                ("Optional symptom", "Describe what the test cut looks like to get advice on what to change."),
            )),
            ("Test-Cut Matrix", (
                ("Force values", "The forces the matrix tries, separated by commas. Every force is cut at every "
                                 "pass count."),
                ("Pass counts", "The pass counts the matrix tries, separated by commas."),
            )),
        )),
        ("Tool Path", (
            ("Playback", (
                ("Tool Path", TOOL_PATH_HELP["view"]),
                ("Play", TOOL_PATH_HELP["play"]),
                ("Playback speed", TOOL_PATH_HELP["speed"]),
                ("Color tool path by", TOOL_PATH_HELP["color"]),
                ("Travel", TOOL_PATH_HELP["travel"]),
            )),
        )),
        ("Calibrate Cutter", (
            ("Offset", (
                ("X and Y", "How far to move the cuts onto the printed crosses. A positive X moves cuts right "
                            "and a positive Y moves them down."),
                ("Replace stored total", "Off adds the entered values to what the cutter already "
                                                      "has. On replaces the stored values."),
            )),
            ("Distance", (
                ("A to B and 1 to 2", "The distances between the cut slits, measured with no adjustment stored. "
                                      "Saving them replaces the stored distances, and 200 mm clears them."),
                ("Add to Distance", "Adds a measurement of lines that were cut with the adjustment stored."),
            )),
            ("Software Offset", (
                ("Software offset", MACHINE_CALIBRATION["software_offset_hint"]),
            )),
        )),
    )),
    ("Design", (
        ("Page Setup", (
            ("Media", (
                ("Size", "Sets the paper size. Custom uses the Width and Height below it."),
                ("Orientation", "Sets portrait or landscape."),
                ("Rotate objects with page", DESIGN_HELP["rotate_objects"]),
                ("Width and Height", "Set the size of a custom page."),
                ("Cutting mat", "Sets the mat the page is shown on and cut from."),
                ("Reveal cutting mat", "Makes the page partly see-through, so the mat shows under it."),
            )),
            ("Print", (
                ("Print margin", "Sets the margin your printer cannot print in. Print border shows it on the "
                                 "page."),
            )),
            ("Registration Marks", (
                ("Add registration marks", "Prints marks at the corners of the sheet, which the cutter scans "
                                           "to line up the cuts with the print."),
                ("Pattern", "Sets how many marks are printed: three, or four."),
                ("Inset", "Sets how far the marks sit from the edge of the sheet."),
                ("Separate insets", "Sets a different inset for each side of the sheet: Left, Top, Right and "
                                    "Bottom."),
                ("Length", "Sets the length of each arm of the L-shaped marks."),
                ("Thickness", "Sets the width of the printed mark lines."),
                ("Square", PAGE_HELP["mark_square_mm"]),
                ("L marks at the inset", PAGE_HELP["mark_anchor"]),
            )),
        )),
        ("Layers", (
            ("Layer Options", (
                ("Name", "The layer's name, shown in the Layers panel and as its cut group in Send."),
                ("Color", "The color the layer is marked with in the Layers panel."),
                ("Material", "Sets the material for this layer. Current Send settings uses "
                             "the active Cut Settings values."),
                ("Tool holder", "Sets which holder cuts the layer. From material uses the holder saved with "
                                "the material."),
                ("Cut this layer", "Includes the layer's objects in the cut."),
                ("Lock this layer", "Stops the layer's objects from being changed."),
                ("Cut Edge", LAYER_HELP["cut_edge"]),
                ("Pause after cutting", LAYER_HELP["pause_after"]),
                ("Force, Speed, Blade depth and Passes", "Checked values override the material preset for "
                                                         "this layer."),
            )),
        )),
        ("Properties", (
            ("Cutting", (
                ("Action", "Sets what the cutter does with the object. Cut cuts through. Score is sent as its "
                           "own group, so it can use lighter settings that mark the material without cutting "
                           "through. None leaves the object out of the cut."),
                ("Layer", DESIGN_HELP["object_layer"]),
            )),
            ("Line", (
                ("Line color", "Sets the color of the object's outline. Send can group cuts by line color."),
                ("Style", "Sets a solid or dashed outline. Dashed styles cut as separate dashes."),
                ("Width", "Sets how thick the outline is on screen and when it prints. A hairline does not print."),
                ("Corners", DESIGN_HELP["line_corner"]),
                ("Ends", DESIGN_HELP["line_cap"]),
                ("Print line", DESIGN_HELP["print_line"]),
            )),
            ("Fill", (
                ("Fill color", "Sets the color inside the object. Fills print on the Print & Cut sheet."),
                ("Fill type", "Sets a solid color, a gradient from the fill color to the End color, or a tiled "
                              "pattern image."),
                ("End color", "Sets the color a gradient ends at."),
                ("Angle", "Sets the direction of a gradient, in degrees."),
                ("Tile width", "Sets the width of one tile of a pattern fill."),
            )),
            ("Sketch fill", (
                ("Sketch fill", "Fills a closed shape with lines or dots the tool follows, such as a pen drawing in a "
                                "letter. The fill uses the object's action, layer and tool holder. A blade cuts "
                                "them, so choose a pen in Send to draw them. To cut the outline and draw the "
                                "lines, use Detach Lines and give each object its own tool."),
                ("Pattern", "Lines, Dashes, Waves and Zigzag run in one direction, and Crosshatch in two. "
                            "Concentric repeats the outline inward, and Spiral joins those turns into as few "
                            "lines as it can. Stipple scatters dots. Staggered dots and Dot grid line them up."),
                ("Line spacing", "Sets the distance between the lines. Dashes and waves grow with it."),
                ("Line angle", "Sets the direction of the lines, in degrees."),
                ("Dots per cm²", "Sets how many dots fill each square centimeter."),
                ("Dot size", "Sets the width of a dot. Each dot is drawn or cut as a small circle."),
                ("Include outline", DESIGN_HELP["sketch_outline"]),
            )),
            ("Sketch edge", (
                ("Sketch edge", "Sends hand-drawn strokes or dots in place of the outline. The edge uses the object's "
                                "action, layer and tool holder. A sketched outline does not cut a shape out cleanly, "
                                "so choose a pen in Send to draw it."),
                ("Edge pattern", "Hand drawn goes along the outline with strokes that wander a little. Dots are "
                                 "evenly spaced on the outline. Stipple dots are scattered along it."),
                ("Strokes", "Sets how many times the outline is drawn."),
                ("Wander", "Sets how far a stroke may leave the outline."),
                ("Dot spacing", "Sets the distance between dots along the outline. A dot that would touch another "
                                "in a sharp corner is left out."),
                ("Dot size", "Sets the width of a dot. Each dot is drawn or cut as a small circle."),
            )),
            ("Shadow", (
                ("Shadow", "Adds a copy of the object in one color, offset and printed under it. A shadow is "
                           "never cut."),
                ("X offset and Y offset", "Set how far the shadow sits from the object."),
                ("Color", "Sets the color of the shadow."),
                ("Opacity", "Sets how solid the shadow is. 100% hides what is under it."),
            )),
        )),
        ("Text", (
            ("Text Style", (
                ("Font", "Sets the typeface. Bold and Italic use that font's bold and italic styles."),
                ("Selected letters", "Take a change of font, size, bold, italic, or underline on their own. "
                                     "Edit the text and select the letters first."),
                ("Underline", "Draws a line under the text. The line is joined to any letter it touches, so "
                              "they cut as one outline."),
                ("Justification", "Aligns text left, center, or right."),
                ("Size", "Sets the text height in points. 72 pt is about 25 mm."),
                ("Character spacing", "Sets the space between letters, as a percentage of the normal spacing."),
                ("Line spacing", "Sets the space between lines, as a percentage of the normal spacing."),
                ("Box width", "Wraps the text onto a new line at this width. The green handle beside a selected "
                              "text drags it. 0 keeps each line as typed."),
            )),
            ("Text to Path", (
                ("Text to Path", "Sets the text along a line or shape. Select the text and the line, then "
                                 "choose Text to Path."),
                ("Offset", "Moves the text off the line. A positive value lifts it above the line and a "
                           "negative value drops it below."),
                ("Start", "Sets how far along the path the text begins."),
            )),
        )),
        ("Images", (
            ("Image Effects", (
                ("Brightness, Contrast, Saturation and Hue", "Change how a placed image looks and prints. The "
                                                             "original image is kept, and tracing reads the "
                                                             "original."),
            )),
            ("Trace", (
                ("Trace area", "Select Trace Area traces only the part of the image you drag over. Whole Image "
                               "traces all of it."),
                ("Threshold", "Sets which parts of the image are traced. Pixels darker than this level are "
                              "traced, so a higher value takes in lighter areas."),
                ("High pass filter", "Traces brightness edges (contrast transitions) in the image."),
                ("Scale (smoothing)", "Blurs the image before tracing. A higher value gives smoother outlines "
                                      "with less detail."),
                ("Show trace preview", "Shows on the image the area that will be traced."),
            )),
            ("Trace and Bleed", (
                ("Trace from", "Sets what marks the edge of a sticker: the image's transparency, its dark "
                               "artwork, or its light artwork. Automatic chooses one."),
                ("Threshold", "Sets which parts of the image are traced. Pixels darker than this level are "
                              "traced."),
                ("Include interior holes", "Also cuts the holes inside the traced shape."),
                ("Print bleed", "Extends the printed image this far past the cut line, so a slightly shifted "
                                "cut leaves no white edge."),
            )),
        )),
        ("Transform", (
            ("Transform", (
                ("Position", "Sets X and Y: where the reference point of the selection is, measured from the "
                             "top left of the page. The reference point is the center unless another is picked."),
                ("Dimensions", "Sets W and H, the width and height of the selection."),
                ("Corner radius", "Sets how round a rectangle's corners are."),
                ("Lock aspect ratio", "Keeps width and height in proportion when either one changes."),
                ("Rotation", "Sets the angle of the selection, in degrees."),
                ("Reference point", "Sets the point of the selection that X and Y measure to, that a typed "
                                    "width, height or angle leaves in place, and that rotation turns about. "
                                    "One object's points are those of its own box, which turns with it."),
                ("Align To", "Sets what Align and Space measure against: the selection or the page. One "
                             "object alone always aligns to the page."),
                ("Center on Page", "Moves the selection, as one block, to the middle of the page."),
            )),
            ("Advanced Transform", (
                ("Step", "Sets how far the arrow buttons move the selection."),
                ("Move By", "Moves the selection by the X and Y distances entered."),
                ("Rotate By", "Turns the selection by the angle entered."),
                ("Center of rotation", "Shows a draggable crosshair used as the rotation pivot."),
                ("Scale", "Resizes the selection by the percentage entered. 100% keeps its size."),
                ("Shear", "Slants the selection by the Horizontal and Vertical angles."),
            )),
        )),
        ("Replicate, Offset, Warp, Rhinestones, Emboss and Nesting", (
            ("Replicate", (
                ("Method", "Sets how copies are placed: from a preset, in a grid, in a direction, or along a "
                           "path."),
                ("Preset", "A ready-made arrangement of copies, such as a row, a column or a page full."),
                ("Spacing", "Sets the space a preset leaves between copies."),
                ("Columns and Rows", "Set how many copies a grid has across and down."),
                ("Column spacing and Row spacing", "Set the space between the copies of a grid."),
                ("Copies", "Sets how many copies are made in a direction or along a path."),
                ("Distance", "Sets the space between copies made in a direction."),
                ("Direction", "Sets the direction copies are made in. 0° is to the right and 90° is down."),
                ("Turn to follow the path", "Turns each copy placed on a path to match the path's direction "
                                            "there."),
                ("Show preview", "Draws the result as a dashed outline before it is applied."),
            )),
            ("Offset", (
                ("Distance", "Sets how far the offset outline sits from the shape. A positive value draws it "
                             "outside the shape and a negative value draws it inside."),
                ("Corners", "Sets how the offset outline turns a corner. Corner keeps corners sharp. "
                            "Round curves them."),
            )),
            ("Warp", (
                ("Style", "Sets the shape the selection is bent into. Arc bends it around a circle, up to a half "
                          "turn. Arch, Wave and Rise move it up or down along a curve. Dome moves only the top "
                          "edge, Bowl only the bottom edge and Bulge both. Taper narrows the top."),
                ("Amount", "Sets how far the selection bends. A negative value bends it the other way."),
            )),
            ("Rhinestones", (
                ("Rhinestones", "Cuts a template of round holes that hold rhinestones for pressing onto fabric. "
                                "The new holes keep the spacing from stones already in the design, so an edge "
                                "can be filled with a second size. Release Compound Path separates the holes, "
                                "so single stones can be moved or deleted."),
                ("Place", "Sets where the stones go. Edge follows the outline, with a stone on each sharp "
                          "corner. Linear Fill makes straight rows inside the shape. Radial Fill makes rows "
                          "that follow the outline inward."),
                ("Stone size", "The SS size on the packet, with the widest stone usually sold as that size. "
                               "Your own stones are listed after the standard sizes."),
                ("Hole", "Sets the diameter of the holes, a little wider than the stone. Stones vary by brand, so "
                         "cut a few holes and try the stones first. A kerf in the design widens the holes by "
                         "its width."),
                ("New Stone…", "Saves a stone of your own, with its name, diameter and hole, to use in any design. "
                               "Saving under the same name changes the stone."),
                ("Delete Stone", "Deletes the chosen stone if it is one of your own. Holes already in a design "
                                 "stay."),
                ("Add to Pattern", "Adds the chosen stone and hole to the end of a pattern. Add Stones repeats the "
                                   "pattern along each row and makes one object for each size. Clear Pattern goes "
                                   "back to one stone."),
                ("Spacing", "Sets the least material left between two holes. Edge and Radial Fill spread the "
                            "stones evenly, so the space can be wider."),
                ("Add Stones", "Adds the holes and sets the Action of the selected shapes to None, so only the "
                               "holes are cut."),
                ("Place Single Stones", "Click the page to add one stone of the chosen size, or click a stone to "
                                        "remove it. Escape stops. Single stones of one size share an object."),
            )),
            ("Emboss", (
                ("Emboss", "Adds lines for an embossing tool, which presses the sheet into a soft embossing mat. "
                           "In Send, give the tool's holder a preset without a blade, such as Pen, no blade, "
                           "and test the force on scrap."),
                ("Fill", "Sets what is pressed inside the outline. None presses the outline alone. Lines and "
                         "Crosshatch are straight lines. Concentric repeats the outline inward. Spiral works "
                         "inward without lifting the tool where the shape allows."),
                ("Spacing", "Sets the distance between the lines of the fill."),
                ("Angle", "Turns the lines of a Lines or Crosshatch fill."),
                ("Score the edge first", "Scores the outline with the blade in Tool Holder 1, then presses inside "
                                         "it with the tool in Tool Holder 2. This raises the paper more. Set a "
                                         "light score for Tool Holder 1 in Send, or the blade cuts through."),
                ("Embossing tip", "Match the tool in the holder. The fine tip is 1 mm wide and presses close to the "
                                  "scored edge. The wide tip is 3 mm wide and presses farther in, for a softer "
                                  "edge."),
                ("Edge lines", "Sets how many lines are pressed inside the scored edge, each half a tip farther in."),
                ("Tool holder", "Sets which holder has the embossing tool."),
                ("Add Emboss Lines", "Adds the lines. A scored shape is grouped with its lines. Otherwise the Action "
                                     "of the selected shapes becomes None, so only the lines are pressed."),
                ("Mirror when sent", "Flips the whole design left to right in Send. Load the sheet face down, and the "
                                     "design is raised on its front. It cannot be used with registration marks."),
            )),
            ("Nesting", (
                ("Nest in", "Sets where Nest packs the selection. Cut area uses the area the cutter can reach. "
                            "Selected border uses the front-most selected shape."),
                ("Rotations", "Sets the angles Nest may turn shapes by to fit them. None keeps them as they "
                              "are."),
                ("Padding", "Sets the space Nest leaves between shapes."),
                ("Interlock shapes", "Fits small shapes into the gaps and holes of larger ones. Off keeps the "
                                     "boxes around shapes apart."),
            )),
        )),
        ("Drawing Tools", (
            ("Tool Options", (
                ("Action", "Sets the Action that new objects get: Cut, Score or None."),
                ("Radius", "Sets the corner radius of new rectangles."),
                ("Sides", "Sets how many sides a new polygon has."),
                ("Size", "Sets the width of the eraser."),
                ("Scale Selection to Length", "Resizes the selection so the distance measured with the Measure "
                                              "tool becomes the length you enter."),
            )),
        )),
        ("Grid and Guides", (
            ("Grid", (
                ("Show grid", "Shows a grid on the page."),
                ("Spacing", "Sets the distance between the main grid lines."),
                ("Divisions", "Sets how many parts each grid square is split into by fainter lines."),
                ("Style", "Sets a square or isometric grid."),
                ("Color", "Sets the color of the grid lines."),
                ("Snap to grid", "Moves objects and points to the nearest grid line as you drag them."),
                ("Smart snapping", "Lines up moving shapes with the edges and centers of nearby shapes."),
            )),
            ("View", (
                ("Mat Grid", "Shows the grid printed on the cutting mat."),
                ("Rulers", "Shows rulers. Drag from a ruler to add a guide, and drag a guide back onto it to "
                           "remove it."),
                ("Guides", "Shows the guides on the page."),
                ("Crosshairs", "Shows lines through the pointer across the whole page."),
                ("Cutting mat", "Shows the cutting mat around the page."),
                ("Page Focus", "Hides the cutting mat and fits the view to the page."),
                ("Print border", "Shows the print margin, the area your printer cannot reach."),
                ("Cut border", "Shows the area the cutter can reach."),
            )),
        )),
    )),
)
