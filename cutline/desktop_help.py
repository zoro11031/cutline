"""Help shared by the native desktop frontends."""

BLADE_VALUE_TEXT = {"depth": "Manual", "acceleration": "Auto", "light_passes": "Off",
                    "light_force": "Same as Force", "light_speed": "Same as Speed"}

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
# Advanced Options. Names and help for both frontends.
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

# The names those controls have in both frontends, which the glossary uses too.
PAGE_CONTROL_NAMES = {
    "mark_square_mm": "Square (mm)",
    "mark_anchor": "L marks at the inset",
}
# L mark placement, by regmarks.ANCHORS: center lines (regmarks.CENTER) or outer edge (regmarks.OUTER).
ANCHOR_LABELS = {"center": "Center lines", "outer": "Outer edge"}
KERF_JOIN_LABELS = {"miter": "Miter", "round": "Round", "bevel": "Bevel"}

GLOSSARY_TITLE = "Glossary"
# Help > Glossary: every setting in Cut Settings, More Cut Options and Page Setup's registration
# marks, by the group it sits in. Terms use the names the controls show in both frontends.
GLOSSARY = (
    ("Cut Settings", (
        ("Tool Holder", "Chooses which of the cutter's two slots these settings are for. Holder 1 is on the left."),
        ("Blade", "Shows the tool in that holder. Cutline detects it when the cutter connects. If the "
                  "detection is wrong, choose the tool here."),
        ("Kerf", KERF_HELP["kerf"]),
        ("Material", "A material is a saved set of the settings below for one kind of paper, card or vinyl."),
        ("Force", "Sets how hard the blade presses. With too little force the shape stays attached. With too "
                  "much, the blade scores the mat and can tear coated stock."),
        ("Speed", "Sets how fast the blade moves. A slower speed cuts thick or delicate stock more cleanly."),
        ("Passes", "Sets how many times the blade goes over every cut. Thick card often needs 2 to 4 passes."),
        ("Lighter first passes", "Cuts the first passes with less force and speed than the rest. This scores "
                                 "a coating or laminate before the blade cuts through it."),
        ("Blade depth", "Sets how far the tip of an AutoBlade sticks out, from 1 to 10. Manual leaves the "
                        "depth that was set by hand on the blade."),
        ("Line Segment Overcut", "Lifts the blade at sharp corners and lowers it again facing the new direction, "
                                 "so the blade does not twist in the material. This makes cleaner corners on "
                                 "thick card."),
        ("Track Enhancing", "Rolls the sheet back and forth before the cut so the rollers grip it. This stops "
                            "the sheet from slipping between passes."),
    )),
    ("Blade", (
        ("Acceleration", "Sets how quickly the cutter speeds up and slows down. A lower value is gentler on "
                         "delicate or loosely held material. Auto uses the value saved with the material."),
        ("Tool Offset", "Sets how far the blade tip sits behind the center of the holder. The cutter uses it to "
                        "steer the blade around corners. Use 0.9 mm for a standard blade and 0 for a pen."),
    )),
    ("Blade Kerf", (
        ("Blade kerf", KERF_HELP["blade_kerf"]),
        ("Kerf corner join", KERF_HELP["kerf_join"]),
        ("Kerf corner limit", KERF_HELP["kerf_limit"]),
    )),
    ("Overcut", (
        ("Software Overcut", "Starts the cut of each closed shape 0.1 mm early and ends it 0.1 mm late. The shape "
                             "then comes free at the point where its cut begins and ends."),
        ("Point Overcut", "Makes the cutter run each straight cut a little past its corners. Start Point "
                          "Overcut and End Point Overcut set how far."),
        ("Seam Overcut", "Keeps cutting along the outline of each closed shape for this distance past where the "
                         "cut started, so that part is cut twice. Use it when shapes stay attached at one spot."),
    )),
    ("Cut Order", (
        ("Cut Order Sorting", "Sets the order in which shapes are cut. No Sort cuts them in the order they were "
                              "drawn. Maximize Speed shortens the travel between shapes. Minimize Roller "
                              "Movement works down the sheet, so the sheet moves in one direction."),
        ("Sort Interior Contours First", "Cuts holes and inner shapes before the outline around them, so the "
                                         "piece is still held while its inside is cut."),
        ("Delicate Media Path", "Also changes the direction of every second closed cut, which keeps thin "
                                "material from shifting."),
        ("Pass order", "Applies when there is more than one pass. Repeat the sheet cuts every shape once and "
                       "then starts again. Finish each path cuts all the passes of one shape before the next."),
        ("Alternate pass direction", "Cuts every second pass in the opposite direction."),
    )),
    ("Feed and Mat", (
        ("Cutting mat", "Sets the mat the sheet is on. Automatic chooses a mat from the page size. Choose No "
                        "cutting mat for backed material that goes into the cutter without a mat."),
        ("After cutting", "Sets where the sheet goes when the cut is done. Feed the sheet out moves it out by the "
                          "Feed Distance past the last cut. Return to start moves it back to where it began."),
    )),
    ("Weed Settings", (
        ("Weeding", "Weeding is peeling the waste away after you cut vinyl or stickers. These settings add cuts "
                    "in the waste to make that easier."),
        ("Show Weed Settings", "Sets when Weed Border Padding and Weed Lines appear. Auto shows them for imported "
                               "artwork and designs. Always and Never override that."),
        ("Weed Border Padding", "Cuts a rectangle this far around the whole design, so the waste comes away in "
                                "one piece. A value of 0 cuts no rectangle."),
        ("Weed Lines", "Cuts straight lines through the waste between shapes, so the waste peels off in strips."),
    )),
    ("Registration", (
        ("Scan for printed marks", "The cutter reads the marks printed on the sheet and lines up the cuts with "
                                   "the print."),
        ("Find marks automatically", "The cutter looks for the first mark by itself. Turn it off to move the "
                                     "blade over the first mark yourself before the scan."),
        ("Add registration marks", "Prints marks at the corners of the sheet, which the cutter scans to line up "
                                   "the cuts with the print."),
        ("Pattern", "Sets how many marks are printed: three, or four."),
        ("Inset", "Sets how far the marks sit from the edge of the sheet."),
        ("Separate insets", "Sets a different inset for each side of the sheet."),
        ("Length", "Sets the length of each arm of the L-shaped marks."),
        ("Thickness", "Sets the width of the printed mark lines."),
        ("Square", PAGE_HELP["mark_square_mm"]),
        ("L marks at the inset", PAGE_HELP["mark_anchor"]),
    )),
)


