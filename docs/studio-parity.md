# Silhouette Studio parity

How Cutline compares with Silhouette Studio 5.0.556.1 and the Silhouette Studio
5.0 User's Manual (`SS-UM-101`, 1st edition, 2024-12-01), feature by feature,
as of 2026-12-06. Rows the manual does not describe, such as text warp,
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

**Parity: 74.5%** (60 ✅, 26 🟡, 12 ❌ across 98 features; 3 ➖ not counted; ✅ counts 1, 🟡 counts ½).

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
collapsible section headings inside. Paper and mat grids have separate toggles. Both
frontends support custom object names, locking, collapsible group rows, visibility,
and drag reordering in the undo history, persisted in version 7 template projects.
Both offer a nine-point transform origin, Shift/Alt drawing constraints, and the
Knife, Eraser, and Eyedropper tools.

## Workspace and preferences

| Silhouette Studio | Cutline | |
|---|---|---|
| Home screen and Starter / Guide mode | File → New and a blank Design open a New Document dialog in the Craft style: preset cards for Recent sizes, Cut Mats, Paper and Card (sheets and Cutline's card layouts) and Print and Cut, with name, size, units, orientation and mat beside them; Setup Guide and Dial In a Material exist; no Home screen, Starter mode, or step-by-step Send Guide mode | 🟡 |
| Multiple document tabs | One project per window; the dock's panels are tabs (Properties, Layers, Send, Page Setup, Transform, …); Send is one of them, its preview laid over the design, so nothing moves between designing and sending | ❌ |
| Merge file, Open Recent, and Save Selection | File → Import… merges SVG, DXF, `.studio3`, `.stencilcraft`, PDF, Ai, EPS, or an image onto the page; File → Open Recent lists the last 10 designs opened or saved; Save Selection writes the selected objects to a new design | ✅ |
| Drag-and-drop files onto the canvas | Both Design canvases take dropped files: SVG, DXF, Studio3, and StencilCraft are imported, images are placed, and a design project dropped on its own opens | ✅ |
| Reveal Cutting Mat transparency and Rotate View | Both have a Reveal cutting mat slider in Page Setup and separate paper and mat grid toggles; no Rotate View | 🟡 |
| Preferences (units, defaults, theme, language) | Edit → Preferences… (Ctrl+K) in both frontends sets the theme (Dark, the default, Light, or System), the text size (Small, Default, Large or Larger: 0.83× to 1.33× the theme's text, as in the Craft apps), Design's display units (mm / in), and the colorblind preview palette, kept in step with View → Units and the Send tab's preview Options; no default style overrides or localization | 🟡 |

## Design: drawing and editing

Coverage in these two sections refers to both Qt and GTK unless a row
specifies a frontend. A capability with missing controls or behaviors in
either frontend is partial.

| Silhouette Studio | Cutline | |
|---|---|---|
| Select, move, scale and rotate | Both move, scale from a corner, stretch from a side, rotate, and drag a rounded rectangle's red radius point, all from the Select tool's handles | ✅ |
| Point editing | Both support keyboard and pointer node edits, Bézier handles, node commands, and joining open ends. Compound paths' vertices drag in place; inserting, deleting, or curving their points needs Release Compound Path first | 🟡 |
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
| Pan and zoom | Both have Hand and Zoom tools, fit-to-selection, and temporary Space-drag panning | ✅ |
| Undo, redo, cut, copy, paste, paste in front, duplicate | Both | ✅ |
| Select All and Select Same | Both, Select Same by line or fill colour | ✅ |
| Basic shapes library (hearts, stars, arrows…) | Object → Basic Shapes in both places a triangle, right triangle, diamond, pentagon, hexagon, octagon, star, heart, arrow, double arrow, or cross as an editable path; Add Shape places the drawing tools' shapes | ✅ |
| Line styles and perforated cuts (dashed/dotted, caps, print lines) | Both show solid, dashed, and dotted strokes and widths on canvas; cuts are always continuous with no dashed perforation or Print Lines toggle | 🟡 |

## Design: panels

| Silhouette Studio | Cutline | |
|---|---|---|
| Page Setup: size, mat, registration marks | Page Setup is a tab of the dock in both frontends, reached from File → Page Setup… (Ctrl+F1) and the toolbar's Page Setup button; a blank design opens New Document, which sets up the same page; a Rotate objects with page tick box turns the design when the orientation differs from the one Page Setup opened with, ticked before or after the change (unticking turns it back) | ✅ |
| Transform: move, rotate, scale, shear, mirror | Both edit numeric selection bounds, flips, and 9-point transform origin, and have Move By, Rotate By, Scale, Shear, and a draggable Center of Rotation (O) | ✅ |
| Align and distribute | Arrange section of Properties (Qt) and Align and Space in Transform (GTK) | ✅ |
| Arrange (front and back) | Object → Arrange | ✅ |
| Group and ungroup | Both | ✅ |
| Replicate | Both have rows and columns, Studio's presets (duplicate, mirror, row/column of 3 or 4, rotated copies), Fill Page, copies in a direction, and copies along a path | ✅ |
| Modify: weld, subtract, intersect, divide, crop | Both expose path operations, including Subtract All and Detach Lines | ✅ |
| Compound paths | Make and release compound paths | ✅ |
| Offset and internal offset | Both have Apply Offset and Internal Offset with Corner or Round joins; open lines in a mixed selection are skipped | ✅ |
| Trace: threshold, high pass, outer edge, detach | Both have Effect → Trace…: threshold, high pass, smoothing, a dragged trace area, the yellow preview, Trace, Trace Outer Edge, Trace and Detach, and Trace and Bleed | ✅ |
| Nesting (Designer / Business) | Both nest to the cut area or a selected border with padding and None, 180° (Studio's Maintain Grain), 90°, or 45° rotations; groups and texts stay whole (Maintain Groups, Whole Words); no non-destructive Media Layout preview or Interlock Shapes | 🟡 |
| Text Style: fonts, size, bold, italic, underline, spacing, justification | Both set font, size, bold, italic, alignment, character and line spacing, and box width (Qt in the Text section of Properties, GTK in the text dialog); no underline, mixed inline styles, or draggable wrap box | 🟡 |
| Text on a path | Both have Text to Path (offset and start) and Release Path; Qt also adjusts offset and start live in Text Style | ✅ |
| Text warp | — | ❌ |
| Line and fill colour | Cut and Fill in Properties; fills print on the Print & Cut sheet with placed images, in stacking order | ✅ |
| Pattern and gradient fills | Cut and Fill in both: a linear gradient from the fill colour to an end colour at an angle, or a pattern tiled from an image at a chosen width; shown on the canvas and printed on the Print & Cut sheet | ✅ |
| Shadow: offset, colour, transparency (Designer edition) | Cut and Fill in both: X and Y offset, colour, and opacity; shown under filled shapes and images and printed on the Print & Cut sheet; never cut | ✅ |
| Grid and snap | Both have square and isometric grids with divisions and color, rulers, crosshairs, guides dragged from the rulers (and back to remove), grid snapping, and smart snapping | ✅ |
| Layers | Objects supports custom names, locking, visibility, collapsible groups, drag reordering, and context menus. Both Designs' Layers panels nest objects in their layers as Illustrator's does: every object is in a layer (Layer 1 from the start), objects drag between layers and layers drag to reorder, a double-click opens Layer Options, and deleting a layer deletes its objects. No sublayers. | 🟡 |
| Image effects (brightness, colour) | The Image section of Properties in both: brightness, contrast, saturation, and hue on a placed image, kept as settings (the original is untouched), shown on the canvas and printed; tracing reads the original | ✅ |
| Sketch fills and edges | — | ❌ |
| Rhinestones (single, multi-pattern, custom library, counts) | — | ❌ |
| Stipple (edge, fill patterns, Stipple Trace, Stipple Tool) | — | ❌ |
| Emboss, Score & Emboss, and Print & Emboss | — | ❌ |
| Specialty tools (Power Engraver, Heat Pen, Leather Punch / Knife) | — | ❌ |

## Files

| Silhouette Studio | Cutline | |
|---|---|---|
| Open `.studio3` | Paths, compound paths, curves and page size; not registration, colours, images or effects | 🟡 |
| Save `.studio3` | Complete documents: any shapes, curves, compound paths, page size, 12×12 or 12×24 mat; line colour, width and fill per shape; cut on/off per line colour (Send's "Cut by Line Color" table); Studio 5.0.414 opens and re-saves them and keeps the cut settings. No layers or material settings yet (a `.2mf` carries the material alongside) | 🟡 |
| Import SVG (Designer edition) | SVG import with Inkscape layers and marks in Send. Both Design frontends let you pick an Inkscape page to open or import. | ✅ |
| Import DXF | DXF import | ✅ |
| Export DXF | DXF export with true arcs (Studio opens it 2.84% too large) | ✅ |
| Import PDF (Designer edition) | Design opens, imports, or takes a dropped PDF page as vectors at true size (text as outlines, a page picker for several pages, through Poppler); a printed PDF opened in Send is checked for its registration marks | ✅ |
| Import GSD / GST (ROBO Master) | — | ❌ |
| Import Ai, EPS, and CDR (Business edition) | Ai files saved with PDF compatibility (Illustrator's default) and EPS files (through Ghostscript) import into Design and Send; no CDR | 🟡 |
| Import embroidery files — PES, DST, EXP, JEF, XXX (Designer Plus) | — | ❌ |
| Place an image (PNG, JPG, BMP, TIFF, GIF, WMF) | Place Image and drag-and-drop take PNG, JPEG, WebP, BMP, TIFF, and still GIF; no WMF, which Pillow reads only on Windows | 🟡 |
| PixScan (file, scanner, multi-pass stitch, camera calibration) | Single-photo file import in both frontends (synthetic photos tested); no scanner import, multi-pass stitching, or camera calibration profiles | 🟡 |
| Offline design library (folders, tags, search, backup) | File → Library in both: search by name, category, and tag, filter by category, Insert or Open, save the selection with tags, a Recycle Bin, and Back Up / Restore Backup archives; `cutline library` on the command line; no thumbnails | ✅ |
| Silhouette Design Store and Cloud sync | Proprietary account services with no public interface; the offline library covers local designs | ➖ |
| Send to Silhouette 3D | Proprietary companion app | ➖ |

## Print & Cut

| Silhouette Studio | Cutline | |
|---|---|---|
| Registration marks: pattern, length, thickness, inset | Studio's three- and four-mark patterns with Card Maker's geometry; inset, arm length, and thickness in Page Setup, with arm length searched for a clear fit; Separate insets sets left, top, right and bottom like Studio's More settings, in Page Setup, Send's Registration Marks and `cutline cut --mark-insets`. The values Card Maker uses are cut-tested; the wider ones added on 2026-12-10 for StencilCraft's sheet (inset from 0 mm, lines to 1.5 mm, a 6 mm square, L marks placed by their outer edge) are partial, never cut-tested, and warn (see Only in Cutline), so the row is partial | 🟡 |
| Scan the marks on the cutter | Studio's captured sequence; found the marks from Linux | ✅ |
| Print from Studio | Export a printable SVG or a matched Print & Cut ZIP; no direct printing | 🟡 |
| Print bleed and print border | Both have Trace and Bleed, print margin and border; Qt shows trace prerequisites before export | ✅ |
| Calibration and Distance Adjustment | Studio's commands, read on connect and after every write; calibration PDF/SVG, squares, distance lines/map, live `%` readout; the offset in incremental or exact-total mode, the distances as exact readings with a separate adjusted measurement that is added; both cuts end with Return to Origin (stream-verified only); X offset direction confirmed on paper, Y offset and distance lines not yet tested on paper | 🟡 |

## Send

| Silhouette Studio | Cutline | |
|---|---|---|
| Material list | Studio's own table, bundled, or imported from an installation | ✅ |
| Custom materials | Save, update and delete presets | ✅ |
| Material settings kept with the document | A `.2mf` carries a Studio3 or StencilCraft design with its material and cut settings: File → Save Design and Material as .2mf… in both frontends, or `cutline pack`; opening it adds the material without changing saved ones and selects it, and `cutline cut --from` uses it. A design from Design carries its layers, each with its material, holder, cut order and overrides, and opens sending by layer; line- and fill-colour groups still carry one material; no physical cut from one yet | 🟡 |
| Force, speed, passes, blade depth | All, used on real cuts | ✅ |
| Cut style per object: Cut, Cut Edge, Perforate Edge, No Cut | Cut, Score, None (removing all cut paths blocks Send handoff); no automatic Cut Edge outer-contour suppression or Perforate Edge | 🟡 |
| Send by line colour, fill colour, or layer (order, auto-weld, pauses) | Send by line or fill colour; layers from SVG and CLI; per-group order and holder; a design's layers carry their material, holder, cut order and force/speed/depth/passes overrides into Send, and a hidden or no-cut layer sends nothing (saved in the project; set in either Design's Layers list); no per-group auto-weld or scheduled tool-change pauses | 🟡 |
| Two tool holders | Tool Holder 1 and 2 per object, used on registered cuts | ✅ |
| Blade type (AutoBlade, ratchet, deep-cut, Kraft, Rotary) | Per-holder picker that follows the connected cutter; only the AutoBlade has cut, and Kraft or Rotary in holder 2 is unconfirmed | 🟡 |
| Cutting mat size and cutting without a mat | Every Cameo and Portrait mat plus No cutting mat, from inkscape-silhouette's mat commands; no-mat cutting not yet tried on a cutter | 🟡 |
| Tool detection | Reads both holders, over USB and Bluetooth | ✅ |
| Line segment overcut | Line Segment Overcut; the Tool Path view draws its extensions and rings each corner, from the setting, where Cutline reads the cutter to make them (not measured on a cutter) | 🟡 |
| Track Enhancing | Track Enhancing, tested on a Cameo 4 | ✅ |
| Cut order and interior first | Path order, pass order, interior first, delicate media | ✅ |
| Intelligent Path Technology (anti-shift sequencing) | Delicate Media Path, interior contours first, and minimize roller movement; no Studio IPT sequencing | 🟡 |
| Weed lines and border (Business edition) | Weed Lines and Weed Border | ✅ |
| Test cut | Corner Test Cut, Test-Cut Matrix, Dial In a Material | ✅ |
| Pause and cancel | Pause Cut and Cancel Cut, tested on a Cameo 4 | ✅ |
| Feed and end position | Feed Options and end position | ✅ |
| Sketch pen and pen styles | The pen as a tool; no sketch fills | 🟡 |

## The cutter

| Silhouette Studio | Cutline | |
|---|---|---|
| Connect over USB | PyUSB or the kernel's printer driver | ✅ |
| Connect over Bluetooth | Bluetooth Classic, link held open as in Studio | ✅ |
| Find and pair a new cutter | Scan for Cutters shows available devices; pairs on Linux, system settings elsewhere | ✅ |
| Cutter status and firmware version | Check Status verifies a Bluetooth selection while layout editing stays available | ✅ |
| Cut over USB | Registered Print & Cut sheets cut; placement slightly off-centre | ✅ |
| Cut over Bluetooth | Tested on a Cameo 4 | ✅ |
| Firmware updates | Out of scope: the update protocol is undocumented and a bad write could brick the cutter; use Studio | ➖ |
| Several cutters at once and machine naming (Business edition) | One at a time; no custom machine names | ❌ |
| Media Layout View and Matrix Copy (Business edition) | — | ❌ |
| Tiling a large design (Business edition) | — | ❌ |
| Other cutters (Portrait, Curio) | Portrait 1–4 and every Cameo are known; only a Cameo 4 has been tried; no Curio | 🟡 |
| Windows and macOS | Linux; a Windows installer (unsigned); no macOS package | 🟡 |
| Help | Setup Guide and Troubleshoot a Cut | ✅ |

## Only in Cutline

Not counted above, since Studio has no equivalent:

- Every job is decoded and measured before it is sent, and refused if a
  check fails.
- Silhouette Card Maker's layouts reproduced exactly, with cards near a mark
  flagged for masking.
- A printed PDF's marks are measured against the template before cutting.
- Dial In a Material: repeat a pass on the same spot, compare two settings,
  and keep what worked.
- Help → Troubleshoot a Cut, linked to the controls each fix needs.
- A command line for every action, including a dry run that needs no cutter.
- StencilCraft documents (`.stencilcraft`) open, import and drop in Design,
  open in Send, and save from Design and `cutline export`, with their board
  size, curves, layers, placed images, text and kerf; a `.2mf` can carry one
  ([details](stencilcraft-format.md)). Kerf is a cut setting in Send, per blade
  with an override per tool holder (2026-12-10).
- StencilCraft's print-and-cut marks (2026-12-10): a document set up for print
  and cut opens on StencilCraft's printed sheet with its marks in Page Setup,
  and Send registers against them. Partial: never cut-tested; checked only by
  decoding the stream and comparing with StencilCraft's own output.
- Two windows, Qt and GTK, over one engine.
