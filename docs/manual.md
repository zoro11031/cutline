# Cutline manual

This manual covers installing Cutline, making a design, preparing a Print &
Cut sheet, choosing cut settings, and sending the job to a Silhouette cutter.
It describes the Qt window. The GTK window has the same controls under the
same names, arranged for GNOME. The last chapters cover the command line,
troubleshooting, and where Cutline keeps its files.

For the meaning of a single setting, use **Help → Glossary** inside Cutline.
It lists every setting by workspace and page and has a search box.

## Contents

1. [Installing](#1-installing)
2. [The window](#2-the-window)
3. [A first Print & Cut sheet](#3-a-first-print--cut-sheet)
4. [Design](#4-design)
5. [Send](#5-send)
6. [Materials](#6-materials)
7. [Calibrating the cutter](#7-calibrating-the-cutter)
8. [Troubleshooting](#8-troubleshooting)
9. [The command line](#9-the-command-line)
10. [Files and folders](#10-files-and-folders)
11. [What has been tested](#11-what-has-been-tested)

## 1. Installing

### Linux

Download one of these from
[GitHub Releases](https://github.com/zoro11031/cutline/releases):

- **AppImage.** Make the file executable and run it. It includes Python, Qt,
  GTK and the PDF tools, so nothing else needs to be installed. On a system
  without FUSE, run it with `--appimage-extract-and-run` before any other
  argument.
- **Flatpak.** Install it with `flatpak install --user` and the file name. It
  uses the GNOME runtime from Flathub and opens the GTK window.

RPM and Arch packages are built from the recipes in `packaging/`; see
[Packaging](packaging.md). They open the Qt window by default.

To run Cutline from a source checkout, run `packaging/install.sh`. It
installs the `cutline` command, the launcher entry and the icons for the
current user. `packaging/install.sh --uninstall` removes them.

### Windows

Download `Cutline-<version>-Windows-x86_64-Setup.exe` and run it. Setup
installs for the current user and needs no internet connection. Cutline needs
Windows 10 version 1903 or later, or Windows 11. The Windows build is
experimental.

To update, run the first update-enabled Setup over the existing installation.
After that, choose **Help → Check for Updates…**, download the update, and
choose **Quit and Run Setup** when you are ready to install it.

Cutline reaches a cutter over USB through libusb, and falls back to Windows'
own USB Printing Support driver, the one Silhouette Studio uses. Setup does not
install or replace drivers. Close Silhouette Studio while Cutline uses the
cutter over USB, because only one program can hold the connection.

### USB access on Linux

A normal user cannot open a USB cutter until a permission rule is installed.
Choose **Help → USB Access…**:

- In the AppImage or a native install, Cutline installs the rule after
  asking for an administrator password.
- In the Flatpak, Cutline shows a one-line command to copy into a terminal.

The command `cutline setup-usb` installs the same rule. Unplug the cutter and
plug it in again afterward.

### Bluetooth

On Linux, Cutline finds and pairs a cutter itself. Turn the cutter's
Bluetooth on and choose **Cutter → Scan for Cutters**. The search takes about
13 seconds. Choose the cutter in **Selected cutter**; pairing needs no PIN and
takes about 5 seconds. The first connection can take up to 40 seconds.

On Windows and macOS, pair the cutter in the system's Bluetooth settings
first, then choose **Cutter → Refresh Cutters**.

Cutline keeps one Bluetooth link open between actions and closes it after 5
minutes without use, so another program can reach the cutter.

## 2. The window

Cutline has two workspaces. The buttons at the top right switch between them.

- **Design** (Ctrl+F1) is for drawing and editing: shapes, text, images,
  layers, and the page with its registration marks.
- **Send** (Ctrl+F2) is for cutting: the card layout or opened cut file, the
  printed sheet, the cutter, and the cut settings.

A design made in Design goes to Send with **Review in Send**. A cut file
opened in Send goes to Design with **Edit in Design**.

The **Cutter** menu is the same in both workspaces. It holds every command
that moves the cutter or reads from it: Refresh Cutters, Check Status, Scan
for Cutters, Dial In a Material…, Corner Test Cut… and Calibrate Cutter….
None of these has a keyboard shortcut.

The **Help** menu has:

| Item | What it does |
|---|---|
| Setup Guide | Lists the steps of a first cut (what to cut, cutter, material, printed sheet, registration marks), shows which are done, and has a button for the next one. |
| Glossary | Defines every setting, arranged by workspace, page and group, with a search box. |
| Troubleshoot a Cut… | Lists common cut problems with steps to fix each. See [Troubleshooting](#8-troubleshooting). |
| Save Debug Log… | Saves a report of recent USB, Bluetooth and send events. |
| Save Cutter Commands… | Saves the commands the current job would send (Send only). |
| USB Access… | Installs the Linux USB permission rule (Linux only). |
| Check for Updates… | Checks for and installs a new version (Windows only). |

## 3. A first Print & Cut sheet

This is the shortest path from a set of card images to cut cards. The default
layout is eight standard cards (63 × 88 mm) on Letter or A4, landscape, with
three registration marks.

1. **Make the print file.** Use a tool that produces Silhouette Card Maker
   layouts, or make the sheet in Design and choose **File → Export Print &
   Cut…** (see [Exporting for Print & Cut](#exporting-for-print--cut)).
2. **Print it.** Print at **Actual size (100%)**. Fit to page or any scaling
   moves the marks, and the cuts will miss. On double-sided sheets, the marks
   are on the front only.
3. **Open Send.** The card layout is already loaded. Check that **Layout**
   shows the same sheet, orientation and card size you printed.
4. **Open the printed sheet.** In **Printed Sheet**, choose **Open Print
   File…** and pick the PDF you printed, then **Check PDF Marks**. Cutline
   measures the marks in the PDF and reports how far each is from where the
   layout expects it. Set the preview to **Overlay** to see the cut lines on
   top of the print.
5. **Choose the cutter.** In **Cut Job → Cutter**, pick the cutter in
   **Selected cutter**. Cutline reads which tool is in each holder.
6. **Choose the material.** In **Cut Settings**, pick a **Material**. If you
   have not cut this stock before, use **Dial In a Material** first (see
   [Dial In a Material](#dial-in-a-material)).
7. **Load the sheet.** Put it on the mat in the top-left corner, face up, with
   the edge marked by the arrow in the preview going in first. If the preview
   marks a card **Cover during scan**, put a light sticky note over that card
   so the sensor does not mistake its artwork for a mark.
8. **Test the marks.** Choose **Test Registration**. The cutter reads the
   marks and cuts nothing. If it fails, see
   [Registration marks won't scan](#registration).
9. **Cut.** Choose **Send to Cutter**, read the summary, and confirm.

The status area under the preview says **Layout checked** when every check
has passed, and lists what it checked. A job that fails a check cannot be
sent, and the message names the check.

## 4. Design

![Design with the eight-card sheet and one card selected](../screenshots/design-workspace.png)

Design has a menu bar, a toolbar with the selection's position and size, a
tool strip on the left, the canvas in the middle, and panels on the right:
**Properties** at the top and **Layers** below it. **F9** hides and shows the
panels. The bar at the bottom shows hints for the current tool, the page
size, the number of paths and how many are selected, Snap and Grid switches,
the unit, and the zoom.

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
| Select | V | Click to select, Shift-click to add. Drag to move, a corner to scale, the top grip to rotate. |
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
designs, so an outline can be copied from one design into another.

**Object** has:

- Group (Ctrl+G) and Ungroup (Ctrl+Shift+G).
- **Transform**: rotate 90° either way, flip, and **Transform…**, which opens
  the Transform panel.
- **Arrange**: Bring to Front, Bring Forward, Send Backward, Send to Back.
- **Align**: left, center, right, top, middle, bottom, and even spacing across
  or down.
- **Replicate…** and **Nest…** (below).
- **Add Shape**, **Basic Shapes** (triangle, right triangle, diamond, pentagon,
  hexagon, octagon, star, heart, arrow, double arrow, cross) and **Add or Edit
  Text…**.
- **Rename…**, **Lock / Unlock**, and **Tool Holder**, which sets whether the
  selected objects cut with the current settings, holder 1 or holder 2.

The **Transform** panel sets position (X and Y of the top left, from the top
left of the page), width and height, corner radius, rotation and the point it
turns about. **Advanced Transform** moves, rotates, scales and shears by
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
  perforated line. Width affects printing only.
- **Fill**: a solid color, a gradient from the fill color to an end color at
  an angle, or a pattern tiled from an image. Fills print on the Print & Cut
  sheet and are never cut.
- **Shadow**: an offset copy in one color, printed under the object. A shadow
  is never cut.

With nothing selected, Properties has a **Page Setup…** button.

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
Text…**. The **Text Style** section of Properties sets the font, bold and
italic, size in points (72 pt is about 25 mm), justification, character and
line spacing, and a box width at which lines wrap.

**Path → Text to Path** sets selected text along a selected line or shape.
**Offset** lifts the text above the line or drops it below, and **Start** sets
where along the path it begins. **Release Path** takes the text off the path.

Text cuts as the outlines of its letters.

### Paths

**Path** has:

- **Weld**, **Subtract**, **Subtract All**, **Intersect**, **Divide** and
  **Crop** for combining shapes.
- **Make Compound Path** and **Release Compound Path**. A compound path is
  one object made of several outlines, such as a letter with a hole.
- **Offset…**: an outline a set distance outside a shape (positive) or inside
  it (negative), with sharp or rounded corners. The result is drawn dashed
  before it is applied.
- **Simplify** (Ctrl+J): removes points that do not change the shape much.
- **Convert to Path**: turns a rectangle, ellipse or text into an editable
  path.
- **Text to Path** and **Release Path** (above).

### Images

**Image → Place Image…** places a PNG, JPEG, WebP, BMP, TIFF or GIF file on
the page. Placed images print on the Print & Cut sheet and are not cut.

- **Image Effects** changes brightness, contrast, saturation and hue. The
  original is kept, and tracing reads the original.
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

### Page Setup

**File → Page Setup…** sets:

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
opens it in place of the current one. **Save Selection to Library…** keeps the
selected objects. Deleted designs go to the **Recycle Bin** until it is
emptied. **Back Up…** saves the whole library as one archive and **Restore
Backup…** adds the designs from one.

### Opening and saving

**File → Open…** (Ctrl+O) opens a Cutline design (`.scc-template`), a `.2mf`
package, or artwork: SVG, DXF, Silhouette Studio `.studio3`, PDF, Ai, EPS or
StencilCraft `.stencilcraft`. **File → Import…** adds the same files to the
open design. Files can also be dropped on the canvas. A PDF with several pages
asks which page to use. **Open Recent** lists the last 10 designs.

When Cutline imports an SVG it reports the scale it used. Check it: a file
imported at the wrong scale looks right and cuts at the wrong size.

**File → Save** and **Save As…** write a Cutline design (`.scc-template`), or a
StencilCraft document when the file name ends in `.stencilcraft`. **Save
Selection…** saves only the selected objects as a new design.

**File → Export Studio3 File…** writes a Silhouette Studio document with the
shapes, their curves, line and fill colors, the page and mat, which line
colors are cut, and three-mark registration marks. Score, text as text, images,
layers and the four-mark pattern are not written; the export lists what it
left out.

To save a design together with the materials it cuts with, open it in Send and
choose **File → Save Design and Material as .2mf…** there. Opening the `.2mf`
on another computer adds its materials and restores which layer or color cuts
with which settings. See [File formats](file-formats.md#2mf-packages).

### Exporting for Print & Cut

**File → Export Print & Cut…** saves a ZIP holding the print PDF, with the
registration marks from Page Setup, and the matching cut file. Cutline opens
it in Send's **Printed Sheet** at once. Print the `print.pdf` inside it at
**Actual size (100%)**, then cut from Send.

## 5. Send

![Send with the eight-card layout ready to cut](../screenshots/send-workspace.png)

Send has the sheet preview on the left and its settings on the right, in
three pages: **Layout**, **Printed Sheet** and **Cut Job**. Each page
collapses to a one-line summary. **View** has a shortcut for each page
(Ctrl+1 to Ctrl+3) and items that open **Cut Settings** and **More Cut
Options**.

### The sheet preview

The preview shows the sheet as it will be cut, with the arrow marking the
edge that goes into the cutter first. Above it are **Tool Path**, the preview
mode, and the zoom controls (Ctrl+=, Ctrl+-, Ctrl+0 to fit).

The preview mode is **Cut paths**, **Print PDF** or **Overlay**. Overlay shows
the cut lines over the printed artwork, which is the quickest check that the
cut file and the PDF belong together.

**Preview Options** has **Colorblind mode** and **Job details**.

Under the preview, the status area says whether the layout passed its checks,
and lists the sheet size, material, passes, any card to cover during the scan,
and the number of paths checked.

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
  layout. On the test print they were within 0.03 mm.
- **More Sheet Options** has **Measurement resolution** (150, 200 or 300
  ppi), the resolution Check PDF Marks reads the PDF at.
- **Save Paired Cut File…** saves the cut file that matches the open print
  file, and **Save Print PDF…** saves the PDF from a print ZIP.

**File → Close Print File** also closes it.

### Cut Job

#### Cutter

**Selected cutter** chooses which connected cutter gets the job. **Refresh
Cutters** looks again for USB and paired Bluetooth cutters. **Calibrate…**
opens [Calibrate Cutter](#7-calibrating-the-cutter). **Cutter model** sets the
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

![Cut Settings with Lighter first passes turned on](../screenshots/lighter-first-passes.png)

- **Tool Holder 1** and **Tool Holder 2** choose which holder the settings
  below are for. Holder 1 is on the left. Holder 2 is only on cutters that
  have it.
- **Blade** shows the tool Cutline detected in that holder. Choose another if
  the detection is wrong.
- **Material** loads a saved set of settings. The line under it says where its
  numbers come from (see [Materials](#6-materials)).
- **Force** is how hard the blade presses. Too little leaves the shape
  attached; too much scores the mat and can tear coated stock.
- **Speed** is how fast the blade moves. Slower is cleaner on thick or
  delicate stock.
- **Passes** is how many times the blade goes over every cut. Thick card often
  needs 2 to 4.
- **Lighter first passes** cuts the first passes with less force and speed.
  **Light passes** sets how many, and **Light force** and **Light speed** set
  them (Same as Force and Same as Speed use the full values). The line under
  them spells out each pass, for example "Pass 1 at force 15, speed 25; pass 2
  at force 25, speed 25." Passes stays the total.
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

While a job runs, **Pause Cut** pauses it and **Cancel Cut** stops it. A layer
with **Pause after cutting** stops after that layer until you choose Resume.
Quitting while the cutter is busy stops sending, but the cutter may finish
what it has already received.

## 6. Materials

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

### Dial In a Material

![Dial In a Material with the first test spot selected](../screenshots/material-guide.png)

**Cutter → Dial In a Material…** (or the button beside Cut Settings) turns
Send into a material test. Load a scrap of the stock. Cutline shows a grid of
numbered test spots.

1. Choose a **Test shape** and **Sample size**, and a **Test spot** (or click a
   spot in the preview).
2. Set **Cut Settings A** (and optionally **B**) for force, speed and blade
   depth. **Cut with** chooses which set the next pass uses, and **Passes to
   cut** how many passes are cut in one run.
3. Choose **Cut One Pass…**. Check the cut while the sheet is still loaded.
4. If it is close, cut another pass on the same spot. If it barely scored, add
   force or depth. Each spot records which settings were used for each pass.
5. When a spot cuts cleanly, save those settings as a material.

**Use Registration Marks** prints marks on the test sheet (**Save Marked Test
Sheet…**) and scans them, so each test lands on its printed spot. **Optional
symptom** gives advice for what the cut looks like. **Exit Material Test**
returns to the job.

The **Test-Cut Matrix** cuts one test shape for every combination of the
**Force values** and **Pass counts** you list, separated by commas. Choose
**Test Cut…** to send it.

### Tuning heavy and coated stock

These are community reports. None of them was measured with Cutline.

- On heavy stock, more passes cut cleaner than more force. One very hard pass
  embosses the back and drags the sheet.
- Tune in this order: passes, then force, then speed, then depth. Speed
  matters least.
- A printed coating is weaker than the card under it. Use Lighter first passes
  to cut the coating gently, then full passes to finish. One reported example:
  4 passes at force 10, then 3 at force 25.
- Foil needs more light passes at lower force.
- Fibers left on the back mean one more full pass.

## 7. Calibrating the cutter

Calibrate when cuts land in the same wrong place on every sheet, or come out
slightly too big or too small. First make sure the sheet was printed at 100%
and that Test Registration passes. Calibration corrects the cutter. It cannot
correct printer scaling.

Open **Cutter → Calibrate Cutter…**, the **Calibrate…** button in Send, or run
`cutline calibrate`. Cutline reads the values stored in the cutter when the
window opens. The window has three steps:

1. **Offset.** Choose **Save Sheet…** and print the calibration sheet at
   100%, not fit to page. Load it face up and choose **Cut Squares…**: the
   cutter reads the marks and cuts 8 squares, one at each printed cross. Read the rulers at each
   cross and enter how far the cuts must move: **+X** moves them right, **+Y**
   moves them down. Average the crosses, then choose **Save Offset**. The
   values are added to what the cutter already has unless **Set exact total
   instead of adding** is on.
2. **Distance.** If cuts come out the wrong size, load a plain sheet in the
   mat's top-left corner and choose **Cut Lines…**: two pairs of slits 200 mm
   apart, A and B across, 1 and 2 along. **Save Map…** saves a sheet showing
   where the slits are. Measure A to B and 1 to 2, enter them, and choose
   **Save Distance**.
3. **Check.** Cut again. Cutline writes each value into the cutter and reads
   it back before reporting success. The cutter keeps the values, so
   Silhouette Studio and other programs use them too. **Read** reads them
   again and **Reset…** sets both back to zero.

Calibration is offered on the Cameo 4, Cameo 4 Plus and Pro, Cameo 5 and 5
Plus, and Cameo 5 Alpha and Alpha Plus. Only the direction of the X offset has
been confirmed on paper, on a Cameo 4.

**Software offset** is a separate, older correction for cutters that cannot
store a calibration. It shifts every job on this computer only. Clear it once
the cutter is calibrated; Cutline warns while both are set.

## 8. Troubleshooting

**Help → Troubleshoot a Cut…** lists these problems. Each entry has a button
that opens the controls it refers to.

<a id="registration"></a>
**Registration marks won't scan**

1. Print at Actual size (100%) and line the paper edges up with the preview.
2. If dark artwork near a mark confuses the sensor, cover it with a light
   sticky note.
3. Reduce glare with diffuse light, or close the cutter lid.
4. In Printed Sheet, choose Check PDF Marks, then Test Registration.
5. If Track Enhancing is on, try once with it off.

**Registration fails on foil or glossy stock.** Reduce glare. Put clear matte
tape flat over the marks, or print the marks on opaque matte tape placed over
the stock.

**Cut is too shallow or still attached.** Check that the blade is fully seated
and a material is selected. In Dial In a Material, cut one pass and lift a
corner while the sheet is loaded. Repeat on the same spot if it is close; add
force or depth if it barely scored. Replace the blade or the mat if results
stay inconsistent.

**Cut edges are rough or the laminate ripples.** Reduce force first: too much
force tears laminate. Keep speed moderate. Check the blade tip for wear or
adhesive.

**Printed coating chips or tears at the edge.** Cut light first with Lighter
first passes, then full passes to finish.

**Fibers left on the back of the card.** Add one full pass, or raise force on
the full passes only. Replace a dull blade.

**Carriage skips during a cut.** Wait for motion to stop, then power-cycle the
cutter so it rehomes. Reduce force, speed or blade depth.

**Cuts are angled or the mat slips.** Check that both pinch rollers grip the
mat edges and the mat is against the loading guide. Cover cards near the
corner marks.

**Cut is in the wrong place.** Compare the cut file and the PDF in Overlay.
Check the paper edge and the feed arrow, and run Test Registration. If every
cut is off by the same amount, calibrate the cutter.

**Front and back are offset.** Card Maker layouts use long-edge flip. Correct
the printer's duplex alignment with Silhouette Card Maker's
[alignment guide](https://alan-cha.github.io/silhouette-card-maker/docs/offset/).
The cut cannot fix an offset between the two printed sides.

**Cards print or cut at the wrong size.** Print at 100% and measure the
distance between the marks with a ruler. Fix printer scaling before changing
the cutter's distance calibration.

**Rollers shift, skew or mark the sheet.** Turn off Track Enhancing, and check
it again after choosing a material, since some materials turn it on.

### Connection problems

- **The cutter is not listed on Linux.** Install the USB rule (Help → USB
  Access…) and reconnect the cutter. Close Silhouette Studio or any other
  program using it.
- **A Bluetooth cutter is slow to answer.** The first connection can take up
  to 40 seconds. A link that stops answering for 5 seconds is reopened
  automatically. A cutter that never answers is reported as not detected after
  about 13 seconds.
- **Check Status** reads the cutter's state, firmware and tools without moving
  anything.

### Reports

**Help → Save Debug Log…** (or `cutline debug-log`) saves recent USB,
Bluetooth and send events without restarting Cutline. For more detail, start
Cutline with `--debug` or set `CUTLINE_DEBUG=1`; verbose logs then go to
`cutline-debug.log` in the settings folder. **Help → Save Cutter Commands…**
saves the exact commands the current job would send.

## 9. The command line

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
| `import` | Reads an SVG, DXF, Studio3 or StencilCraft file and reports what is in it. |
| `presets` | Lists the materials and where their numbers come from. |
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
- Marks: `--pattern three|four`, `--mark-inset MM` or `--mark-insets LEFT TOP
  RIGHT BOTTOM`, `--mark-length`, `--mark-thickness`,
  `--manual-registration`, `--no-registration` (blank sheets only).
- Source: `--from FILE` cuts an SVG, DXF, Studio3, StencilCraft, `.2mf` or
  print ZIP. Without it, `cut` uses the card layout. `--color` cuts one line
  color.
- Settings: `--preset NAME`, `--force`, `--speed`, `--passes`, `--depth`,
  `--holder`, `--light-passes`, `--light-force`, `--light-speed`, and the More
  Cut Options settings under their own names.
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

## 10. Files and folders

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
| Silhouette Studio `.studio3` | Design, Send | Design (Export Studio3 File…) |
| StencilCraft `.stencilcraft` | Design, Send | Design (Save As) |
| `.2mf` package | Design, Send | Send (Save Design and Material as .2mf…) |
| Print ZIP (PDF with cut file) | Printed Sheet | Design (Export Print & Cut…) |
| Silhouette material table (`condition.csv`) | File → Import Materials… | |

The details of each format, and what is left out of each, are in
[File formats](file-formats.md).

## 11. What has been tested

Cutline has been used on one Silhouette Cameo 4, over USB and Bluetooth.
Registered Print & Cut card sheets, two-holder jobs, perforated lines, Cut
Edge, Pause after cutting, Software Overcut, Track Enhancing, and Pause and
Cancel have all been cut on it. A Cameo 3 user has reported a registered cut
over USB. Every other model builds and passes the job checks offline, but has
not cut anything with Cutline.

Things that pass the checks but have not been used for a physical cut include
kerf compensation, layered designs with per-layer materials, marks 3.5 mm or
less from the paper edge, separate mark insets, the four-mark pattern, Point Overcut, and every material
that is not Silhouette's own. [Status](status.md) keeps the full list with
dates, and the [Silhouette Studio parity chart](studio-parity.md) compares
each feature with Silhouette Studio.