def glossary_sections(query=""):
    """The glossary's sections, each with the terms whose name or text contains `query`
    (any case); sections with no such term are left out. An empty query keeps everything."""
    words = query.casefold().split()
    if not words:
        return GLOSSARY
    found = []
    for section, entries in GLOSSARY:
        kept = tuple((term, text) for term, text in entries
                     if all(word in f"{term} {text}".casefold() for word in words))
        if kept:
            found.append((section, kept))
    return tuple(found)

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
    "squares_prompt": "Load the printed sheet face up. The cutter reads the marks, then cuts 8 squares.",
    "squares_hint": "+ moves cuts right (X) and down (Y); − moves them left and up. Average the crosses.",
    "lines_title": "Cut the distance lines?",
    "lines_prompt": "Load a plain sheet in the mat's top-left corner. No marks are read.\n"
                    "Cuts two pairs of slits 200 mm apart: A and B across, 1 and 2 along.",
    "lines_hint": "Measure A to B and 1 to 2. Both should be 200 mm.",
    "offset_title": "Save offset to the cutter?",
    "offset_prompt": "The cutter uses it for every cut, in any program.",
    "distance_title": "Save distances to the cutter?",
    "distance_prompt": "The cutter uses it for every cut, in any program.",
    "reset_title": "Reset the cutter's calibration?",
    "reset_prompt": "Sets offset and distance back to zero.",
    "nothing_measured": "Enter a change first.",
    "stored": "Saved to the cutter. Cut again to check.",
    "reset_done": "Calibration reset.",
    "read": "Read from the cutter.",
    "software_offset_warning": "Cutline also shifts every job by X {dx:+g}, Y {dy:+g} mm. "
                               "Clear it once the cutter is calibrated.",
    "software_offset_hint": "Shifts every job on this computer. Only for cutters that can't store a calibration.",
}
