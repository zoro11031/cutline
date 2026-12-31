# Silhouette Studio parity

How Cutline compares with Silhouette Studio 5.0.556.1 and the Silhouette Studio
5.0 User's Manual (`SS-UM-101`, 1st edition, 2024-12-01), feature by feature,
as of 2026-12-10. Rows the manual does not describe, such as text warp,
firmware updates, and cutting without a mat, come from Studio itself.

| Mark | Meaning |
|---|---|
| ✅ | Works: in Cutline and checked, by the tests or on a Cameo 4. |
| 🟡 | Partial: there with gaps, or uses an unconfirmed cutter command. |
| ❌ | Missing. |
| ➖ | Not applicable: out of scope, and left out of the score. |

Cutline has cut several registered Print & Cut sheets on a Cameo 4 over USB
(see [Status](status.md)). Options that drive the cutter through already
verified commands (such as path ordering, weed paths, test cuts, action
filtering, and end position) count as working; options whose protocol
commands are not yet confirmed on hardware stay partial.

**Parity: 83.0%** (68 ✅, 30 🟡, 2 ❌ across 100 features; 3 ➖ not counted; ✅ counts 1, 🟡 counts ½).

## Design walkthrough

The 2026-11-25 Qt and GTK walkthrough used simulated cutters. It covered
keyboard import, numeric edits, save and reopen, sticker tracing and export,
and mixed Cut and Score paths in Send. The keyboard flows saved identical
projects. The mouse flows covered drawing, moving a node, pan, and zoom.
Compact, wide, light, dark, and larger-text captures included 720 × 520.

Both frontends can now select and nudge individual points from the keyboard.
With one outline selected, choose Point Edit, press [ or ] to select a
point, and use the arrow keys to move it. Both frontends also let you drag
nodes and Bézier handles and add a point on the outline. The GTK
Point Actions menu and node context menu now use the same commands as Qt.
Dragging open ends together closes the path in either frontend. Measure is
available in both toolboxes. GTK groups it with Hand and Zoom and shows the
length, angle, and Scale to Length action in the contextual toolbar.
Studio3 export still needs complete files checked in Studio.

Document actions and tool options share a row when they fit and wrap at compact widths.
The canvas sits between the drawing rail and the right dock, laid out as the Craft
apps' is: Properties | Layers as tabs on top, and under them a second tab strip with
Page Setup, Transform, Replicate and the other panels, one tab each, with
section headings inside that fold their section away. Paper and mat grids have separate toggles. Both
frontends support custom object names, locking, collapsible group rows, visibility,
and drag reordering in the undo history, persisted in version 7 template projects.
Both offer a nine-point transform origin, Shift/Alt drawing constraints, and the
Knife, Eraser, and Eyedropper tools.

## Workspace and preferences

