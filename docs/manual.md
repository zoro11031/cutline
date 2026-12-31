# Cutline manual

Cutline sends cut jobs to Silhouette cutting machines such as the Cameo 4. Its
primary workflow is Print & Cut: you print a sheet of cards or stickers on a
printer, and the cutter reads printed registration marks to cut around each
item. You can also draw designs and cut them from paper, card stock, or vinyl.

This manual covers common tasks in order. To look up a single setting inside
Cutline, open **Help → Glossary**, which includes a search box. The
[reference](reference.md) lists every menu, control, and command-line option.

## Contents

1. [Terms used in this manual](#1-terms-used-in-this-manual)
2. [Requirements](#2-requirements)
3. [Install Cutline](#3-install-cutline)
4. [Connect a cutter](#4-connect-a-cutter)
5. [Workspace tour](#5-workspace-tour)
6. [Print & Cut a sheet of cards](#6-print--cut-a-sheet-of-cards)
7. [Find material settings](#7-find-material-settings)
8. [Make a design](#8-make-a-design)
9. [Troubleshooting](#9-troubleshooting)
10. [Calibrate the cutter](#10-calibrate-the-cutter)
11. [Files, presets, and the command line](#11-files-presets-and-the-command-line)
12. [Tested hardware and limits](#12-tested-hardware-and-limits)

## 1. Terms used in this manual

| Term | Meaning |
|---|---|
| Cutter | The Silhouette machine that cuts the sheet. |
| Mat | The adhesive sheet that holds the paper during cutting. |
| Registration marks | Three small printed marks near the corners of a Print & Cut sheet (four on the Cameo 5 Alpha). The optical sensor reads them to locate the printed artwork. |
| Material | A saved set of cut settings for one stock. |
| Force | How hard the blade presses into the stock. |
| Speed | How fast the blade moves along each path. |
| Passes | How many times the blade follows each cut path. |
| Blade depth | How far the blade tip extends. An AutoBlade adjusts depth automatically; other blades are set by hand. |

## 2. Requirements

- A Silhouette cutter. Cutline has been tested on a Cameo 4 and reported
  working on a Cameo 3 and a Cameo 5 Alpha. See [Tested hardware and limits](#12-tested-hardware-and-limits).
- A cutting mat that fits the cutter.
- A printer, for Print & Cut jobs.
- Paper or card stock, plus scrap pieces of the same stock for test cuts.
- A computer running Linux, Windows 10 (version 1903 or later), or Windows 11.

## 3. Install Cutline

Download Cutline from the
[releases page](https://github.com/zoro11031/cutline/releases). This fork's
Windows installers are the prereleases tagged `fork-v…`. The others are
upstream's, as are the Linux AppImage, Flatpak, and RPM.

### Windows

Download the `Setup.exe` installer and run it. Cutline appears in the Start
menu. The Windows build is experimental. Close Silhouette Studio before using
the cutter in Cutline because only one program can open the USB connection at
a time. To update later, choose **Help → Check for Updates…**.

### Linux

Download the AppImage, mark it executable, and run it. A Flatpak build is also
available. Grant USB access to the cutter before connecting:

1. Choose **Help → USB Access…**.
2. Enter your password when prompted. In the Flatpak build, Cutline displays a
   terminal command; copy and run that command in a terminal.
3. Unplug the cutter and plug it back in.

RPM and Arch packages are described in [Packaging](packaging.md).

## 4. Connect a cutter

### USB

Plug in the cutter and turn it on. Cutline detects it and lists it under
**Selected cutter** in the **Cut Job** step of the **Send** tab. If the cutter
does not appear, choose **Cutter → Refresh Cutters**.

### Bluetooth on Linux

Turn on Bluetooth on the cutter and choose **Cutter → Scan for Cutters**. The
scan takes about 13 seconds. Select the cutter in **Selected cutter**. Pairing
uses no PIN. The first connection can take up to 40 seconds.

### Bluetooth on Windows

Pair the cutter in Windows Settings, then choose **Cutter → Refresh Cutters**.

### Verify the connection

Choose **Cutter → Check Status**. Cutline reads the cutter state and loaded
tools without moving the carriage.

## 5. Workspace tour

Cutline opens with **Send** selected in the dock on the right. The sheet
preview covers the drawing canvas. To draw or edit, choose **Properties**
or **Layers** beside **Send**. The preview disappears and the design panels
return below those tabs.

Choose **Send** (Ctrl+F2) again to review the design before cutting. This does
not start the cutter.

![Send with the eight-card layout ready to cut](../screenshots/send-workspace.png)

In **Send**, choose one of three steps. Their one-line summaries stay visible
above the settings:

- Layout (Ctrl+1) selects the card layout or an opened cut file, sheet size,
  card size, layout engine, and registration marks.
- Printed Sheet (Ctrl+2) opens the printed PDF or print ZIP and checks its
  registration marks.
- Cut Job (Ctrl+3) selects the cutter, **Send By** mode, **Cut Settings**,
  **More Cut Options**, registration options, and send controls.

At the top of **Send** are **Tool Path** and **Options**. With a print PDF open,
the preview mode selector (**Cut paths**, **Print PDF**, or **Overlay**) appears
below them. The summary near the bottom of **Send** displays job check results,
sheet size, material, pass count, any card to cover during scanning, and the
checked path count.

For a guided checklist of a first cut, choose **Help → Setup Guide**. It tracks
completed steps and links directly to each next action.

### Tool Path preview

Choose **Tool Path** at the top of **Send** to inspect the command stream
Cutline will send. It draws each cut in sequence and shows lifted travel moves
between cuts.

- Press **Play** to animate the path at 0.25× to 16× viewing speed, or drag the
  scrubber to jump to any point. Viewing speed is 100 mm of movement per second
  at 1× and does not represent real cut duration.
- Use **Color tool path by** to color cuts by order, by pass, or by tool and
  settings. Click a swatch in the legend to hide or show that group.
- Toggle **Travel** to show or hide blade-up moves. A crosshair marks the tool
  while the blade is down; a triangle marks it while lifted.
- When **Point Overcut** is enabled, the view draws start and end extensions
  and rings each corner of 30° or more. This drawing reflects Cutline's
  interpretation of the setting and has not been verified against a physical
  cut.

## 6. Print & Cut a sheet of cards

Cutline starts with an eight-card layout (63 × 88 mm playing cards) on Letter
or A4 in landscape orientation with three registration marks.

### 1. Get a print file

Obtain a PDF whose cards match the expected layout positions:

- Use a tool that generates Silhouette Card Maker layouts, or
- Build the sheet in Design and choose **File → Export Print & Cut…** (see
  [Make a design](#8-make-a-design)).

Expected outcome: you have a print PDF (or a print ZIP containing `print.pdf`
and its matching cut file).

### 2. Print the sheet

Print the PDF at **Actual size** or **100%**. Disable "Fit to page" and every
other scaling option, because scaling shifts the registration marks and causes
every cut to miss. For double-sided printing, print registration marks on the
front side only.

Expected outcome: a printed sheet whose mark spacing matches the PDF.

### 3. Check the print file

1. Open **Send**. The eight-card layout is loaded by default.
2. In **Layout**, confirm that sheet size, orientation, and card size match the
   printed sheet.
3. In **Printed Sheet**, choose **Open Print File…** and select the PDF or
   print ZIP you printed.
4. Choose **Check PDF Marks**. Cutline measures the marks in the PDF and
   reports whether they match the layout. Each mark on the sheet gets a tick
   if it matches or an exclamation mark if it is missing or out of place.
5. Set the preview mode at the top of **Send** to **Overlay**. Check that each
   cut outline sits directly on its printed card.

![A printed sheet checked against the layout](../screenshots/sheet-alignment.png)

Expected outcome: **Check PDF Marks** confirms alignment, and cut lines match
the printed artwork in **Overlay**.

### 4. Choose the cutter and material

1. In **Cut Job**, choose your machine under **Selected cutter**.
2. Under **Cut Settings**, select a **Material**. If you have not tested this
   stock before, follow [Find material settings](#7-find-material-settings).
3. If your design uses multiple line colors, fill colors, or layers, pick the
   matching **Send By** mode (**Standard**, **Line**, **Fill**, or **Layer**)
   and review each group's material, tool holder, and send order.
4. If you need settings such as kerf compensation, **Software Overcut**,
   **Point Overcut**, **Seam Overcut**, **Cut Order Sorting**, **Sort Interior
   Contours First**, **Delicate Media Path**, **Pass order**, **Alternate pass
   direction**, **Cutting mat**, **After cutting**, **Feed Distance**, **Weed
   Settings**, or **Connection**, expand **More Cut Options**. See
   [More Cut Options](reference.md#more-cut-options) in the reference for each
   field.

Expected outcome: the target cutter and material are selected, and the summary
in **Send** displays **Layout checked**.

### 5. Load the sheet

1. Place the printed sheet face up in the top-left corner of the cutting mat.
2. Load the mat into the cutter with the edge shown by the preview feed arrow
   entering first.
3. Check the summary in **Send**. If it displays
   `Cover card N with a sticky note during the scan (next to the bottom-left mark).`,
   place a light-colored sticky note over that card before scanning (the GTK
   frontend also tints that card amber). Remove the note after the scan
   finishes.

Expected outcome: the sheet is flat, aligned to the top-left grid corner, and
both pinch rollers grip the mat edges.

### 6. Test, then cut

1. Choose **Test Registration**. The cutter reads the registration marks
   without cutting. If scanning fails, see
   [Registration marks won't scan](#registration-marks-wont-scan).
2. Optionally choose **Corner Test Cut…** (also available under **Cutter →
   Corner Test Cut…**) to cut one 3 mm square in a clear corner using the
   current registration and settings.
3. Choose **Send to Cutter**, review the summary dialog, and confirm.
4. To interrupt a running job, choose **Pause Cut** or **Cancel Cut**.
5. When the job finishes, unload the mat and remove the cut cards.

Expected outcome: Cutline checks the generated command stream before sending.
If any check fails, the job is refused and the message names the failing check.

## 7. Find material settings

Settings that cut one card stock cleanly can leave another stock attached or
score into the mat. Test on a scrap piece of the same stock before cutting a
full sheet.

### Start with a saved material

Cutline bundles Silhouette Studio's material table. The default material,
**Silhouette starting point**, comes from the Silhouette Card Maker guide and
provides a baseline for card stock. The line under **Material** reports the
source of each preset's numbers.

### Dial In a Material

![Dial In a Material with the first test spot selected](../screenshots/material-guide.png)

**Dial In a Material** cuts small test shapes on a scrap sheet, one pass at a
time, so you can verify when the blade cuts cleanly through.

1. Choose **Cutter → Dial In a Material…**.
2. Place a scrap of your stock on the mat and load it.
3. Select a test spot in the preview.
4. Check **Cut Settings A** (and optionally **Cut Settings B** for a two-stage
   test, such as gentle first passes followed by full-force passes). Cut
   Settings A starts at the Silhouette starting point values.
5. Set **Passes to cut** if you want more than one pass per run, then choose
   **Cut One Pass…**. Leave the mat loaded.
6. Lift a corner of the cut shape with a fingernail or pick:
   - If the shape lifts cleanly, stop and keep those settings.
   - If it remains attached, run **Cut One Pass…** again on the same spot.
   - If it barely marked the stock, raise force in **Cut Settings A** slightly
     and test a new spot.
   - If a run fails to cut or completes without updating the counter, use
     **Retry Spot** or **Count Pass**.
7. When a spot cuts cleanly, choose **Use Tested Settings…**. Cutline copies
   each run of identical settings into **Staged Passes** (`Stage 1`,
   `Stage 2`, ...) in the order tested, and prompts for a material name. Enter
   the stock name and choose **Save Preset**.
8. Choose **Exit Material Test** to return to the job.

Expand **Test Options** to access additional controls:

- Test sheet options include **Use Registration Marks**, **Save Marked Test
  Sheet…**, and **New Test Sheet**.
- **Passes by spot** records pass history for each spot.
- **Troubleshooting** contains the **Optional symptom** list, which displays
  adjustment advice for a given cut result.
- **Test-Cut Matrix** runs a grid of force and pass combinations.

### Staged Passes and notes for coated stock

The following notes come from community reports and were not measured in
Cutline:

- Additional passes tend to cut cleaner than higher force. Excessive force can
  dent the back edge and drag the sheet.
- Change one parameter at a time: passes first, then force, then speed, then
  blade depth.
- Printed or laminated surfaces can chip under full initial force. In
  **Cut Settings**, add an initial stage in **Staged Passes** (`Stage 1`)
  with lower force to score the surface, then a later stage with higher force
  to cut through. Leave **Allow different blade depths (advanced)** off unless
  you specifically need to test depth changes between passes; set blade depth
  for the stock and adjust force and speed first.
- Fibers remaining on the back of the card usually indicate one more pass is
  needed on the final stage.

## 8. Make a design

![Design with the eight-card sheet and one card selected](../screenshots/design-workspace.png)

Choose **Properties** or **Layers** to draw your own shapes. To change a
layout from **Send**, choose **Layout → Edit in Design**.

### Draw and edit

- Choose a shape tool on the left toolbar (such as Rectangle or Ellipse) and
  drag on the page.
- Choose the **Type** tool and click on the page to add text.
- Choose the **Select** tool to move or resize objects.
- Press Ctrl+Z to undo.

The **Properties** panel on the right displays settings for the selected
object. **Action** determines how the cutter treats the object:

- Cut cuts through the stock along the path.
- Score groups the path separately so it can use lighter settings for fold
  lines.
- None prints the object without cutting it.

Click a section heading with an arrow in a panel to fold that section away, and
click it again to bring it back. From the keyboard, press Tab to reach the heading and
Space to fold it. Sections stay folded until you close Cutline.

### Add images and trace stickers

Choose **Image → Place Image…** to insert a PNG, JPEG, WebP, BMP, TIFF, or GIF
file. Placed images print without being cut.

To cut around an image, select it and choose **Image → Trace and Bleed…**.
Cutline creates a cut outline around the image and extends the printed edge
slightly past the cut line to avoid white borders from small alignment shifts.

### Open and import other files

**File → Open…** opens Cutline designs (`.scc-template`), `.2mf` packages,
SVG, DXF, PDF, Silhouette Studio (`.studio3`), Ai, EPS, ROBO Master
(`.gsd`), StencilCraft (`.stencilcraft`), and embroidery (PES, DST, EXP, JEF, XXX) files. When importing
an SVG, Cutline reports the scale it used; verify dimensions before cutting.

An embroidery file opens with one layer per thread color, and every stitch is a
line to cut. For an applique, keep the placement line and delete the layers with
the tack-down and satin stitches.

### Layers

Every object belongs to a layer in the **Layers** tab beside **Properties**.
Double-click a layer to open **Layer Options**, where you can assign a
**Material**, **Tool Holder**, **Cut Edge**, **Pause after cutting**, or
per-layer force, speed, blade depth, and pass overrides.

Layers apply in Send when **Send By** is set to **Layer**. See
[Layers](reference.md#layers) in the reference for all layer options.

### Export for Print & Cut or cut without printing

For Print & Cut:

1. Choose **File → Page Setup…** and verify the page size and that
   **Registration Marks** are enabled.
2. Choose **File → Export Print & Cut…**. Cutline saves a print ZIP and opens
   it in Send.
3. Print `print.pdf` from inside the ZIP at **Actual size (100%)**.
4. Continue from
   [Choose the cutter and material](#4-choose-the-cutter-and-material).

For a design larger than one sheet, choose **File → Tile Design…**. See
[Tiling a large design](reference.md#tiling-a-large-design).

For cut-only jobs such as vinyl, choose **Review in Send**, select the
material, and choose **Send to Cutter**. To cut the job several times on one
sheet, choose **Matrix Copy…** under **What to cut** first. To save material,
choose **Nest Job…**, which packs the objects onto the sheet. See
[Layout](reference.md#layout).

## 9. Troubleshooting

Choose **Help → Troubleshoot a Cut…** inside Cutline to view these symptoms
with buttons that open the corresponding controls.

### Registration marks won't scan

1. Confirm the sheet was printed at Actual size (100%) and aligns to the
   preview edges.
2. Cover dark artwork near a mark with a light-colored sticky note.
3. Reduce glare with diffuse lighting or close the cutter lid.
4. In **Printed Sheet**, choose **Check PDF Marks**. Then run **Test
   Registration** in **Cut Job**.
5. If **Track Enhancing** is enabled in **Cut Settings**, try once with it
   turned off.

### Registration fails on foil or glossy stock

1. Reduce glare by closing the lid or using indirect lighting.
2. Apply clear matte tape flat over each registration mark to reduce
   reflections.
3. If needed, print the marks on opaque matte tape placed over the stock.
4. Run **Test Registration** with the sheet loaded.

### Cut is too shallow or still attached

1. Confirm the blade is fully seated and a material preset is selected.
2. Run [Dial In a Material](#dial-in-a-material), cut one pass, and lift a
   corner while the sheet stays loaded.
3. If the cut is close, run another pass on the same spot. If it barely marked
   the stock, increase force or depth.
4. If results vary unpredictably, replace the blade or cutting mat.

### Cut edges are rough or laminate ripples

1. Lower force first on a fresh test spot, because excess force tears laminate.
2. Keep speed moderate.
3. If the cleaner cut stays attached, add a pass on that spot.
4. Inspect the blade tip for wear or adhesive buildup.

### Printed coating chips or tears at the edge

1. Cut gently on the first pass because the printed coating is weaker than the
   card core.
2. In **Dial In a Material**, test light **Cut Settings A** followed by full
   **Cut Settings B**.
3. In **Cut Settings**, configure **Staged Passes** with a gentle `Stage 1`
   followed by a higher-force final stage.

### Fibers left on the back of the card

1. Add one pass to the final stage, or increase force slightly on the final
   stage only while keeping earlier stages low.
2. Trim stray fibers with a hobby knife.
3. Replace the blade if dull cuts persist.

### Carriage skips or grinds during a cut

1. Wait for motion to stop, then power-cycle the cutter so it rehomes.
2. Lower force or speed on a fresh test spot.
3. Lower blade depth to the minimum exposure needed for the stock.
4. Add a pass if the lighter cut stays attached.

### Cuts are angled or the mat slips

1. Stop the job and confirm both pinch rollers grip the mat edges.
2. Align the mat against the cutter loading guide.
3. Cover cards near corner marks so the sensor does not mistake dark artwork
   for a mark.
4. If the carriage skipped, power-cycle after motion stops to rehome.
5. Try turning **Track Enhancing** off in **Cut Settings**.

### Cut is in the wrong place

1. Confirm the cut file matches the PDF in **Overlay** preview.
2. Check paper alignment at the top-left corner and confirm the feed arrow edge
   went in first.
3. Run **Test Registration** again.
4. If every cut is shifted by the same amount on every sheet, follow
   [Calibrate the cutter](#10-calibrate-the-cutter).
5. Try turning **Track Enhancing** off in **Cut Settings**.

### Front and back do not line up

Front-to-back offset is a printing issue and cannot be fixed by cutting. Check
that duplex printing uses long-edge flip for Card Maker layouts, and follow
Silhouette Card Maker's
[alignment guide](https://alan-cha.github.io/silhouette-card-maker/docs/offset/).

### Cards print or cut at the wrong size

1. Print at Actual size (100%) and confirm the selected sheet size matches.
2. Measure the distance between two printed marks in both directions with a
   ruler and compare against the PDF.
3. Fix printer scaling before changing cutter calibration.
4. If printed dimensions are exact and cuts remain scaled, use **Wrong size?
   Adjust distance** in [Calibrate the cutter](#10-calibrate-the-cutter).

### Laminate lifts or the sheet curls

1. Test pouches on offcuts with different heat and speed settings.
2. If layers lift, raise heat slightly or pass the pouch through the laminator
   twice.
3. If the sheet curls, reduce heat and cool flat under a heavy book.

### Rollers shift, skew, or mark the sheet

1. Turn off **Track Enhancing** in **Cut Settings** and retry.
2. Keep it enabled only if the mat slips without it.
3. Re-check **Track Enhancing** after switching materials, because some presets
   enable it.

### Cutter is not listed

- On Linux, choose **Help → USB Access…**, then unplug and reconnect the
  cutter.
- Close Silhouette Studio and any other program using the cutter.
- Choose **Cutter → Refresh Cutters**.

### Collect a debug report

When reporting a problem, choose **Help → Save Debug Log…** and attach the
saved file. It contains recent USB, Bluetooth, and job events.

## 10. Calibrate the cutter

Calibrate only when cuts miss by the same offset on every sheet, or come out
slightly larger or smaller than printed dimensions. Confirm first that the
sheet printed at 100% and **Test Registration** succeeds. Calibration cannot
correct a scaled printout.

Choose **Cutter → Calibrate Cutter…** to open the calibration dialog.

### Offset adjustment

1. Choose **Save Sheet…** and print the calibration sheet at 100%.
2. Place the sheet face up on the mat, load it, and choose **Cut Squares…**.
   The cutter reads the marks and cuts 8 small squares over the printed crosses.
3. Measure how far each cut needs to move to land on its cross and enter the
   average values:
   - Positive **X (mm)** moves cuts right; negative moves them left.
   - Positive **Y (mm)** moves cuts down; negative moves them up.
   - By default, entered values are added to the stored offset. Turn on
     **Replace stored total** to replace the stored offset directly.
4. Choose **Save Hardware Offset**.

### Distance adjustment

If cuts come out the wrong size even after confirming a 100% printout, expand
**Wrong size? Adjust distance**:

1. Place a plain sheet in the top-left corner of the mat and choose **Cut
   Lines…**. Optionally choose **Save Map…** to save a reference map showing
   where the slits are (do not cut the map).
2. Measure the two 200 mm intervals and enter them in **A to B (mm)** and
   **1 to 2 (mm)**.
3. Choose **Save Distance**. This replaces the stored distances, so enter
   measurements taken with no adjustment stored. Saving 200 mm clears them.
4. If lines cut again with the adjustment stored are still off, enter the new
   measurements under **Still off? Add an adjusted measurement** and choose
   **Add to Distance**.

The cutter stores offset and distance values internally, so Silhouette Studio
shares them. Use **Reset…** to clear both values back to zero.

After saving, cut a test sheet again to confirm the result.

## 11. Files, presets, and the command line

| Item | Location |
|---|---|
| Settings, materials, and debug log | `~/.config/cutline/` on Linux, `%LOCALAPPDATA%\Cutline` on Windows. `CUTLINE_CONFIG` overrides this folder. |
| Cutline designs | Saved wherever you choose, ending in `.scc-template`. |
| Design library | `library` inside the settings folder. Manage and back it up in **Design** via **File → Library…** (Ctrl+L) → **Back Up…**. |

To transfer a design together with its materials to another computer, open it
in Send and choose **File → Save Design and Material as .2mf…**. To transfer
presets alone, choose **File → Export Presets…**, select the presets to copy,
and open the exported file on the target computer with **File → Import
Presets…**. Imported presets are treated as untested until marked tested.

Every Cutline action can also run from the command line (`cutline cut
--dry-run`, `cutline status`, `cutline check-sheet`, `cutline calibrate`). All
CLI commands run through the same job builder and checks as the desktop
windows. See [The command line](reference.md#5-the-command-line) in the
reference.

## 12. Tested hardware and limits

Cutline has been used physically on one Silhouette Cameo 4 over USB and
Bluetooth (firmware 1.05 and 1.20):

- Registration-only mark scan over USB completed in 14.51 s (2026-11-17).
- Registered Print & Cut card sheets and two-tool jobs cut over USB (reported
  by the operator, 2026-11-24). Cuts landed slightly off-center; the offset
  was observed, not measured.
- Track Enhancing, Pause Cut, Cancel Cut, and Bluetooth cutting tested on the
  Cameo 4 (reported by the operator, 2026-11-25).
- Hardware calibration storage (`TB72`, `FB`) read back matching values over
  USB (firmware 1.20, 2026-11-29). On paper (2026-12-04), storing `X -0.50 mm`
  (`TB72,0,-10`) shifted cut borders further left. Y offset, the calibration
  squares sheet, and Distance Adjustment (`FB`) have not been tested on paper.
- Perforated lines, Cut Edge, Pause after cutting, and Software Overcut tested
  on plain paper with an AutoBlade at depth 3, force 20 (2026-12-10). Software
  Overcut has not yet been tested on a registered card sheet.

One Cameo 3 owner reported a successful registered Print & Cut over USB
(2026-12-10). Cutline version, firmware, cut settings, and cut accuracy were
not reported.

On a Cameo 5 Alpha, an operator reported a mark scan with a **Scan start
offset** and cuts at different AutoBlade depths over Bluetooth (2026-12-13 to
2026-12-16). Firmware and cut accuracy were not reported.

Other Silhouette models pass Cutline's stream checks, but have not been used to
cut physically. Test on scrap stock first. See [Status](status.md) for the full
record of verified and untested items.
