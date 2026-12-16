"""Help shared by the native desktop frontends."""

BLADE_VALUE_TEXT = {"depth": "Manual", "acceleration": "Auto", "light_passes": "Off",
                    "light_force": "Same as Force", "light_speed": "Same as Speed",
                    "light_depth": "Same as Depth"}

# One line under each group of More Cut Options, saying what the group is for.
GROUP_HELP = {
    "Blade": "How the blade moves and steers.",
    "Overcut": "Extra cutting past corners and start points, so shapes come free cleanly.",
    "Cut Order": "Which shapes are cut first, and in which direction.",
    "Feed and Mat": "The cutting mat, and where the sheet goes when the cut is done.",
    "Weed Settings": "Extra cuts in the waste around vinyl and sticker shapes, so it peels away easily.",
    "Connection": "How Cutline reaches the cutter.",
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
    "kerf": "The width of material the blade removes. Outlines move out by half of it and holes move in, so "
            "cut parts come out at their drawn size. Blade's kerf uses the kerf saved for the blade in this "
            "holder, and 0 cuts on the lines as drawn.",
    "blade_kerf": "The kerf saved for each kind of blade. A tool holder uses it when Kerf is set to Blade's kerf.",
    "kerf_join": "How a moved outline turns a corner. Miter keeps the point, Round rounds it, and Bevel cuts it off.",
    "kerf_limit": "With Miter, a corner whose point would reach further than this many times the offset is "
                  "beveled instead.",
}

# Where the mark scan starts, for a sheet that does not lie where the cutter starts looking. One
# saved pair, used with whichever cutter is selected, set under Registration in Send in both frontends.
SCAN_OFFSET_NAMES = {"right": "Scan start offset right (mm)", "down": "Scan start offset down (mm)"}
SCAN_OFFSET_HELP = {
    "right": "Starts the mark scan this far to the right. Raise it when the cutter starts too far left and "
             "misses the first mark. Below 0 starts it further left.",
    "down": "Starts the mark scan this far down the sheet. Below 0 starts it further up.",
}
SCAN_OFFSET_NOT_SAVED = "Scan start offset was not saved"

# Where a cut that scans no marks is put, for a sheet that does not lie at the corner the cutter
# measures from. One saved set, used with whichever cutter is selected, under Registration in Send
# in both frontends, whether or not Scan for printed marks is on.
START_SHIFT_NAMES = {"right": "Cut start offset right (mm)", "down": "Cut start offset down (mm)",
                     "min_y": "Minimum start height (mm)"}
START_SHIFT_HELP = {
    "right": "Starts every cut this far to the right when no marks are scanned. Below 0 starts them "
             "further left.",
    "down": "Starts every cut this far down the sheet when no marks are scanned. Raise it when cuts "
            "start too high. Below 0 starts them further up.",
    "min_y": "The least distance from the top at which a job without a mark scan may start. A job that "
             "would start above it is moved down, whole, until its first cut is there. 0 turns it off.",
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
    "passes": "How many times the tool goes over each cut.",
    "depth": "How far the AutoBlade tip sticks out. Manual keeps the depth set by hand.",
    "holder": "The slot the tool is in.",
    "acceleration": "How quickly the cutter speeds up and slows down.",
    "blade_diameter_mm": "How far the blade tip sits off center, for steering around corners.",
    "lift_head": "Lifts the blade at sharp corners so it turns above the material.",
    "sharpen_corners": "Runs straight cuts slightly past their corners.",
    "corner_start_mm": "How far each straight cut starts before its corner.",
    "corner_end_mm": "How far each straight cut runs past its corner.",
    "track_enhancing": "Rolls the sheet back and forth first so it can't slip between passes.",
    "path_order": "Drawing order, shortest travel, or top to bottom.",
    "pass_order": "Repeat the whole sheet, or finish each shape.",
    "interior_first": "Cuts holes before outer edges.",
    "delicate_media": "Alternates cut direction to hold thin material.",
    "overcut_mm": "How far to cut again along each closed shape.",
    "software_overcut": "Cuts 0.1 mm past the start of each closed shape.",
    "alternate_direction": "Cuts every second pass in reverse.",
    "weed_border_mm": "How far out to cut a frame around the design. 0 for none.",
    "weed_lines": "Cuts lines through the waste between shapes.",
    "light_passes": "How many of the passes are cut lighter first.",
    "light_force": "Force for the lighter passes.",
    "light_speed": "Speed for the lighter passes.",
    "light_depth": "AutoBlade depth for the lighter passes. Used only when Blade depth is set.",
    "registration": "Use printed marks to line up the cut.",
    "auto_search": "Let the cutter find the first mark on its own.",
    "mark_inset_mm": "Distance from the paper edge to the marks.",
    "separate_insets": "Set the left, top, right and bottom insets one by one.",
    "mark_length_mm": "Length of the marks. Auto fits them around your cards.",
    "mark_thickness_mm": "Width of the printed mark lines.",
    "bleed_mm": "How far the artwork extends past each card edge.",
    "mat": "Automatic picks the mat from the page size.",
    "end_position": "Feed the sheet out, or move it back to the start.",
    "end_feed_mm": "How far past the last cut to feed.",
}