| Silhouette Studio | Cutline | |
|---|---|---|
| Home screen and Starter / Guide mode | File → New and a blank Design open a New Document dialog in the Craft style: preset cards for Recent sizes, Cut Mats, Paper and Card (sheets and Cutline's card layouts) and Print and Cut, with name, size, units, orientation and mat beside them; Setup Guide and Dial In a Material exist; no Home screen, Starter mode, or step-by-step Send Guide mode | 🟡 |
| Multiple document tabs | Both windows open each design in a tab with its own undo history, selection, view, and unsaved changes; copied objects keep their layer settings in another tab; Send cuts the design in the open tab | ✅ |
| Merge file, Open Recent, and Save Selection | File → Import… merges SVG, DXF, GSD, `.studio3`, `.stencilcraft`, PDF, Ai, EPS, embroidery, or an image onto the page; File → Open Recent lists the last 10 designs opened or saved; Save Selection writes the selected objects to a new design | ✅ |
| Drag-and-drop files onto the canvas | Both Design canvases take dropped files: SVG, DXF, GSD, Studio3, StencilCraft, and embroidery files are imported, images are placed, and a design project dropped on its own opens | ✅ |
| Reveal Cutting Mat transparency and Rotate View | Both have a Reveal cutting mat slider in Page Setup and separate paper and mat grid toggles; no Rotate View | 🟡 |
| Preferences (units, defaults, theme, language) | Edit → Preferences… (Ctrl+K) in both frontends sets the theme (Dark, the default, Light, or System), the text size (Small, Default, Large or Larger: 0.83× to 1.33× the theme's text, as in the Craft apps), Design's display units (mm / in), and the colorblind preview palette, kept in step with View → Units and the Send tab's preview Options; no default style overrides or localization | 🟡 |

## Design: drawing and editing

Coverage in these two sections refers to both Qt and GTK unless a row
specifies a frontend. A capability with missing controls or behaviors in
either frontend is partial.

| Silhouette Studio | Cutline | |
|---|---|---|
| Select, move, scale and rotate | Both move, scale from a corner, stretch from a side, rotate, and drag a rounded rectangle's red radius point, all from the Select tool's handles | ✅ |
| Point editing | Both support keyboard and pointer node edits, Bézier handles, node commands, and joining open ends, on single and compound paths. Break Path needs Release Compound Path first, since a compound path's outlines stay closed | ✅ |
| Line | Both draw lines with Shift 45° angle constraints | ✅ |
| Rectangle and rounded rectangle | Both draw rectangles and rounded rectangles with Shift and Alt modifiers | ✅ |
| Ellipse | Both draw ellipses with Shift circle and Alt center modifiers | ✅ |
| Regular polygon | Both have Regular Polygon with a side count and Shift and Alt modifiers | ✅ |
| Polygon | Both place polygon vertices with Shift constraints and can finish open | ✅ |
| Curve | Both draw editable smooth curves through clicked points | ✅ |
| Arc | Both draw editable arcs from a drag | ✅ |
| Freehand and smooth freehand | Both have freehand and smooth freehand and close strokes ending near the start | ✅ |
| Knife | Both split closed shapes along a dragged line | ✅ |
| Eraser | Both erase along a sized brush stroke | ✅ |
| Eyedropper | Both copy cut action, line, and fill from another object | ✅ |
| Measure | Both measure and scale to a known length | ✅ |
| Pan and zoom | Both have Hand and Zoom tools, a zoom slider, fit-to-selection, and temporary Space-drag panning | ✅ |
| Undo, redo, cut, copy, paste, paste in front, duplicate | Both | ✅ |
| Select All and Select Same | Both, Select Same by line or fill color | ✅ |
| Basic shapes library (hearts, stars, arrows…) | Object → Basic Shapes in both places a triangle, right triangle, diamond, pentagon, hexagon, octagon, star, heart, arrow, double arrow, or cross as an editable path; Add Shape places the drawing tools' shapes | ✅ |
| Line styles and perforated cuts (dashed/dotted, caps, print lines) | Both have Studio's five dashed styles (1, 2.5 and 5 mm dashes, 3 mm with 1 mm gaps, and dash dot), drawn and cut as separate dashes with Studio's lengths (perforations cut on a Cameo 4, 2026-12-10); Corner and Rounded corners; Flat, Square and Rounded ends; Print line puts the line on the Print & Cut sheet at its width and color. A line always prints in front of its fill; Studio can also put it behind | ✅ |

## Design: panels

| Silhouette Studio | Cutline | |
|---|---|---|
| Page Setup: size, mat, registration marks | Page Setup is a tab of the dock in both frontends, reached from File → Page Setup… (Ctrl+F1); a blank design opens New Document, which sets up the same page; a Rotate objects with page tick box turns the design when the orientation differs from the one Page Setup opened with, ticked before or after the change (unticking turns it back) | ✅ |
| Transform: move, rotate, scale, shear, mirror | Both edit numeric selection bounds, flips, and 9-point transform origin, and have Move By, Rotate By, Scale, Shear, and a draggable Center of Rotation (O) | ✅ |
| Align and distribute | Arrange section of Properties, to the selection or to the page | ✅ |
| Arrange (front and back) | Object → Arrange | ✅ |
| Group and ungroup | Both | ✅ |
| Replicate | Both have rows and columns, Studio's presets (duplicate, mirror, row/column of 3 or 4, rotated copies), Fill Page, copies in a direction, and copies along a path; both show one method at a time and draw the copies dashed before they are made | ✅ |
| Modify: weld, subtract, intersect, divide, crop | Both expose path operations, including Subtract All and Detach Lines; Weld, Subtract and Intersect join the tool options bar while two or more shapes are selected | ✅ |
| Compound paths | Make and release compound paths | ✅ |
| Offset and internal offset | Both have Apply Offset and Internal Offset with Corner or Round joins; open lines in a mixed selection are skipped; both draw the offset dashed before it is applied | ✅ |
| Trace: threshold, high pass, outer edge, detach | Both have Effect → Trace…: threshold, high pass, smoothing, a dragged trace area, the yellow preview, Trace, Trace Outer Edge, Trace and Detach, and Trace and Bleed | ✅ |
| Nesting (Designer / Business) | Both nest to the cut area or a selected border with padding and None, 180° (Studio's Maintain Grain), 90°, or 45° rotations; groups and texts stay whole (Maintain Groups, Whole Words); Interlock Shapes fits small shapes into the gaps and holes of larger ones; unselected shapes that will be cut are kept clear of, and what does not fit goes beside the page; both draw the nested positions dashed before Nest is applied, and Nest Job in Send nests only the job and leaves the design as drawn. How tightly shapes pack was not compared with Studio | ✅ |
| Text Style: fonts, size, bold, italic, underline, spacing, justification | Both set font, size, bold, italic, underline, alignment, character and line spacing, and box width (Qt in the Text section of Properties, GTK in Properties and the text dialog); an underline is joined to the letters it crosses and follows Text to Path; font, size, bold, italic and underline can differ within one text; a handle beside the selected text drags the box width where lines wrap | ✅ |
| Text on a path | Both have Text to Path (offset and start) and Release Path; Qt also adjusts offset and start live in Text Style | ✅ |
| Text warp | Both warp the selected text and shapes together with Effect → Warp…: Arc, Arch, Dome, Bowl, Bulge, Wave, Rise, or Taper by an amount from -100 to 100%, drawn dashed before it is applied; warped text becomes a path and cannot be retyped; no draggable warp grid or cone warp for tumblers | 🟡 |
| Line and fill color | Cut and Fill in Properties; fills print on the Print & Cut sheet with placed images, in stacking order | ✅ |
| Pattern and gradient fills | Cut and Fill in both: a linear gradient from the fill color to an end color at an angle, or a pattern tiled from an image at a chosen width; shown on the canvas and printed on the Print & Cut sheet | ✅ |
| Shadow: offset, color, transparency (Designer edition) | Cut and Fill in both: X and Y offset, color, and opacity; shown under filled shapes and images and printed on the Print & Cut sheet; never cut | ✅ |
| Grid and snap | Both have square and isometric grids with divisions and color, rulers, crosshairs, guides dragged from the rulers (and back to remove), grid snapping, and smart snapping | ✅ |
| Layers | Objects supports custom names, locking, visibility, collapsible groups, drag reordering, and context menus. Both Designs' Layers panels nest objects in their layers as Illustrator's does: every object is in a layer (Layer 1 from the start), objects drag between layers and layers drag to reorder, a double-click opens Layer Options, and deleting a layer deletes its objects. Properties has a Layer picker, and a hidden or locked layer takes no new, moved or dropped objects. No sublayers. | 🟡 |
| Image effects (brightness, color) | The Image section of Properties in both: brightness, contrast, saturation, and hue on a placed image, kept as settings (the original is untouched), shown on the canvas and printed; tracing reads the original | ✅ |
| Sketch fills and edges | Sketch fill in Cut and Fill in both: lines, crosshatch, dashes, waves, or zigzag at a chosen spacing and angle, or concentric outlines or a spiral, with or without the outline, shown on the canvas and sent with the object's action, layer, and tool holder; Sketch edge replaces the outline with 1 to 10 hand-drawn strokes; Detach Lines gives the lines and the outline or edge an object each. Checked by decoding the stream, not yet drawn on a cutter | 🟡 |
| Rhinestones (single, multi-pattern, custom library, counts) | Effect → Rhinestones… in both: stones from SS6 to SS48 along an edge, in straight rows, or in rows that follow the outline, with an adjustable hole and spacing, drawn dashed before they are added; a repeating pattern of up to 12 stones, single stones placed or removed by clicking, and a saved library of your own stones; a second size fills around the first, and the panel counts the stones of each size. Checked by decoding the stream, not yet cut | 🟡 |
| Stipple (edge, fill patterns, Stipple Trace, Stipple Tool) | Stipple in Cut and Fill's Sketch fill in both: scattered, staggered, or grid dots at a chosen density and size, with or without the outline, sent as small circles with the object's action, layer, and tool holder. Sketch edge has even or scattered dots along the outline. Checked by decoding the stream, not yet drawn on a cutter; no Stipple Trace or Stipple Tool | 🟡 |
| Emboss, Score & Emboss, and Print & Emboss | Effect → Emboss… in both: the outline alone or filled with lines, crosshatch, concentric outlines, or a spiral at a chosen spacing; the edge can be scored first with the blade in holder 1, then pressed from 1 to 10 times inside it with a 1 or 3 mm tip in holder 2; Mirror when sent flips the design to emboss from the back. Checked by decoding the stream, not yet pressed on a cutter; no Print & Emboss, because how Studio scans marks on a sheet that is turned over is not known, and no material settings for an embossing tool | 🟡 |
| Specialty tools (Power Engraver, Heat Pen, Leather Punch / Knife) | — | ❌ |

## Files

| Silhouette Studio | Cutline | |
|---|---|---|
| Open `.studio3` | Paths, compound paths, curves, page size, line and fill colors, registration marks (inset per side, length, thickness; Send registers with them and Design's Page Setup takes them), and placed images (opened in Design as placed images, turned and flipped as saved); Inverted marks, slanted images, text as text and effects are not read | 🟡 |
| Save `.studio3` | Design's Export Studio3 File… and `cutline export-studio3`: shapes with their curves, compound paths, page size, 12×12 or 12×24 mat; line color, width and fill; cut on/off per line color (Send's "Cut by Line Color" table); registration marks in the three-mark pattern, with an inset per side, arm length and thickness, written where Studio 5.0.556.1 saves them. The writer's files open and re-save in Studio 5.0.414; an exported design has not been opened there yet, and no written marks have been read by Studio. Score lines are saved with cutting off in a line color of their own, for a scoring action to be picked in Studio's Send (not opened in Studio yet). Placed images go with their position, turn, flips and effects, byte for byte as Studio's own records, but Studio has not opened one yet. A stored Score action, the four-mark pattern, text as text, shadows, pattern and gradient fills, and layers are not written | 🟡 |
| Import SVG (Designer edition) | SVG import with Inkscape layers and marks in Send. Both Design frontends let you pick an Inkscape page to open or import. | ✅ |
| Import DXF | DXF import | ✅ |
| Export DXF | DXF export with true arcs (Studio opens it 2.84% too large) | ✅ |
| Import PDF (Designer edition) | Design opens, imports, or takes a dropped PDF page as vectors at true size (text as outlines, a page picker for several pages, through Poppler); a printed PDF opened in Send is checked for its registration marks | ✅ |
| Import GSD / GST (ROBO Master) | GSD files import into Design and Send at true size: lines, polylines, curves, arcs, rectangles, rounded rectangles, and line colors, with touching segments joined into outlines. Text is left out and reported; registration marks, dash patterns, and fills are not read. No GST, for want of a sample file. Nothing imported from a GSD file has been cut yet | 🟡 |
| Import Ai, EPS, and CDR (Business edition) | Ai files saved with PDF compatibility (Illustrator's default) and EPS files (through Ghostscript) import into Design and Send; no CDR | 🟡 |
| Import embroidery files (PES, DST, EXP, JEF, XXX; Designer Plus) | All five open in Send and open, import, or drop into Design at true size: a line for each run of stitches and a layer for each thread, in the thread colors that PES, JEF, and XXX store. Checked against files written by the pystitch library, not yet with one from a digitizing program or beside Studio | 🟡 |
| Place an image (PNG, JPG, BMP, TIFF, GIF, WMF) | Place Image and drag-and-drop take PNG, JPEG, WebP, BMP, TIFF, and still GIF; no WMF, which Pillow reads only on Windows | 🟡 |
| PixScan (file, scanner, multi-pass stitch, camera calibration) | Single-photo file import in both frontends (synthetic photos tested); no scanner import, multi-pass stitching, or camera calibration profiles | 🟡 |
| Offline design library (folders, tags, search, backup) | File → Library in both: search by name, category, and tag, filter by category, Insert or Open, save the selection with tags, a Recycle Bin, and Back Up / Restore Backup archives; `cutline library` on the command line; no thumbnails | ✅ |
| Silhouette Design Store and Cloud sync | Proprietary account services with no public interface; the offline library covers local designs | ➖ |
| Send to Silhouette 3D | Proprietary companion app | ➖ |

## Print & Cut

| Silhouette Studio | Cutline | |
|---|---|---|
| Registration marks: pattern, length, thickness, inset | Studio's three- and four-mark patterns with Card Maker's geometry; inset, arm length, and thickness in Page Setup, with arm length searched for a clear fit. The values Card Maker uses are cut-tested; the wider mark values StencilCraft's sheet needs are under Only in Cutline | ✅ |
| Separate registration-mark insets (More settings) | Left, top, right and bottom insets in Page Setup, Send's Registration Marks, Print & Cut bundles and `cutline cut --mark-insets`; the marks and the verifier follow each side, but no sheet with separate insets has been scanned or cut | 🟡 |
| Scan the marks on the cutter | Studio's captured sequence; found the marks from Linux | ✅ |
| Print from Studio | Export a printable SVG or a matched Print & Cut ZIP; no direct printing | 🟡 |
| Print bleed and print border | Both have Trace and Bleed, print margin and border; Qt shows trace prerequisites before export | ✅ |
| Calibration and Distance Adjustment | Studio's commands, read on connect and after every write; calibration PDF/SVG, squares, distance lines/map, live `%` readout; the offset in incremental or exact-total mode, the distances as exact readings with a separate adjusted measurement that is added; both cuts end with Return to Origin (stream-verified only); X offset direction confirmed on paper, Y offset and distance lines not yet tested on paper | 🟡 |

## Send

| Silhouette Studio | Cutline | |
|---|---|---|
| Material list | Studio's own table, bundled, or imported from an installation | ✅ |
| Custom materials | Save, update and delete presets; File → Export Presets… and Import Presets… (or `cutline presets --export` and `--import`) move chosen presets between machines | ✅ |
| Material settings kept with the document | A `.2mf` carries the design (a Studio3 or StencilCraft document, a Cutline design with its layers, or a Studio3 document and a Cutline design together) with every material it cuts with and the cutter they were saved for: File → Save Design and Material as .2mf… in both frontends, or `cutline pack`. Opening it, in Send or in Design, adds the materials without changing saved ones; Both desktops and the CLI restore saved cut groups. A packaged Cutline project also supplies its page size, mat and registration settings. No physical cut from one yet | 🟡 |
| Force, speed, passes, blade depth | All used on real cuts. Staged Passes is a Cutline extra, not scored here | ✅ |
| Cut style per object: Cut, Cut Edge, Perforate Edge, No Cut | Cut, Score, and None per object; Cut Edge per layer in Layer Options (the outline of the layer's overlapping objects, holes kept, as Studio cuts it); perforation through the dashed line styles. Cut Edge and perforations cut on a Cameo 4, 2026-12-10 | ✅ |
| Send by line color, fill color, or layer (order, auto-weld, pauses) | Send by line or fill color; layers from SVG and CLI; per-group order and holder; a design's layers carry their material, holder, cut order and force/speed/depth/passes overrides into Send, and a hidden or no-cut layer sends nothing (saved in the project; set in either Design's Layers panel; a layer's Score lines send as their own group when it also has Cut lines); Pause after cutting per layer stops the job until Resume, sending nothing, as Studio does (cut on a Cameo 4, 2026-12-10); no per-group auto-weld or pause between tools | 🟡 |
| Two tool holders | Tool Holder 1 and 2 per object, used on registered cuts | ✅ |
| Blade type (AutoBlade, ratchet, deep-cut, Kraft, Rotary) | Per-holder picker that follows the connected cutter; only the AutoBlade has cut, and Kraft or Rotary in holder 2 is unconfirmed | 🟡 |
| Cutting mat size and cutting without a mat | Every Cameo and Portrait mat plus No cutting mat, from inkscape-silhouette's mat commands. For cuts without a scan, Sheet Preview shows Cut start offset and Minimum start height; Dial In skips unsuitable spots. No-mat cutting and the shifted cut window on older cutters still need hardware checks | 🟡 |
| Tool detection | Reads both holders, over USB and Bluetooth | ✅ |
| Line segment overcut | Line Segment Overcut in Cut Settings sends `FE1`, as Studio's checkbox was captured doing, and is off by default as in Studio; Point Overcut in Advanced Options sends Start and End Point Overcut as `FF`, which Studio always sends as `FF1,1`. What `FF` does on its own is unmeasured. The Tool Path view draws Point Overcut's start and end extensions and rings each corner, from the `FF` values; that drawing is Cutline's reading, not measured on a cutter | 🟡 |
| Software Overcut (Preferences, Advanced) | Software Overcut in Send's advanced options and `cutline cut --software-overcut`: 0.1 mm straight past the start and end of each closed contour, as captured from Studio; on by default, as in Studio (since 2026-12-10). A preset saved before the option existed gets a notice in the job warnings until it is saved again or the option is turned off. Cut on a Cameo 4, 2026-12-10 | ✅ |
| Track Enhancing | Track Enhancing, tested on a Cameo 4 | ✅ |
| Cut order and interior first | Path order, pass order, interior first, delicate media | ✅ |
| Intelligent Path Technology (anti-shift sequencing) | Delicate Media Path, interior contours first, and minimize roller movement; no Studio IPT sequencing | 🟡 |
| Weed lines and border (Business edition) | Weed Lines and Weed Border | ✅ |
| Test cut | Corner Test Cut, Test-Cut Matrix, Dial In a Material | ✅ |
| Pause and cancel | Pause Cut and Cancel Cut, tested on a Cameo 4 | ✅ |
| Feed and end position | After cutting (feed the sheet out by a distance, or return to start) in More Cut Options | ✅ |
| Sketch pen and pen styles | The pen as a tool; sketch fills and edges in Design; no pen styles | 🟡 |

## The cutter

| Silhouette Studio | Cutline | |
|---|---|---|
| Connect over USB | PyUSB or the kernel's printer driver | ✅ |
| Connect over Bluetooth | Bluetooth Classic, link held open as in Studio | ✅ |
| Find and pair a new cutter | Scan for Cutters shows available devices; pairs on Linux, system settings elsewhere | ✅ |
| Cutter status and firmware version | Status is read when a cutter is chosen, and Cutter → Check Status verifies a Bluetooth selection while layout editing stays available | ✅ |
| Cut over USB | Registered Print & Cut sheets cut; placement slightly off-center | ✅ |
| Cut over Bluetooth | Tested on a Cameo 4 | ✅ |
| Firmware updates | Out of scope: the update protocol is undocumented and a bad write could brick the cutter; use Studio | ➖ |
| Several cutters at once and machine naming (Business edition) | One at a time; no custom machine names | ❌ |
| Media Layout View and Matrix Copy (Business edition) | Matrix Copy in Send repeats the whole job in columns and rows with horizontal and vertical spacing, or fills the page inside an edge margin, with a preview and without registration marks, as in Studio; the design keeps one original. Nest Job in Send previews the job packed onto the sheet, without changing the design. A total number of copies spreads across as many mats as it needs, with a preview of each and a prompt to load the next before anything is sent. No Media Layout view beside the design; not yet tried on a cutter | 🟡 |
| Tiling a large design (Business edition) | File → Tile Design splits a design across sheets with overlap, a preview, and registration marks or plain cut files; not yet tried on a cutter | 🟡 |
| Other cutters (Portrait, Curio) | Portrait 1–4 and every Cameo are known; a Cameo 4 and a Cameo 3 have cut registered Print & Cut sheets over USB (the Cameo 3 by a user report, 2026-12-10); no Portrait tried yet; no Curio | 🟡 |
| Windows and macOS | Linux; a Windows installer for Windows 10 version 1903 or later (unsigned); no macOS package | 🟡 |
| Help | Setup Guide and Troubleshoot a Cut | ✅ |

## Only in Cutline

Not counted above, since Studio has no equivalent:

- Every job is decoded and measured before it is sent, and refused if a
  check fails.
- Silhouette Card Maker's layouts reproduced exactly, with cards near a mark
  flagged for masking.
- A printed PDF's marks are measured against the template before cutting.
- Tool Path plays the decoded stream back on the sheet: cut order, passes,
  tool settings, and the travel between cuts.
- Dial In a Material: repeat a pass on the same spot, compare two settings,
  and keep the sequence that worked.
- Staged Passes (partial): ordered stages (`Stage 1`, `Stage 2`, ...) with
  independent force, speed, and pass count, plus optional per-stage AutoBlade
  depth behind **Allow different blade depths (advanced)** (default off).
  Stream-verified; multi-stage sequences and per-stage depth changes are not
  yet hardware-verified.
- Help → Troubleshoot a Cut, linked to the controls each fix needs.
- A command line for every action, including a dry run that needs no cutter.
- StencilCraft documents (`.stencilcraft`) open, import and drop in Design,
  open in Send, and save from Design and `cutline export`, with their board
  size, curves, layers, placed images, text and kerf; a `.2mf` can carry one
  ([details](file-formats.md#stencilcraft-documents)). Non-default `strategy`,
  `fill`, and `raster` operation settings warn on load and round-trip intact.
  Compressed `.svgz` files import through the SVG importer. Offline helpers
  for wavy edges (`cutline/pattern_fill.py`) and for punch points and stencil
  bridge gaps (`cutline/stencil_bridges.py`) are
  implemented and tested, not yet wired into the desktop UI. Raster trace
  helpers (`despeckle_mask`, `low_pass_mask`, `extract_palette`, and
  `color_mask`) are in `cutline/sticker_trace.py`, and the Qt Send preview
  adds distinct half-unit and full-unit mat border ticks in
  `cutline/qt_canvas.py`. Kerf is a cut setting in Send, per blade with an
  override per tool holder (2026-12-10).
- StencilCraft's print-and-cut marks (2026-12-10): a document set up for print
  and cut opens on StencilCraft's printed sheet with its marks in Page Setup,
  and Send registers against them. Partial: never cut-tested; checked only by
  decoding the stream and comparing with StencilCraft's own output.
- Two windows, Qt and GTK, over one engine.
