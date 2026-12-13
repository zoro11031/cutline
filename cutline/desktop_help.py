"""Help shared by the native desktop frontends."""

BLADE_VALUE_TEXT = {"depth": "Manual", "acceleration": "Auto", "light_passes": "Off",
                    "light_force": "Same as Force", "light_speed": "Same as Speed"}

CONTROL_HELP = {
    "force": "How hard the tool presses.",
    "speed": "How fast the tool moves.",
    "passes": "How many times the tool goes over each cut.",
    "depth": "Sets AutoBlade depth in holder 1 on compatible cutters. "
             "Choose Manual to leave the depth set on the tool.",
    "holder": "The slot holding the tool.",
    "acceleration": "How quickly the cutter speeds up and slows down.",
    "blade_diameter_mm": "Helps a blade turn at corners. Use 0 for a pen.",
    "sharpen_corners": "Slightly overcut straight corners for cleaner edges on thick stock or small sharp shapes. "
                       "Has no effect on rounded edges.",
    "corner_start_mm": "How far to extend the start of the cut.",
    "corner_end_mm": "How far to extend the end of the cut.",
    "track_enhancing": "Feed the sheet back and forth before cutting to grip thick stock and prevent slipping across passes.",
    "path_order": "Choose the order in which shapes are cut.",
    "pass_order": "Choose when the cutter repeats each cut.",
    "interior_first": "Cut holes before the outside edge.",
    "delicate_media": "Change the cut order to help keep thin material in place.",
    "overcut_mm": "Overlap the start and end of a closed cut.",
    "light_passes": "How many of the passes go first at the light force and speed. "
                    "The rest use Force and Speed. Passes is still the total.",
    "light_force": "Force for the light first passes, to ease through a top film before full force.",
    "light_speed": "Speed for the light first passes.",
    "registration": "Use printed marks to line up the cut.",
    "auto_search": "Let the cutter find the first mark on its own.",
    "mark_inset_mm": "Distance from the paper edge to the marks.",
    "separate_insets": "Set the left, top, right and bottom insets one by one, as Studio's More settings does.",
    "mark_length_mm": "Length of the marks. Auto fits them around your cards.",
    "mark_thickness_mm": "Width of the printed mark lines.",
    "bleed_mm": "How far the artwork extends past each card edge.",
    "mat": "Choose the mat you loaded.",
    "end_position": "Choose where the cutter stops after the job.",
    "end_feed_mm": "How far to feed past the last cut.",
}

# Design's Page tab: the mark shape (with the registration marks), each control's help,
# by the same keys as PAGE_CONTROL_NAMES.
PAGE_HELP = {
    "mark_square_mm": "The top-left square's side. Card Maker prints 5 mm; StencilCraft prints 6 mm, which has "
                      "never been cut-tested with Cutline. No cutter command carries it.",
    "mark_anchor": "Which part of each L mark sits at the inset: its centre lines, as Card Maker prints them, or "
                   "its outer edge, as StencilCraft prints them at the page corners.",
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
    "kerf": "The strip of material this tool holder's blade removes. Cut outlines move half this far, outward "
            "on outlines and inward on holes, as StencilCraft does, so a part comes out at its drawn size. "
            "Blade's kerf uses the kerf saved for the blade in the holder; 0 cuts on the lines as drawn. "
            "Opening a StencilCraft document whose kerf applies to output sets this for both holders.",
    "blade_kerf": "The kerf this kind of blade cuts with, kept for every job. A tool holder holding the blade "
                  "uses it unless Kerf in Cut Settings says otherwise.",
    "kerf_join": "How a moved outline meets itself at a corner: Miter keeps the point, Round rounds it, "
                 "Bevel cuts it off.",
    "kerf_limit": "A miter longer than this many times the offset is bevelled.",
}

# The names those controls have in both frontends, which the help (PAGE_HELP, SETUP_STEPS)
# uses too.
PAGE_CONTROL_NAMES = {
    "mark_square_mm": "Square (mm)",
    "mark_anchor": "L marks at the inset",
}
# L mark placement, by regmarks.ANCHORS: centre lines (regmarks.CENTRE) or outer edge (regmarks.OUTER).
ANCHOR_LABELS = {"centre": "Centre lines", "outer": "Outer edge"}
KERF_JOIN_LABELS = {"miter": "Miter", "round": "Round", "bevel": "Bevel"}

# The Tool Path view of the sheet preview: the same words in both frontends.
TOOL_PATH_HELP = {
    "view": "Show the cut as the cutter is told to make it: each cut in order, and the travel between cuts. "
            "Play it, or drag to any point. Line Segment Overcut is made by the cutter itself, so the job holds "
            "no move for it: its start and end extensions are drawn as Cutline reads the setting, at each corner that "
            "turns 30° or more, and the corner is ringed so it shows at any zoom. Neither is measured on a cutter.",
    "play": "Play the cut from the scrubber's position. At the end, Play starts over. "
            "The tool marker is a crosshair while the blade is down and a triangle while the tool is lifted.",
    "position": "Drag to any point in the cut.",
    "speed": "How fast the cut plays back. It is a viewing speed: the same for every move, and not the cutter's.",
    "color": "What the colors of the cuts show: their order, which pass each is, or the tool and settings. "
             "Click a path's eye in the key on the sheet to hide it or show it again.",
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