# Design controls, shared by both Designs (CONTROL_HELP is Send's).
DESIGN_HELP = {
    "object_layer": "The layer the selected objects are on. Its material and settings decide how they cut.",
    "rotate_objects": "Turn the design with the page when its orientation differs from the one Page Setup opened "
                      "with: clockwise into landscape, back into portrait.",
}

# The Tool Path view of the sheet preview: the same words in both frontends.
TOOL_PATH_HELP = {
    "view": "Show the cut as the cutter is told to make it: each cut in order, and the travel between cuts. "
            "Play it, or drag to any point. With Point Overcut on, its extensions are drawn at each corner of "
            "30° or more, and each such corner is ringed.",
    "play": "Play the cut from the scrubber's position. At the end, Play starts over. "
            "The tool marker is a crosshair while the blade is down and a triangle while the tool is lifted.",
    "position": "Drag to any point in the cut.",
    "speed": "How fast the cut plays back. It is a viewing speed: the same for every move, and not the cutter's.",
    "color": "What the colors of the cuts show: their order, which pass each is, or the tool and settings. "
             "Click a path's box in the key on the sheet to hide it or show it again.",
    "travel": "Show the moves the tool makes lifted, between cuts.",
}

# Colorblind mode, in Preferences and the Send preview's options: the same words in both frontends.
COLORBLIND_HELP = "Use blue and orange. Failed checks also get a label or dashed outline."

# Text size, in Preferences beside Theme: the same name and help in both frontends.
# Its choices are config.TEXT_SIZES, by name.
TEXT_SIZE_NAME = "Text size"
TEXT_SIZE_HELP = "Make the interface text smaller or larger. Controls, icons and the design keep their size."

