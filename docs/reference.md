# Cutline reference

This page lists every menu, panel and setting in Cutline. To learn the common
tasks step by step, read the [manual](manual.md) first. Inside Cutline,
**Help → Glossary** explains each setting and has a search box.

The page describes the Qt window. The GTK window has the same controls under
the same names, arranged for GNOME.

## Contents

1. [The dock and menus](#1-the-dock-and-menus)
2. [Design](#2-design)
3. [Send](#3-send)
4. [Materials](#4-materials)
5. [The command line](#5-the-command-line)
6. [Files and folders](#6-files-and-folders)
7. [Debug reports](#7-debug-reports)

## 1. The dock and menus

The top of the right dock has three tabs: **Properties**, **Layers** and **Send**.

- **Properties** and **Layers** show the design canvas. Ctrl+Alt+D returns
  from Send to the last of these tabs you used.
- **Send** (Ctrl+F2) fills the dock with cut settings and shows the sheet
  preview over the canvas. Cutline opens on this tab.

To review your design before cutting, choose **Send** or **Review in Send**.
To edit a cut file opened in Send, choose **Edit in Design**.

The **Cutter** menu is available from any tab. Its commands open **Send**
first: Refresh Cutters, Check Status, Scan for Cutters, Dial In a Material…,
Corner Test Cut… and Calibrate Cutter….
None of these has a keyboard shortcut.

The **Help** menu has:

| Item | What it does |
|---|---|
| Setup Guide | Lists the steps of a first cut (what to cut, cutter, material, printed sheet, registration marks), shows which are done, and has a button for the next one. |
| Glossary | Lists settings by page and group, with definitions and a search box. |
| Troubleshoot a Cut… | Lists common cut problems with steps to fix each. See [When something goes wrong](manual.md#9-troubleshooting). |
| Save Debug Log… | Saves a report of recent USB, Bluetooth and send events. |
| Save Cutter Commands… | Saves the cutter commands for the current job. |
| USB Access… | Installs the Linux USB permission rule (Linux only). |
| Check for Updates… | Checks for and installs a new version (Windows only). |

### Preferences

Open **Edit → Preferences…** (Ctrl+K) from Design or Send. Changes are applied
and saved immediately:

![Preferences with theme, text size, units, and Colorblind mode](../screenshots/preferences.png)

- **Theme**: **Dark** at first. Choose **Light**, or **System** to follow the
  desktop's light or dark setting.
- **Text size**: **Small**, **Default**, **Large**, or **Larger**, scaled from
  the desktop's interface font. The design and the cut do not change.
- **Units**: the same setting as **View → Units** in Design.
- **Colorblind mode**: the same setting as in **Preview Options**.

## 2. Design

![Design with the eight-card sheet and one card selected](../screenshots/design-workspace.png)

Design has a menu bar, a toolbar with the selection's position and size, a
tool strip on the left, the canvas in the middle, and the dock on the right.
Below **Properties** or **Layers**, a second row of tabs opens panels such
as **Page**, **Transform** and **Replicate**. **F9** hides and shows the
panels. The bar at the bottom shows hints for the current tool, the page
size, the number of paths and how many are selected, Snap and Grid switches,
the unit, the zoom slider and percentage, the Fit menu, and **Center**.
**Center** moves the page to the middle of the canvas at the current zoom. The
slider and **Center** are hidden in windows narrower than 1040 pixels.

### The page and the view

The page sits on the cutting mat. Its size, orientation, mat and registration
marks are set in **File → Page Setup…** (see [Page Setup](#page-setup)).

**View** has:

- **Zoom**: Zoom In (Ctrl+=), Zoom Out (Ctrl+-), Fit to Page (Ctrl+0), Fit to
  Mat (Ctrl+Alt+0), Fit to Selection (Ctrl+Shift+0), Fit All.
- **Rotate Page**: Left or Right.
- **Units**: millimeters or inches. Every size field and the rulers follow
  this setting.
- **Show**: rulers, grid, guides, cutting mat, mat grid, cut border, print
  border and crosshairs. Drag from a ruler to add a guide; drag a guide back
  onto the ruler to remove it.
- **Page Focus** (Ctrl+Shift+P): hides the mat and fits the view to the page.
- **Snap to Grid** and **Smart Snapping**. Smart snapping lines up a moving
  shape with the edges and centers of nearby shapes.
- **Grid Settings…**: spacing, divisions, square or isometric style, and color.

Hold Space with any tool to drag the page.

### Tools

| Tool | Key | Use |
|---|---|---|
| Select | V | Click to select, Shift-click to add. Drag from an empty spot to select everything the box touches: the objects inside it and the ones whose outline it crosses. A locked object, or one on a locked layer, is left out; click it to select it. Drag an object to move it, a corner to scale, the top grip to rotate. |
| Point Edit | A | Drag a point or its handles. Click the outline to add a point. [ and ] choose the previous or next point. |
| Type | T | Click to place text, or click text to edit it. |
| Line | L | Drag to draw a line. Shift keeps it to 45° steps. |
| Rectangle | R | Drag to draw. Shift draws a square, Alt draws from the center. |
| Rounded rectangle | U | As Rectangle, with rounded corners. The radius is in the tool options. |
| Ellipse | E | Drag to draw. Shift draws a circle, Alt draws from the center. |
| Regular Polygon | G | Drag to draw. The number of sides is in the tool options. |
| Polygon | P | Click to place corners. Double-click to finish an open shape, or click the start point to close it. |
| Curve | C | Click points for a smooth curve. Double-click or click the start point to finish. |
| Arc | | Drag from one end of the arc to the other. |
| Freehand | F | Drag to draw. End where you started to close the shape. |
| Smooth Freehand | | As Freehand, smoothed. |
| Knife | K | Drag across shapes to split them. |
| Eraser | X | Drag over shapes to erase parts of them. The width is in the tool options. |
| Eyedropper | I | Click a shape to copy its action, line and fill to the selection. |
| Measure | M | Drag across a known distance, then use **Scale Selection to Length** to resize the selection so that distance becomes the length you enter. |
| Hand | H | Drag to scroll. |
| Zoom | Z | Click to zoom in, Alt-click to zoom out. |

The tool options bar above the canvas changes with the tool. For drawing
tools it sets the **Action** new objects get (Cut, Score or None). While two
or more shapes are selected it also shows **Weld**, **Subtract** and
**Intersect**.

### Selecting and arranging

**Edit** has Undo and Redo, Select All (Ctrl+A), Deselect (Ctrl+Shift+A),
**Select Same** (Line Color or Fill Color), Cut, Copy, Paste, Paste in Front
(Ctrl+Shift+V), Duplicate (Ctrl+D) and Delete. The clipboard is shared between
designs, so an outline can be copied from one design into another. Objects from
a design with layers bring any layer the other design lacks, with its material,
overrides, and cut setting. A layer of the same name keeps its own settings.

**Object** has:

- Group (Ctrl+G) and Ungroup (Ctrl+Shift+G).
- **Transform**: rotate 90° either way, flip, and **Transform…**, which opens
  the Transform panel.
- **Arrange**: Bring to Front, Bring Forward, Send Backward, Send to Back.
- **Align**: left, center, right, top, middle, bottom, and even spacing across
  or down. **Align to Selection** and **Align to Page** choose what they
  measure against: the box round the selected objects, or the page. One object
  alone always aligns to the page. Against the page, an edge or the middle
  needs one object and spacing needs two, which go to the page's two edges.
  **Center on Page** moves what is selected, one object or several as one
  block, to the middle of the page.
- **Replicate…** and **Nest…** (below).
- **Add Shape**, **Basic Shapes** (triangle, right triangle, diamond, pentagon,
  hexagon, octagon, star, heart, arrow, double arrow, cross) and **Add or Edit
  Text…**.
- **Rename…**, **Lock / Unlock**, and **Tool Holder**, which sets whether the
  selected objects cut with the current settings, holder 1 or holder 2.

The **Transform** panel sets position, width and height, corner radius,
rotation and the point it turns about. X and Y are measured from the top left
of the page to the **reference point**: one of nine points of the selection's
box, chosen on the **Reference point** grid beside Rotation, the center unless
another is picked. One object's box is its own and turns with it, so a corner
stays on the object's corner when it is rotated; several objects share the
upright box round them. Rotation turns about the same point. A typed width, height or angle leaves that point where it is, so with
the center chosen an object grows equally to both sides. The choice lasts
while the window is open. **Advanced Transform** moves, rotates, scales and shears by
entered amounts.

### Properties

**Properties** shows the selected objects' settings:

- **Cut and Fill → Action**: **Cut** cuts through. **Score** is sent as its
  own group, so it can use lighter settings that mark without cutting
  through. **None** leaves the object out of the cut; it still prints.
- **Layer**: the layer the object is on. The layer's material decides how it
  cuts.
- **Line**: color, style and width. The dashed styles (1, 2.5 and 5 mm dashes,
  3 mm with 1 mm gaps, and dash dot) cut as separate dashes, which makes a
  perforated line. **Corners** (Corner or Rounded) and **Ends** (Flat, Square
  or Rounded, for open lines and dashes) set how the line looks. **Print line**
  prints it at its width on the Print & Cut sheet, in the line color or black.
  A hairline becomes 0.35 mm wide when you turn on Print line. Width, corners
  and ends never change the cut.
- **Fill**: a solid color, a gradient from the fill color to an end color at
  an angle, or a pattern tiled from an image. Fills print on the Print & Cut
  sheet and are never cut.
- **Sketch fill**: lines or dots inside a closed shape, cut or drawn with the
  object's action, layer and tool holder. **Lines**, **Crosshatch**,
  **Dashes**, **Waves** and **Zigzag** have a line spacing and a line angle.
  **Concentric** repeats the outline inward and **Spiral** joins those turns
  into as few lines as it can; both have a line spacing. **Stipple** (scattered),
  **Staggered dots** and **Dot grid** have a number of dots per cm² and a dot
  size; each dot is a small circle. Clear **Include outline** to send
  only the fill. A blade cuts the fill, so choose a pen in Send to draw it. To
  cut the outline and draw the fill, use **Detach Lines** and give each object
  its own tool.
- **Sketch edge**: hand-drawn strokes or dots in place of the outline, cut or
  drawn with the object's action, layer and tool holder. **Hand drawn** goes
  along the outline 1 to 10 times and wanders up to the distance you set.
  **Dots** are evenly spaced, and **Stipple** dots are scattered along the
  outline; both have a dot spacing and a dot size. Open lines take an edge too.
- **Shadow**: an offset copy in one color, printed under the object. A shadow
  is never cut.

### Layers

![Layer Options for a kiss-cut layer](../screenshots/design-layers.png)

Every object is on a layer. A new design starts with **Layer 1**. The Layers
panel lists each layer with its objects under it.

- **New Layer** adds a layer above the others, and new objects go on it.
- Drag an object onto another layer to move it there. Drag a layer to change
  the order layers are cut in.
- The eye hides a layer and the lock locks it. A hidden or locked layer does
  not take new, moved or dropped objects.
- Deleting a layer deletes its objects.

Double-click a layer to open **Layer Options**:

| Setting | Meaning |
|---|---|
| Name, Color | The layer's name (also its cut group's name in Send) and its color in the panel. |
| Material | The material the layer cuts with. "Send's current settings" uses whatever Cut Settings shows when the job is sent. |
| Tool Holder | The holder that cuts the layer. "The material's" uses the holder saved with the material. |
| Cut this layer | Includes the layer in the cut. |
| Lock this layer | Stops changes to the layer's objects. |
| Cut Edge | Cuts only the outline of the layer's overlapping objects. Holes are still cut. |
| Pause after cutting | Stops after this layer until Resume is pressed, for example to change the tool. |
| Force, Speed, Blade depth, Passes | A ticked value replaces the material's for this layer. |

Layers take effect in Send when **Send By** is set to **Layer**.

### Text

Choose the **Type** tool and click the page, or choose **Object → Add or Edit
Text…**. The **Text Style** section of Properties sets the font, bold, italic
and underline, size in points (72 pt is about 25 mm), justification, character and
line spacing, and a box width at which lines wrap. The green handle to the right
of a selected text drags the box width. Set **Box width** to 0 to stop wrapping.

**Path → Text to Path** sets selected text along a selected line or shape.
**Offset** lifts the text above the line or drops it below, and **Start** sets
where along the path it begins. **Release Path** takes the text off the path.

To style part of a text, select those letters while editing it (double-click the
text in Qt, **Edit Text…** in GTK) and change the font, size, bold, italic or
underline. With nothing selected, a change applies to the whole text. In Qt,
**Ctrl+B**, **Ctrl+I** and **Ctrl+U** work in the text box.

Text cuts as the outlines of its letters. An underline is joined to the letters
it crosses, so they cut as one outline.

### Paths

**Path** has:

- **Weld**, **Subtract**, **Subtract All**, **Intersect**, **Divide** and
  **Crop** for combining shapes.
- **Make Compound Path** and **Release Compound Path**. A compound path is
  one object made of several outlines, such as a letter with a hole. Point
  Edit works on all of its outlines at once. Each one stays closed, so
  **Break Path** needs Release Compound Path first.
- **Offset…**: an outline a set distance outside a shape (positive) or inside
  it (negative), with sharp or rounded corners. The result is drawn dashed
  before it is applied.
- **Warp…**: bends the selected text and shapes together. **Style** is Arc,
  Arch, Dome, Bowl, Bulge, Wave, Rise or Taper. **Amount** runs from -100 to
  100%, and a negative amount bends the other way. The result is drawn dashed
  before it is applied. Warped text becomes a path and can no longer be
  retyped; Undo brings the text back. Objects turned by the same angle warp
  along that angle. Placed images cannot be warped.
- **Rhinestones…**: cuts a template of round holes that hold rhinestones.
  **Place** is Edge (along the outline, with a stone on each sharp corner),
  Linear Fill (straight rows) or Radial Fill (rows that follow the outline
  inward). **Stone size** runs from SS6 to SS48 and sets **Hole**, the diameter
  cut; change Hole if your stones do not fit. **Spacing** is the least material
  left between two holes. The panel lists how many stones will be added and how
  many of each size the design has. **Add Stones** sets the Action of the
  selected shapes to None, so only the holes are cut. To fill an edge with a
  second size, select the original shape again and choose a fill: new holes
  keep the spacing from the ones already there. **Release Compound Path**
  separates the holes. A kerf in the design widens them by its width.
  - **Add to Pattern** adds the chosen stone and hole to a pattern of up to 12
    stones, such as one SS16 and two SS6. Add Stones repeats the pattern along
    each row and makes one object for each size, grouped. **Clear Pattern** goes
    back to one stone.
  - **New Stone…** saves a stone of your own with its name, diameter and hole.
    It is listed after the standard sizes in every design. **Delete Stone**
    deletes it, and holes already in a design stay.
  - **Place Single Stones** adds one stone where you click the page, and removes
    a stone you click. A click too close to another stone adds nothing. Escape,
    another tool or another panel stops it.
- **Emboss…** (under **Effect**): adds lines for an embossing tool, which presses the sheet into
  a soft embossing mat. **Fill** is None (the outline alone), Lines,
  Crosshatch, Concentric (the outline repeated inward) or Spiral.
  **Score the edge first** scores the outline with the blade in Tool Holder 1,
  then presses inside it with the tool in Tool Holder 2. Choose the
  **Embossing tip** in the holder, 1 or 3 mm wide, and how many **Edge lines**
  to press. A scored shape is grouped with its lines; otherwise the shape's
  Action becomes None, so only the lines are pressed. In Send, set a light
  score for Tool Holder 1, or the blade cuts through, and give the embossing
  tool's holder a preset without a blade, such as **Pen, no blade**. Cutline
  has no tested force for an embossing tool, so try it on scrap. **Mirror when
  sent** flips the whole design left to right in Send: load the sheet face
  down, and the design is raised on its front. A mirrored design cannot use
  registration marks.
- **Simplify** (Ctrl+J): removes points that do not change the shape much.
- **Convert to Path**: turns a rectangle, ellipse or text into an editable
  path.
- **Text to Path** and **Release Path** (above).

### Images

**Image → Place Image…** places a PNG, JPEG, WebP, BMP, TIFF or GIF file on
the page. Placed images print on the Print & Cut sheet and are not cut.

- **Image Effects** changes brightness, contrast, saturation and hue. The
  original is kept, and tracing reads the original. In the Qt window, the image
  changes as a slider is dragged, and one drag is one undo step.
- **Trace…** makes cut lines from an image. Choose **Select Trace Area** and
  drag over the part to trace, or trace the whole image. **Threshold** sets how
  dark a pixel must be to be traced, **High pass filter** traces the edges
  where the shade changes, and **Scale (smoothing)** trades detail for smoother lines.
  The area to be traced is shown in yellow. **Trace**, **Trace Outer Edge**,
  **Trace and Detach** and **Trace and Bleed** make the cut lines.
- **Trace and Bleed…** is for stickers: it traces the outline of the artwork
  from its transparency, its dark parts or its light parts, and extends the
  printed image past the cut line by **Print bleed**, so a slightly shifted cut
  leaves no white edge.
- **Import PixScan Photo…** places a photo of a PixScan mat at true size, so a
  drawing on paper can be traced and cut. The photo is straightened from the
  mat's printed pattern, and Cutline refuses a fit worse than 0.5 mm. This has
  been tested on generated photos only.

### Replicate and Nest

**Object → Replicate…** makes copies of the selection from a preset (a row, a
column, a full page and so on), in a grid, in a direction, or along a path.
**Show preview** draws the copies dashed before they are made.

**Object → Nest…** packs the selection into the cut area or into a selected
border shape, with padding between shapes. **Rotations** sets which turns Nest
may use: none, 180°, 90° or 45°. Groups and text stay together. The packed
positions are drawn dashed before **Nest** is applied.

With **Interlock shapes** on, shapes are packed by their outlines instead of
the boxes around them, so small shapes can sit in the gaps and holes of larger
ones. A hole is used only when it is cut out: a compound shape or letter with a
solid Cut line.

Unselected shapes that will be cut or scored stay in place, and nothing is
nested over them. Shapes that do not fit are moved beside the page, and a
message says how many. If nothing fits, nothing moves. To nest without moving
the design, use [**Nest Job…**](#layout) in Send.

### Page Setup

**File → Page Setup…** (Ctrl+F1) selects the **Page** tab in the lower part
of the dock. Use it to set:

- **Size** and **Orientation** of the page, or a custom width and height.
  **Rotate objects with page** turns the design with the page.
- **Cutting mat**, and **Reveal cutting mat** to see the mat through the page.
- **Print margin**, the edge your printer cannot print on.
- **Registration Marks**: whether to add them, the three- or four-mark
  **Pattern** (four marks are for the Cameo 5 Alpha), **Inset** from the paper
  edge (or **Separate insets** per side), arm **Length**, line **Thickness**,
  the size of the top-left **Square**, and whether the **L marks at the inset**
  are placed by their center lines or their outer edge.

Marks at the standard 10 mm inset are the tested case. Insets under 2 mm,
lines over 1 mm, a 6 mm square and L marks placed by the outer edge have not
been cut-tested; Cutline warns about them wherever the job is shown. Run
**Test Registration** on scrap before using them.

### The Library

**File → Library…** (Ctrl+L) keeps designs on this computer for reuse. Search
by name, category or tag. **Insert** adds a design to the page and **Open**
opens it in a tab. **Save Selection to Library…** keeps the
selected objects. Deleted designs go to the **Recycle Bin** until it is
emptied. **Back Up…** saves the whole library as one archive and **Restore
Backup…** adds the designs from one.

### Opening and saving

Choose **File → New** (Ctrl+N) or the toolbar's **New Design** button to open
**New Document**. Select a preset under **Cut Mats**, **Paper and Card**, or
**Print and Cut**, edit the page name, size, units, orientation, mat, or
registration marks, then choose **Create**. The last
eight pages created are listed under **Recent**. A card layout preset has the
registration marks Send prints for that layout, on a blank page. Double-click a
preset to create the design immediately.

![New Document with the Letter preset selected](../screenshots/new-design.png)

**File → Open…** (Ctrl+O) opens a Cutline design (`.scc-template`), a `.2mf`
package, or artwork: SVG, DXF, Silhouette Studio `.studio3`, PDF, Ai, EPS,
ROBO Master `.gsd`, StencilCraft `.stencilcraft`, or embroidery (PES, DST, EXP, JEF, XXX). **File → Import…** adds the same files to the
open design. A vector drawing that brings several objects arrives as one group,
whatever layers they are on, and Ungroup releases it; a StencilCraft document
keeps its own grouping. Files can also be dropped on the canvas. A PDF with several pages
asks which page to use. **Open Recent** lists the last 10 designs.

New and opened designs each get a tab above the canvas when two or more are open.
Each tab has its own undo history, selection, view, and unsaved changes, which are
marked with a dot. Change tabs with Ctrl+Tab and Ctrl+Shift+Tab, or Ctrl+Page Down
and Ctrl+Page Up. **File → Close Design** (Ctrl+W) closes a tab. Closing a tab or
the window asks about unsaved changes first. **Send** cuts the design in the open
tab. If Send holds a job from another tab, go to Send from the design to cut.

When Cutline imports an SVG it reports the scale it used. Check it: a file
imported at the wrong scale looks right and cuts at the wrong size.

**File → Save** and **Save As…** write a Cutline design (`.scc-template`), or a
StencilCraft document when the file name ends in `.stencilcraft`. **Save
Selection…** saves only the selected objects as a new design.

**File → Export Studio3 File…** writes a Silhouette Studio document with the
shapes, their curves, line and fill colors, the page and mat, which line
colors are cut, and three-mark registration marks. Score lines are saved with
cutting off in a line color of their own, which the export names: in Studio's
Send, choose **Line**, turn that color on and pick a scoring action. Placed
images are saved too; one with a cut outline is saved as it prints, trimmed to
the outline and its bleed. Text as text, shadows, pattern and gradient fills,
line corners and ends, Print line,
layers and the four-mark pattern are not written; the export
lists what it left out.

To save a design together with the materials it cuts with, open it in Send and
choose **File → Save Design and Material as .2mf…** there. Opening the `.2mf`
on another computer adds its materials and restores which layer or color cuts
with which settings. See [File formats](file-formats.md#2mf-packages).

### Exporting for Print & Cut

**File → Export Print & Cut…** saves a ZIP holding the print PDF, with the
registration marks from Page Setup, and the matching cut file. Cutline opens
it in Send's **Printed Sheet** at once. Print the `print.pdf` inside it at
**Actual size (100%)**, then cut from Send.

### Tiling a large design

**File → Tile Design…** splits a design that is larger than one sheet. Choose
the **Sheet size**, **Orientation** and **Overlap**. **Show** switches the
preview between the whole design, with each sheet numbered, and one sheet as it
is printed and cut. Sheets with nothing on them are left out. A design can use
up to 100 sheets.

![Tile Design with a poster split across numbered sheets](../screenshots/tile-design.png)

With **Registration marks** on, **Export Print & Cut…** saves one ZIP with a PDF
page and a cut file for each sheet, and opens it in Send. The marks are the ones
from Page Setup, or the standard three marks if the page has none. Print the PDF
at **Actual size (100%)**, load a printed page, choose the same sheet in
**Printed Sheet**, and cut it. Repeat for each sheet. A sheet that only prints
says it has nothing to cut. Score lines are left out, as in Export Print & Cut.

With **Registration marks** off, **Save Cut Files…** saves a Cutline design for
each sheet in a new folder, for vinyl and other unprinted material. Layers keep
their materials and settings. **Edge margin** is how far cuts stay from the edge
of the sheet.

Shapes that cross from one sheet to the next are left open there: no cut is
added along the join, so trim it by hand. The overlap is printed and cut on both
sheets. Tiled files hold lines as drawn. A kerf set in Send moves only outlines
that are whole on one sheet, so set the kerf to 0 for tiled sheets.

Tiled sheets with registration marks have not been tried on a cutter. Try one
sheet on scrap first.

## 3. Send

![Send with the eight-card layout ready to cut](../screenshots/send-workspace.png)

The **Send** tab has three steps: **Layout**, **Printed Sheet** and
**Cut Job**. Select a step to edit it. The one-line summaries stay visible
above the settings.
**View → Send** has shortcuts for the steps (Ctrl+1 to Ctrl+3) and items
that open **Cut Settings** and **More Cut Options**. To find a command
or choose a material by name, use **Edit → Command Palette…** (Ctrl+Alt+K).

### The sheet preview

The sheet as it will be cut is drawn in the preview, with the arrow marking the
edge that goes into the cutter first. Use Ctrl+= and Ctrl+- to zoom, or
**View → Send → Fit Preview** to fit the sheet.

At the top of **Send**, **Tool Path** shows the cutting sequence and
**Options** offers **Colorblind mode** and **Job details**. With a print PDF
open, choose **Cut paths**, **Print PDF** or **Overlay** below these controls.
Overlay shows the cut lines over the printed artwork so you can check that
the cut file and PDF belong together.

The summary near the bottom of **Send** says whether the layout passed its
checks and lists the sheet size, material, passes, any card to cover during
the scan, and the number of paths checked.

#### Tool Path

![The Tool Path view part-way through the sheet](../screenshots/tool-path.png)

**Tool Path** draws the job from the commands Cutline will send: each cut in
order, and the travel between cuts with the blade up.

- **Play** runs the cut at 0.25× to 16×. Drag the scrubber to any point. The
  speed is a viewing speed: 100 mm of movement a second at 1× for every
  move. It does not show how long the cut takes.
- **Color tool path by** colors the cuts by order, by pass, or by tool and
  settings. Click a box in the key to hide that path or show it again.
- **Travel** shows or hides the moves made with the blade up.
- The tool marker is a crosshair while the blade is down and a triangle while
  it is lifted.
- With Point Overcut on, the start and end extensions are drawn at each corner
  of 30° or more, and each such corner is ringed. This drawing is Cutline's
  reading of the setting and has not been checked against a physical cut.

The line under the scrubber names the current cut, its pass, holder, force,
speed and depth, and the distance covered so far.

### Layout

**What to cut** chooses between the generated card layout (**Use Card
Layout**) and an opened cut file. **Edit in Design** opens the current cut in
Design. **File → Open…** in Send opens designs in Design, cut files in Send,
and PDFs and print ZIPs as the printed sheet.

**Nest Job…** packs the objects of the job onto the sheet and leaves the design
as drawn. It is under **What to cut** once a cut file or a design is in Send,
and in the **File** menu.

- **Rotations** sets the angles objects may be turned by.
- **Padding** is the space between objects, and **Edge margin** the space to
  the edge of the sheet.
- **Interlock shapes** fits small shapes into the gaps and holes of larger ones.

![Nest Job packing a design onto a Letter sheet](../screenshots/nest-job.png)

Groups stay together, and so do objects that touch or are drawn inside one
another. The layout can be applied only when every object fits. A nested job is
cut without registration marks, so **Scan for printed marks** is turned off
until the layout is removed. **Matrix Copy…** then repeats the nested layout.
**Remove Layout** goes back to the design's own positions, and so does opening
another file or sending a design again.

**Matrix Copy…** cuts the whole job several times on one sheet. It is under
**What to cut** once a cut file or a design is in Send, and in the **File**
menu.

- **Columns** and **Rows** set how many copies are cut. The original stays
  where it is, and the copies go to its right and below it.
- **Horizontal spacing** and **Vertical spacing** set the gaps between copies,
  measured between the outermost cut lines. With no spacing, a shared edge is
  cut twice.
- **Fill page** cuts as many copies as fit on the sheet, starting at its top
  left. **Edge margin** is how far they stay from the edge of the sheet. The
  number of copies changes with the sheet size.
- **Use more sheets** cuts **Total copies** on as many sheets as they need, each
  laid out the same way. The list above the preview shows each sheet. The last
  one holds what is left.

![Matrix Copy filling a Letter sheet](../screenshots/matrix-copy.png)

Copies are cut without registration marks, so **Scan for printed marks** is
turned off when they are applied, and back on when they are removed. Marks stay
on for one column and one row on several sheets, which cuts the same printed
page once per sheet. A Print & Cut file cannot be copied. **Remove Copies** goes
back to one, and so does opening another file or sending a design again. **Edit
in Design** opens the original, not the copies.

With more than one sheet, **Sheet to cut** under **What to cut** shows and
chooses the sheet. Every sheet is checked as a job of its own. When the cutter
reports that a sheet is finished, Cutline moves to the next one and asks for it.
Nothing is sent until you load it and choose **Sheet Is Loaded, Cut**. After
**Cancel**, a canceled cut, or an error, load the sheet and choose **Send to
Cutter** to go on from the sheet shown.

To repeat only part of a design, select it in Design and choose **Object →
Replicate…**. To split a design that is larger than a sheet, choose **File →
Tile Design…** in Design.

For the card layout:

- **Media and Cards**: **Layout preset** (a saved sheet, orientation, card
  size and mark settings; Custom keeps your own values), **Sheet**,
  **Orientation** (Best fit chooses the one that holds more cards) and **Card
  size**.
- **Cut Layout**: **Layout engine**, **Cut mode**, **Corner radius** and **Line
  color**.
  - The **Silhouette Card Maker** engine places cards as Card Maker does, so
    the cuts match its PDFs. **Centered grid** centers the cards on the sheet.
  - **Rounded** and **Square** cut each card on its own. **Cross-cuts** cuts
    straight lines across the sheet between rows and columns, for use with a
    corner punch.
  - **Line color** cuts only one color's paths from an opened cut file.
- **Registration Marks**: pattern, inset or separate insets, arm length (Auto
  fits them around the cards), thickness, bleed, and **Skip slots**, which
  leaves the listed card slots uncut. Slots are numbered from 0 at the top
  left.

The second card preset, **Standard portrait (9 cards)**, is Card Maker's
borderless sheet with marks 3.5 mm from the edge. Whether the sensor finds
marks that close to the edge has not been tested. Try it on plain paper first.

`cutline layouts` prints every combination of sheet, card size and
orientation with how many cards fit.

### Printed Sheet

![A printed sheet checked against the layout](../screenshots/sheet-alignment.png)

- **Open Print File…** opens the PDF you printed, or a print ZIP from Export
  Print & Cut or another tool that pairs a PDF with its cut file. **Close
  File** closes it.
- **PDF page** chooses the page when the PDF has several.
- **Check PDF Marks** measures the marks in the PDF and compares them with the
  layout. On the test print they were within 0.03 mm. A mark that matches gets
  a tick on the sheet. A missing or misplaced mark gets an exclamation mark and
  a dashed box where the layout puts it.
- **More Sheet Options** has **Measurement resolution** (150, 200 or 300
  ppi), the resolution Check PDF Marks reads the PDF at.
- **Save Paired Cut File…** saves the cut file that matches the open print
  file, and **Save Print PDF…** saves the PDF from a print ZIP.

**File → Close Print File** also closes it.

### Cut Job

#### Cutter

**Selected cutter** chooses which connected cutter gets the job. **Refresh
Cutters** looks again for USB and paired Bluetooth cutters. **Calibrate…**
opens [Calibrate Cutter](manual.md#10-calibrate-the-cutter). **Cutter model** sets the
model; **Auto Detect** uses the model the cutter reports.

#### Send By

**Mode** decides how the job is split into groups, each with its own
settings:

| Mode | Groups |
|---|---|
| Standard | One group, cut with Cut Settings. |
| Line | One group per line color. |
| Fill | One group per fill color. |
| Layer | One group per Design layer, with each layer's material and overrides. |

For each group, **Send this group** includes or skips it, **Preset** sets its
material, **Tool holder** sets the holder, and **Send order** sets when it is
cut. Group 1 is cut first.

#### Cut Settings

![Staged Passes in Cut Settings](../screenshots/staged-passes.png)

- **Tool Holder 1** and **Tool Holder 2** choose which holder the settings
  below are for. Holder 1 is on the left. Holder 2 is only on cutters that
  have it.
- **Blade** shows the tool Cutline detected in that holder. Choose another if
  the detection is wrong.
- **Material** loads a saved set of settings. The line under it says where its
  numbers come from (see [Materials](#4-materials)).
- **Force** is how hard the blade presses. Too little leaves the shape
  attached; too much scores the mat and can tear coated stock.
- **Speed** is how fast the blade moves. Slower is cleaner on thick or
  delicate stock.
- **Passes** is how many times the blade goes over every cut. Thick card often
  needs 2 to 4.
- **Staged Passes** cuts the same paths through an ordered list of stages
  (`Stage 1`, `Stage 2`, ...). Add, remove, or reorder stages and set the
  force, speed, and pass count for each stage. For three distinct passes,
  create three stages of one pass each. The total cannot exceed 50.
- Outside the stage list, **Passes** remains the total count and adjusts the
  final stage. Ordinary **Force**, **Speed**, and **Blade depth** overrides
  edit the final stage. A material preset saves the full sequence; older
  two-stage presets open as two stages. When sending by design layer, each
  group finishes all of its stages before the next group starts.
- **Allow different blade depths (advanced)** defaults to off. When enabled,
  each stage can set its own AutoBlade depth, and Cutline warns that changing
  depth between passes is rarely needed and not yet hardware-verified. Set
  blade depth for the stock and adjust force and speed first. Per-stage depth
  is sent only when the final stage sends an AutoBlade depth in holder 1.
  Manual depth applies to every stage.
  Stages left on Manual follow **Blade depth** while you set it, and keep the
  depth it has when you leave the control. Later changes edit the final stage.
- **Blade depth** sets how far an AutoBlade's tip sticks out, from 1 to 10.
  **Manual** leaves the depth set by hand. It is turned off when holder 1
  holds another tool.
- **Line Segment Overcut** lifts the blade at sharp corners and lowers it
  again facing the new direction.
- **Track Enhancing** rolls the sheet back and forth before cutting so the
  rollers grip it. Turn it off if the rollers mark or skew the sheet.
- **Update Preset** saves the changes into the selected material. **Save as
  New…** saves them as a new material.
- **Tested on this stock** marks the material as tested on this cutter, which
  stops the warning about an untested material.

#### Registration

**Scan for printed marks** makes the cutter read the marks and line the cuts
up with the print. **Find marks automatically** lets the cutter look for the
first mark itself; turn it off to move the blade over the first mark by hand
before the scan. **Troubleshoot Registration…** opens the steps for marks that
will not scan.

**Scan start offset right** and **Scan start offset down** move the place
where the cutter starts looking for the first mark, in millimeters. Raise the
first when the cutter starts too far left and passes the first mark by, for
example with a mat Cutline has no setting for. A value below 0 moves the start
left or up. The two values are saved with Cutline's settings, one pair for
whichever cutter is selected, not one per cutter or per mat: every cut, Test
Registration, test cut, and calibration cut that scans marks starts there. The
scan cannot start off the top or the left edge of the mat, and the job says so
when a value has no effect. Both show only while the two switches above are
on. Try Test Registration on scrap first.

**Cut start offset right**, **Cut start offset down**, and **Minimum start
height** set where a cut that scans no marks is placed, in millimeters. Such a
cut is measured from the corner the cutter takes for the top left of the
sheet, and a sheet does not always lie there.

- The two offsets say where the sheet lies: every cut moves that far right
  and down, and the sheet's own end moves that much further too. Raise the
  second when cuts start too high. A value below 0 moves the cuts left or up.
- Minimum start height is the least distance from the top at which a job may
  start. A job whose first cut would be above it moves down, whole, until that
  cut is there; a job that already starts lower is left alone. The offset is
  applied first, and 0 turns the minimum off. This moves the job within its
  sheet, so a job it would push past the end of the sheet is not sent: lower
  the minimum or move the design up. The height is measured on the shapes'
  outlines; a cut that runs on past its last corner can end a fraction of a
  millimeter above it.
- A numbered test spot in Dial In a Material and a Corner Test Cut keep their
  place beside what else is on the sheet, or two spots would land on each
  other and the corner test on its job. On an unmarked sheet, Dial In skips
  fresh spots above the minimum or shifted outside the cutting area. For
  closed shapes it reserves space for Software Overcut even when off, so
  turning it on for another pass does not change the spot numbers. The picker
  shows spots on the sheet; the scrap prompt gives their position on the mat.
  Once you cut a spot, the sheet keeps its offset until you start a new sheet.
  Raising the minimum can still prevent a repeat. A corner test moves as the
  job it is cut into did, and looks for a corner that is still on the sheet
  and not above the minimum.

The three values are saved with Cutline's settings, one set for whichever
cutter is selected: every cut without a mark scan uses them, test cuts, the
material test, and the calibration distance lines included, and each says how
far it was moved. A cut that scans marks is measured from the marks and takes
none of them. If any value is nonzero, the job warns that it is ignored.
Cutline refuses a move above or left of the cutter's origin or past the far
edge of the mat or cutter.

### More Cut Options

These are the settings Silhouette Studio keeps in its advanced panels. Each
group has a one-line description in the window, and every setting is in the
Glossary.

- **Blade**: Acceleration (Auto uses the material's value), Tool Offset (0.9 mm
  for a standard blade, 0 for a pen), Kerf (mm) for each holder, and **Blade
  kerf**, the kerf saved for each kind of blade, with its corner join and
  limit. Kerf moves outlines out and holes in by half the width, so parts come
  out at their drawn size. It is 0 until set, and it applies only to imported
  files and Design objects, never to the card layout, Score lines or open
  lines. No kerf-compensated cut has been measured yet.
- **Overcut**: **Software Overcut** (on by default) starts each closed cut
  0.1 mm early and ends it 0.1 mm late, so the shape comes free where the cut
  begins. **Point Overcut** with **Start Point Overcut** and **End Point
  Overcut** (0 to 0.9 mm) makes the cutter run straight cuts past their
  corners. **Seam Overcut** cuts along each closed shape again for a set
  distance past its start.
- **Cut Order**: **Cut Order Sorting** (No Sort, Maximize Speed, or Minimize
  Roller Movement, which works down the sheet), **Sort Interior Contours
  First**, **Delicate Media Path**, **Pass order** (repeat the whole sheet, or
  finish each path first) and **Alternate pass direction**.
- **Feed and Mat**: **Cutting mat** (Automatic chooses from the page size; No
  cutting mat is for backed material), **After cutting** (Feed the sheet out
  or Return to start) and **Feed Distance**.
- **Weed Settings**: **Weed Border Padding** cuts a rectangle around the whole
  design, and **Weed Lines** cuts lines through the waste between shapes, so
  vinyl or sticker waste peels away easily. **Show Weed Settings** sets when
  they appear.
- **Connection**: **Connection method** (Automatic finds USB and Bluetooth),
  **Bluetooth identifier** and **Channel** (usually 1).

### Sending a job

Before anything is sent, Cutline builds the command stream, decodes it, and
checks it: the blade settings at every cut, the position and size of every
card on every pass, that closed shapes close, the number of paths, that every
cut is inside the registered area, and the registration commands. It then
breaks a copy of the stream in several ways and confirms each check catches
its break. A job that fails is refused with the check named.

- **Test Registration** reads the marks and cuts nothing.
- **Corner Test Cut…** cuts one 3 mm square in a clear corner of the sheet,
  using the job's registration and settings, so the settings and placement can
  be checked on the real stock.
- **Send to Cutter** shows a summary and sends the job after you confirm.

While a job runs, **Pause Cut** pauses it and **Cancel Cut** stops it.
While those controls are available, **F9** can restore hidden panels but
cannot hide them. Test cuts without these controls do not pin the dock.
A layer with **Pause after cutting** stops until you choose Resume.
Quitting while the cutter is busy stops sending, but the cutter may finish
what it has already received.

## 4. Materials

A material is a saved set of force, speed, passes, depth and the other cut
settings for one stock. Every material records where its numbers come from:

| Source | Meaning |
|---|---|
| Silhouette | Copied from Silhouette Studio's own material table. |
| Guide | From community guides, measured on someone else's cutter. |
| Recovered | From the inkscape-silhouette project. |
| Derived | Worked out here and never cut. |
| Measured | Cut on this machine and examined, with a date. |

Cutline includes a copy of Silhouette Studio's material table, so the
Silhouette materials work without Studio installed. **File → Import
Materials…** reads a `condition.csv` from a Studio installation, and **Import
Materials from Folder…** reads Studio's factory folder. **Restore Default
Materials…** puts the bundled set back. Your own materials are never
overwritten by an import.

**Silhouette starting point** is the default material. It comes from the
Silhouette Card Maker guide; try it on a scrap of the same stock first.

The speed numbers in different sources disagree. Silhouette's table never goes
above 10, while the Card Maker guide uses 25 on a Cameo 5. Each material keeps
its source's numbers.

## 5. The command line

Every command goes through the same job builder and checks as the window.
`cutline COMMAND --help` lists each command's options.

| Command | What it does |
|---|---|
| `gui` | Opens the window. `--frontend qt` or `--frontend gtk` picks the toolkit. |
| `cut` | Registers and cuts. With `--dry-run`, builds and checks the job and sends nothing. |
| `status` | Lists cutters and connections, and reads a cutter's status. |
| `layouts` | Shows how many cards fit on each sheet and orientation. |
| `template` | Writes the layout as SVG, DXF and a proof. |
| `print-settings` | Shows the print layout settings for a sheet Cutline can cut. |
| `check-sheet` | Measures the marks in a PDF against the layout. |
| `import` | Reads an SVG, DXF, Studio3, StencilCraft or embroidery file and reports what is in it. |
| `presets` | Lists the materials and where their numbers come from. `--export FILE` writes saved presets to a file; `--import FILE` adds the presets in one. |
| `materials` | Reads Silhouette's material settings from a Studio installation. |
| `testcut` | Cuts one test shape per settings combination. |
| `calibrate` | The calibration stored in the cutter: `show`, `sheet`, `cut`, `distance-cut`, `offset`, `distance` and `reset`. |
| `export-studio3` | Saves a design as a `.studio3` file. |
| `export` | Writes a design as a StencilCraft document. |
| `pack` | Saves a design and its materials as one `.2mf` file. |
| `library` | Manages the design library. |
| `debug-log` | Saves a troubleshooting report. |
| `setup-usb` | Installs the Linux USB permission rule. |

Common `cut` options:

- Layout: `--layout-preset`, `--sheet`, `--card`, `--portrait` or
  `--landscape`, `--engine scm|centered`, `--mode rounded|square|cross`,
  `--skip N` to leave card N uncut.
- Copies of a `--from` file: `--copies COLUMNSxROWS` or `--copies fill`, with
  `--copy-gap MM` (or one distance for columns and one for rows) and
  `--copy-margin MM`. Copies need `--no-registration`. `--copy-total N` uses as
  many sheets as N copies need. Each run cuts one, chosen with `--copy-sheet K`.
- Marks: `--pattern three|four`, `--mark-inset MM` or `--mark-insets LEFT TOP
  RIGHT BOTTOM`, `--mark-length`, `--mark-thickness`,
  `--manual-registration`, `--no-registration` (blank sheets only),
  `--scan-offset RIGHT DOWN` to start this cut's mark scan that many mm from
  its usual place (default: the Scan start offset saved in Send). Without a
  mark scan, `--start-offset RIGHT DOWN` starts this cut's cuts that many mm
  from their usual place and `--min-start-y MM` moves the job down until its
  first cut is that far from the top (defaults: the Cut start offset and
  Minimum start height saved in Send; `0 0` and `0` cut without them).
  `testcut` takes the same two. Given for a cut that scans marks, they are
  reported as not used.
- Test cuts: `testcut --stock WIDTH HEIGHT` gives the size in mm of a blank
  piece, in place of `--sheet`. A Portrait 3 needs it: every named sheet is
  wider than it can cut.
- Source: `--from FILE` cuts an SVG, DXF, Studio3, StencilCraft, `.2mf` or
  print ZIP. Without it, `cut` uses the card layout. `--color` cuts one line
  color.
- Settings: `--preset NAME`, `--force`, `--speed`, `--passes`, `--depth`,
  `--holder` and the More Cut Options settings under their own names.
- To replace the whole sequence, repeat `--pass-stage FORCE,SPEED,DEPTH[,PASSES]`
  in cut order. For example, `cutline cut --dry-run --pass-stage 8,6,2
  --pass-stage 16,4,4,2 --pass-stage 28,3,6` makes four passes in three
  stages. Omit the count for one pass. Use `-1` for depth on every stage
  for a manual blade. Do not combine this with `--force`, `--speed`,
  `--passes`, `--depth` or the older `--light-*` options.
- Groups: `--send-by simple|line|fill|layer` and `--group GROUP=PRESET`, with
  `GROUP=2:PRESET` for holder 2 and `@force=7,speed=3` to override values.
- Output: `--dump PATH` saves the raw commands, `--wait-done` waits for the
  cutter to finish, `-y` skips the confirmation.

Examples:

```sh
cutline cut --dry-run                              # check the default sheet
cutline cut --preset "Cardstock" --passes 3        # cut it
cutline cut --from sheet.svg --color red --dry-run # check one color of a file
cutline check-sheet printed.pdf                    # measure the printed marks
```

## 6. Files and folders

| What | Where |
|---|---|
| Settings, materials, calibration offset, debug log | `~/.config/cutline/` on Linux, `%LOCALAPPDATA%\Cutline` on Windows. `CUTLINE_CONFIG` overrides it. |
| Designs | `.scc-template` files, saved where you choose. |
| Library | `library` inside the settings folder. Back it up with Library → Back Up…. |

File types Cutline reads and writes:

| Type | Read | Write |
|---|---|---|
| Cutline design (`.scc-template`) | Design | Design |
| SVG | Design, Send | Send (File → Export Cut Templates…), `template` |
| DXF | Design, Send | Send (File → Export Cut Templates…), `template` |
| PDF | Design (as vectors), Printed Sheet | Calibration and test sheets, Export Print & Cut |
| Ai, EPS | Design | |
| Images (PNG, JPEG, WebP, BMP, TIFF, GIF) | Design (Place Image) | |
| Embroidery (PES, DST, EXP, JEF, XXX) | Design, Send | |
| Silhouette Studio `.studio3` | Design, Send | Design (Export Studio3 File…) |
| Graphtec ROBO Master and early Silhouette `.gsd` | Design, Send | |
| StencilCraft `.stencilcraft` | Design, Send | Design (Save As) |
| `.2mf` package | Design, Send | Send (Save Design and Material as .2mf…) |
| Print ZIP (PDF with cut file) | Printed Sheet | Design (Export Print & Cut…, Tile Design…) |
| Silhouette material table (`condition.csv`) | File → Import Materials… | |
| Cutline presets file (`.json`) | File → Import Presets…, `presets --import` | File → Export Presets…, `presets --export` |

The details of each format, and what is left out of each, are in
[File formats](file-formats.md).

## 7. Debug reports

**Help → Save Debug Log…** (or `cutline debug-log`) saves recent USB,
Bluetooth and send events without restarting Cutline. For more detail, start
Cutline with `--debug` or set `CUTLINE_DEBUG=1`; verbose logs then go to
`cutline-debug.log` in the settings folder. **Help → Save Cutter Commands…**
saves the exact commands the current job would send.