SETUP_STEPS = (
    "1. Open or draw: Send is a tab of the right dock, beside Properties and Layers, and its preview lies over the design. There, What to cut shows what will be cut; Open… takes a design, a cut file, or a printed sheet, and Edit in Design opens it for drawing. File → New in Design opens New Document: pick a sheet, a cutting mat, a card layout or a Print & Cut page. Page Setup is a tab of the right dock, under Properties, Layers and Send, as is each other panel; the toolbar's Page Setup button (Ctrl+F1) selects it. There, the registration mark settings include Square (mm), the top-left square's size, and L marks at the inset, which puts each L mark at the inset by its centre lines or its outer edge. Drop SVG, DXF, Studio3, StencilCraft, or image files on the Design canvas to add them. Use Curve for smooth paths through clicked points.\n\n"
    "2. Choose material: On the Send tab, under Cut Job, connect your cutter and select a material. Under Blade, Kerf (mm) is the width this tool holder's blade removes: cut outlines move half of it, outward on outlines and inward on holes, so a part comes out at its drawn size. Blade's kerf uses the kerf saved for the blade in the holder, under Blade kerf in Advanced Options; 0 cuts on the lines as drawn.\n\n"
    "3. Test & cut: For printed sheets, choose Test Registration under Registration in Cut Job. Then choose Send to Cutter."
)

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
    "Registration marks won’t scan": (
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
        "4. In Cut Settings, enable Lighter first passes under Passes.", DIAL_IN),
    "Fibers left on the back of the card": (
        "1. Coating cut cleanly but core base is holding: add one full pass.\n"
        "2. Or increase force slightly on full passes only (keep light passes low).\n"
        "3. Trim any stray fibers with a hobby knife.\n"
        "4. If dull cuts persist, install a fresh blade.", DIAL_IN),
    "Carriage skips during a cut": (
        "1. Power-cycle the cutter after motion stops so it can rehome.\n"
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
        "2. To measure and align back offset, follow Silhouette Card Maker’s alignment guide: "
        "https://alan-cha.github.io/silhouette-card-maker/docs/offset/\n"
        "3. If both sides shift against the cut, compare registration and template placement instead.",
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
    "sheet_saved": "Saved. Print it at 100 %, not fit to page.",
    "map_saved": "Saved. Use it to check the slits; don't cut it.",
    "squares_title": "Cut the calibration squares?",
    "squares_prompt": "Load the printed sheet face up. The cutter reads the marks, then cuts 8 squares.\n"
                      "It ends with Return to Origin, whatever Feed Options says.",
    "squares_hint": "+ moves cuts right (X) and down (Y); − moves them left and up. Average the crosses.",
    "lines_title": "Cut the distance lines?",
    "lines_prompt": "Load a plain sheet in the mat's top-left corner. No marks are read.\n"
                    "Cuts two pairs of slits 200 mm apart: A and B across, 1 and 2 along.\n"
                    "It ends with Return to Origin, whatever Feed Options says.",
    "lines_hint": "Enter what you measure with no adjustment stored. 200 mm means none: saving it removes one.",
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
                ("Tool Holder", "Chooses which of the cutter's two slots these settings are for. Holder 1 is on "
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
                ("Lighter first passes", "Cuts the first passes with less force, speed or blade depth than the rest. This "
                                         "scores a coating or laminate before the blade cuts through it."),
                ("Light passes", "Sets how many of the passes are cut lighter."),
                ("Light force", "Sets the force of the lighter passes. Same as Force uses Force."),
                ("Light speed", "Sets the speed of the lighter passes. Same as Speed uses Speed."),
                ("Light blade depth", "Sets the AutoBlade depth of the lighter passes. Same as Depth uses Blade "
                                      "depth. It is sent only when Blade depth is set, so that the full passes "
                                      "set their own depth after it."),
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
                ("Find marks automatically", "The cutter looks for the first mark by itself. Turn it off to "
                                             "move the blade over the first mark yourself before the scan."),
                ("Scan start offset right", "Moves the place where the cutter starts looking for the first "
                                            "mark, to the right. Raise it when the cutter starts too far left "
                                            "and misses the mark, for example with a mat Cutline has no setting "
                                            "for. Below 0 moves the start left. It is saved with Cutline's settings, and "
                                            "every cut, test and calibration that scans marks uses it, on "
                                            "whichever cutter is selected."),
                ("Scan start offset down", "The same, down the sheet. Below 0 moves the start up. The scan "
                                           "cannot start off the top or the left edge of the mat."),
                ("Cut start offset right", "Moves every cut to the right when no marks are scanned. A cut "
                                           "without a mark scan is measured from the corner the cutter takes "
                                           "for the top left of the sheet, and a sheet does not always sit "
                                           "there. Below 0 moves the cuts left. It is saved with Cutline's "
                                           "settings, and every cut, test cut and calibration line that scans "
                                           "no marks uses it, on whichever cutter is selected. A cut that "
                                           "scans marks is measured from the marks and does not."),
                ("Cut start offset down", "The same, down the sheet. Raise it when cuts start too high. "
                                          "Below 0 moves them up. A job moved past an edge of the cutting "
                                          "area is not sent."),
                ("Minimum start height", "The least distance from the top at which a job without a mark scan "
                                         "may start. A job whose first cut would be above it is moved down, "
                                         "whole, until that cut is there, so nothing moves within the job. "
                                         "A job that already starts lower is left alone. 0 turns it off. "
                                         "The job is moved within its sheet: one that would be moved past the "
                                         "end of the sheet is not sent. A numbered test spot is not moved by "
                                         "it, and a corner test is moved exactly as its job was: either is "
                                         "refused where it would start above the minimum."),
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
                ("Weeding", "Weeding is peeling the waste away after you cut vinyl or stickers. These settings "
                            "add cuts in the waste to make that easier."),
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
                ("Test spot", "Chooses the spot on the sheet to cut. You can also click a spot in the preview."),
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
                ("Set exact total instead of adding", "Off adds the entered values to what the cutter already "
                                                      "has. On replaces the stored values."),
            )),
            ("Distance", (
                ("A to B and 1 to 2", "The measured distances between the cut slits. Both should be 200 mm. "
                                      "Saving them corrects the cutter's distance scale."),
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
                ("Material", "Sets the material the layer's objects are cut with. Send's current settings uses "
                             "whatever Cut Settings shows when the job is sent."),
                ("Tool Holder", "Sets which holder cuts the layer. The material's uses the holder saved with "
                                "the material."),
                ("Cut this layer", "Includes the layer's objects in the cut."),
                ("Lock this layer", "Stops the layer's objects from being changed."),
                ("Cut Edge", LAYER_HELP["cut_edge"]),
                ("Pause after cutting", LAYER_HELP["pause_after"]),
                ("Force, Speed, Blade depth and Passes", "A ticked value is used for this layer in place of "
                                                         "the material's."),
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
                ("Width", "Sets how thick the outline prints. Hairline is the thinnest line."),
            )),
            ("Fill", (
                ("Fill color", "Sets the color inside the object. Fills print on the Print & Cut sheet."),
                ("Fill type", "Sets a solid color, a gradient from the fill color to the End color, or a tiled "
                              "pattern image."),
                ("End color", "Sets the color a gradient ends at."),
                ("Angle", "Sets the direction of a gradient, in degrees."),
                ("Tile width", "Sets the width of one tile of a pattern fill."),
            )),
            ("Shadow", (
                ("Shadow", "Adds a copy of the object in one color, offset and printed under it. A shadow is "
                           "never cut."),
                ("X offset and Y offset", "Set how far the shadow sits from the object."),
                ("Color", "Sets the color of the shadow."),
                ("Opacity", "Sets how solid the shadow is. 100 % hides what is under it."),
            )),
        )),
        ("Text", (
            ("Text Style", (
                ("Font", "Sets the typeface. Bold and Italic use that font's bold and italic styles."),
                ("Justification", "Lines up the lines of text on the left, the center or the right."),
                ("Size", "Sets the text height in points. 72 pt is about 25 mm."),
                ("Character spacing", "Sets the space between letters, as a percentage of the normal spacing."),
                ("Line spacing", "Sets the space between lines, as a percentage of the normal spacing."),
                ("Box width", "Wraps the text onto a new line at this width. No wrap keeps each line as typed."),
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
                ("High pass filter", "Traces the edges in the image, where the shade changes, in place of its "
                                     "dark areas."),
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
                ("Center of rotation", "Shows a crosshair you can drag. Rotations turn about it."),
                ("Scale", "Resizes the selection by the percentage entered. 100 % keeps its size."),
                ("Shear", "Slants the selection by the Horizontal and Vertical angles."),
            )),
        )),
        ("Replicate, Offset and Nesting", (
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
                ("Corners", "Sets how the offset outline turns a corner. Corner keeps it sharp and Round "
                            "rounds it."),
            )),
            ("Nesting", (
                ("Nest in", "Sets where Nest packs the selection. Cut area uses the area the cutter can reach. "
                            "Selected border uses the front-most selected shape."),
                ("Rotations", "Sets the angles Nest may turn shapes by to fit them. None keeps them as they "
                              "are."),
                ("Padding", "Sets the space Nest leaves between shapes."),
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
        ("Grid and View", (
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
