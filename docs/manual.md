# Cutline manual

Cutline sends cut jobs to a Silhouette cutting machine, such as a Cameo 4.
Its main job is **Print & Cut**: you print a sheet of cards or stickers on
your own printer, and the cutter cuts around each one. You can also draw your
own designs and cut them from paper, card or vinyl.

This manual walks through the common tasks in order. To look up a single
setting, use **Help → Glossary** inside Cutline. It explains every setting
and has a search box. The [reference](reference.md) lists every menu and
control.

## Contents

1. [Words used in this manual](#1-words-used-in-this-manual)
2. [What you need](#2-what-you-need)
3. [Install Cutline](#3-install-cutline)
4. [Connect the cutter](#4-connect-the-cutter)
5. [Design and the Send tab](#5-design-and-the-send-tab)
6. [Cut a sheet of cards](#6-cut-a-sheet-of-cards)
7. [Find the right settings for your paper](#7-find-the-right-settings-for-your-paper)
8. [Make your own design](#8-make-your-own-design)
9. [When something goes wrong](#9-when-something-goes-wrong)
10. [When cuts land in the wrong place](#10-when-cuts-land-in-the-wrong-place)
11. [Where Cutline keeps your files](#11-where-cutline-keeps-your-files)
12. [What has been tested](#12-what-has-been-tested)

## 1. Words used in this manual

| Word | Meaning |
|---|---|
| Cutter | The Silhouette machine that does the cutting. |
| Mat | The sticky sheet that holds your paper while it goes through the cutter. |
| Registration marks | Three small printed marks near the corners of a Print & Cut sheet. The cutter finds them with a light sensor, so it knows where the printed artwork is. |
| Material | A saved set of cut settings for one kind of paper or card. |
| Force | How hard the blade presses down. |
| Speed | How fast the blade moves. |
| Passes | How many times the blade goes over each cut. Thick card needs more than one. |
| Blade depth | How far the blade sticks out. Only an AutoBlade sets this by itself; other blades are set by hand. |

## 2. What you need

- A Silhouette cutter. Cutline has been used on a Cameo 4. Other models are
  listed in [What has been tested](#12-what-has-been-tested).
- A cutting mat that fits the cutter.
- A printer, for Print & Cut.
- Paper or card. Keep some scrap of the same stock for test cuts.
- A computer running Linux or Windows 10 (version 1903 or later) or 11.

## 3. Install Cutline

Download the Windows installer from this fork's
[releases page](https://github.com/CircuitBoardGames/cutline/releases). The
Linux AppImage and Flatpak are on
[upstream's releases](https://github.com/zoro11031/cutline/releases).

**Windows.** Download the file that ends in `Setup.exe` and run it. Cutline
appears in the Start menu. The Windows version is experimental. Close
Silhouette Studio before you use the cutter in Cutline, because only one
program can use the cutter over USB at a time. To update later, choose
**Help → Check for Updates…**.

**Linux.** Download the AppImage, make it executable, and run it. A Flatpak
is also offered. Then let Cutline use the USB port:

1. Choose **Help → USB Access…**.
2. Enter your password if asked. In the Flatpak, Cutline shows a command
   instead; copy it into a terminal and run it.
3. Unplug the cutter and plug it in again.

Other ways to install, such as RPM and Arch packages, are in
[Packaging](packaging.md).

## 4. Connect the cutter

**USB.** Plug the cutter in and turn it on. On the **Send** tab, choose
**Cut Job** and look under **Selected cutter**. If the cutter does not
appear, choose **Cutter → Refresh Cutters**.

**Bluetooth (Linux).** Turn on the cutter's Bluetooth and choose **Cutter →
Scan for Cutters**. The search takes about 13 seconds. Pick the cutter in
**Selected cutter**. Pairing needs no PIN. The first connection can take up to
40 seconds.

**Bluetooth (Windows).** Pair the cutter in Windows Settings first, then
choose **Cutter → Refresh Cutters**.

To check the connection, choose **Cutter → Check Status**. It reads the
cutter's state and which tools are loaded, and does not move anything.

## 5. Design and the Send tab

Cutline opens with **Send** selected in the dock on the right. The sheet
preview covers the drawing canvas. To draw or edit, choose **Properties**
or **Layers** beside **Send**. The preview disappears and the design panels
return below those tabs.

Choose **Send** again to review the design before cutting. This does not
start the cutter.

![Send with the eight-card layout ready to cut](../screenshots/send-workspace.png)

In **Send**, choose one of three pages of settings:

- **Layout**: what to cut, the sheet size and the card size.
- **Printed Sheet**: the PDF you printed.
- **Cut Job**: the cutter and the cut settings.

For a guided start, choose **Help → Setup Guide**. It lists the steps for a
first cut, marks the ones that are done, and takes you to the next one.

## 6. Cut a sheet of cards

Cutline starts with a layout for eight standard playing cards (63 × 88 mm)
on a Letter or A4 sheet, turned sideways (landscape), with three registration
marks.

### Get a print file

You need a PDF with your cards placed where Cutline expects them. Either:

- make it with a tool that produces Silhouette Card Maker layouts, or
- make the sheet in Design and choose **File → Export Print & Cut…** (see
  [Make your own design](#8-make-your-own-design)).

### Print the sheet

Print the PDF at **Actual size** or **100%**. Do not use "Fit to page" or any
other scaling. Scaling moves the registration marks, and every cut will miss.
If you print on both sides, the marks are on the front only.

### Check the print file

1. Open **Send**. The card layout is already loaded.
2. On the **Layout** page, check that the sheet size, orientation and card
   size match what you printed.
3. On the **Printed Sheet** page, choose **Open Print File…** and pick the
   PDF you printed.
4. Choose **Check PDF Marks**. Cutline measures the marks in the PDF and says
   whether they match the layout.
5. Set the preview mode at the top of **Send** to **Overlay**. The cut lines
   appear on top of the printed cards. Each cut line should sit on its card.

![A printed sheet checked against the layout](../screenshots/sheet-alignment.png)

### Choose the cutter and the material

1. On the **Cut Job** page, pick your cutter in **Selected cutter**.
2. Under **Cut Settings**, pick a **Material**. If you have not cut this
   stock before, find its settings first: see
   [Find the right settings for your paper](#7-find-the-right-settings-for-your-paper).

### Load the sheet

1. Put the printed sheet on the mat, face up, in the top-left corner.
2. Load the mat into the cutter. The arrow in the preview shows which edge
   goes in first.
3. If the preview marks a card **Cover during scan**, put a light-colored
   sticky note over that card. Dark artwork near a mark can confuse the
   sensor. Remove the note after the scan.

### Test, then cut

1. Choose **Test Registration**. The cutter looks for the three marks and
   cuts nothing. If it cannot find them, see
   [The marks won't scan](#the-marks-wont-scan).
2. Choose **Send to Cutter**. Read the summary and confirm.
3. To stop, choose **Pause Cut** or **Cancel Cut**.
4. When the cutter has finished, unload the mat and peel the cards off.

Before any job is sent, Cutline checks it. The summary in **Send** says
**Layout checked** when every check passed. If a check fails, the job is not
sent, and the message names the problem.

## 7. Find the right settings for your paper

Every stock cuts differently. Settings that cut one card cleanly can leave
another one attached or cut into the mat. Test on a scrap of the same stock
before you cut a full sheet.

### Start with a saved material

Cutline includes Silhouette's own materials. The default, **Silhouette
starting point**, comes from the Silhouette Card Maker guide and is a
reasonable first try for card stock. The line under **Material** says where
the numbers came from.

### Dial In a Material

![Dial In a Material with the first test spot selected](../screenshots/material-guide.png)

This test cuts small shapes on a scrap, one pass at a time, so you can see
when the cut goes all the way through.

1. Choose **Cutter → Dial In a Material…**.
2. Put a scrap of your stock on the mat and load it.
3. Pick a test spot in the preview.
4. Check **Cut Settings A**. It starts at the Silhouette starting point
   values for force, speed and blade depth.
5. Choose **Cut One Pass…**. Do not unload the mat.
6. Check the cut. Lift a corner of the shape with a fingernail or a pick.
   - It came out cleanly: stop. Those settings work.
   - It is still attached: choose **Cut One Pass…** again on the same spot.
   - It barely marked the stock: raise the force in Cut Settings A a
     little and try a new spot.
7. When a spot cuts cleanly, choose **Use Tested Settings…**. Cutline copies
   each run of identical settings into **Pass layers**, in the order tested.
   Enter the name of your card stock and choose **Save Preset**.
8. Choose **Exit Material Test** to go back to your job.

The **Optional symptom** list gives advice for what the cut looks like, such
as a rough edge or fibers left on the back.

### Tips for thick or coated card

These tips come from other users. They were not measured with Cutline.

- More passes cut cleaner than more force. One very hard pass can dent the
  back and drag the sheet.
- Change one thing at a time: passes first, then force, then speed, then
  depth.
- A printed or laminated surface can chip. In **Cut Settings → Pass layers**,
  set a gentle first layer to score the surface. Add a layer with more
  force to cut through. Check the total before sending.
- Fibers left on the back of the card mean one more full pass is needed.

## 8. Make your own design

![Design with the eight-card sheet and one card selected](../screenshots/design-workspace.png)

Choose **Properties** or **Layers** to draw your own shapes. To change a
layout from **Send**, choose **Layout → Edit in Design**.

### Draw and edit

- The tools are on the left. Choose a shape tool, such as Rectangle or
  Ellipse, and drag on the page.
- To add text, choose the **Type** tool and click on the page.
- To move or resize something, choose the **Select** tool, click the object,
  and drag it or its corners.
- To undo a mistake, press Ctrl+Z.

**Properties**, on the right, shows the settings of the selected object. Its
**Action** decides what the cutter does with it:

- **Cut**: the blade cuts through along the line.
- **Score**: the line is cut on its own, so it can use lighter settings
  that mark it without cutting through, for example for a fold.
- **None**: the object is printed and not cut.

### Add pictures

Choose **Image → Place Image…** to add a picture file. Pictures are printed,
not cut.

To cut around a picture, as for a sticker, select it and choose **Image →
Trace and Bleed…**. Cutline draws a cut line around the outside of the
picture and extends the printed edge slightly past the cut line, so a small
shift in the cut does not leave a white border.

### Open other files

**File → Open…** opens SVG, DXF, PDF, Silhouette Studio (`.studio3`) and
other design files. When Cutline opens an SVG, it reports the scale it used.
Check that the size is right before you cut.

### Print and cut your design

1. Choose **File → Page Setup…** and check the page size and that
   **Registration Marks** are turned on.
2. Choose **File → Export Print & Cut…**. Cutline saves a ZIP file and opens
   it in Send.
3. Print the `print.pdf` inside the ZIP at **Actual size (100%)**.
4. Continue from [Choose the cutter and the material](#choose-the-cutter-and-the-material).

To cut a design with no printing, such as vinyl, choose **Review in Send**,
then pick the material and choose **Send to Cutter**.

### Layers

Layers let different parts of a design cut with different settings, for
example a light score line and a full cut. See [Layers](reference.md#layers)
in the reference.

## 9. When something goes wrong

**Help → Troubleshoot a Cut…** lists these problems inside Cutline, with a
button that opens the controls each one refers to.

### The marks won't scan

1. Check that you printed at Actual size (100%).
2. Line the paper up with the top-left corner of the mat.
3. Cover dark artwork near a mark with a light sticky note.
4. Reduce glare: avoid bright direct light, or close the cutter's lid.
5. On the **Cut Job** page, try once with **Track Enhancing** turned off.
6. On glossy or foil stock, put clear matte tape flat over each mark.

### The cut does not go all the way through

Check that the blade is seated properly and that a material is chosen. Then
use [Dial In a Material](#dial-in-a-material) to find settings that cut
through. If results keep changing, the blade or the mat may be worn.

### The edges are rough or torn

Lower the force first. Too much force tears the surface. Check the blade for
wear or stuck adhesive.

### The cuts are in the wrong place

1. Set the preview to **Overlay** and check that the cut lines sit on the
   printed cards.
2. Check that the paper is in the top-left corner of the mat and that the
   right edge went in first.
3. Run **Test Registration** again.
4. If every cut is off by the same amount on every sheet, calibrate the
   cutter: see [When cuts land in the wrong place](#10-when-cuts-land-in-the-wrong-place).

### The cards come out the wrong size

Measure the distance between two printed marks with a ruler and compare it
with the PDF. If the print is the wrong size, the printer is scaling the
page; fix the print settings first.

### The front and back of the card do not line up

That is a printing problem. The cut cannot fix it. Silhouette Card Maker's
[alignment guide](https://alan-cha.github.io/silhouette-card-maker/docs/offset/)
explains how to fix the printer's double-sided alignment.

### The rollers mark or skew the sheet

Turn off **Track Enhancing** in Cut Settings. Some materials turn it on, so
check it again after choosing a material.

### The cutter skips or makes a grinding noise

Wait for it to stop moving, then turn it off and on again. Lower the force or
speed before you try again.

### The cutter is not listed

- On Linux, choose **Help → USB Access…**, then unplug the cutter and plug it
  in again.
- Close Silhouette Studio and any other program that uses the cutter.
- Choose **Cutter → Refresh Cutters**.

### Asking for help

If you report a problem, choose **Help → Save Debug Log…** and attach the
file it saves. It lists what happened with the connection and the last jobs.

## 10. When cuts land in the wrong place

Calibrate only when cuts land in the same wrong place on every sheet, or
come out slightly too big or too small. Check first that you printed at 100%
and that Test Registration works. Calibration cannot fix a print that was
scaled.

Choose **Cutter → Calibrate Cutter…**. The window has three steps.

1. **Offset**: where the cuts land.
   1. Choose **Save Sheet…** and print the sheet at 100%.
   2. Put it on the mat face up, load it, and choose **Cut Squares…**. The
      cutter cuts 8 small squares, one on each printed cross.
   3. Read the ruler at each cross to see how far the cut is from the cross.
      Enter how far the cuts must move: **+X** moves them right, **+Y**
      moves them down. Use the average of the crosses.
   4. Choose **Save Offset**.
2. **Distance**: the size of the cuts. Only needed if cuts come out too big
   or too small.
   1. Put a plain sheet in the top-left corner of the mat and choose **Cut
      Lines…**. The cutter cuts two pairs of short lines 200 mm apart.
   2. Measure between each pair, enter the two distances, and choose **Save
      Distance**.
3. **Check**: cut a sheet again to see the result.

The cutter keeps these values itself, so Silhouette Studio uses them too.
**Reset…** sets them back to zero.

## 11. Where Cutline keeps your files

| What | Where |
|---|---|
| Settings, materials and the debug log | `~/.config/cutline/` on Linux, `%LOCALAPPDATA%\Cutline` on Windows |
| Your designs | Wherever you save them. Cutline designs end in `.scc-template`. |
| The design library | The `library` folder inside the settings folder. **File → Library… → Back Up…** saves a copy. |

To move a design to another computer together with the materials it cuts
with, open it in Send and choose **File → Save Design and Material as .2mf…**.
To move presets on their own, choose **File → Export Presets…**, check the
ones to take, and open the file on the other computer with **File → Import
Presets…**. Imported presets count as untested until you mark them tested.

## 12. What has been tested

Cutline has been used on one Silhouette Cameo 4, over USB and Bluetooth. It
has cut registered card sheets, jobs with two tools, perforated lines and
multi-pass cuts on that machine. One Cameo 3 owner has reported a successful
registered cut over USB. Other models pass Cutline's checks but have not cut
anything with it yet, so test on scrap first.

[Status](status.md) lists exactly what has and has not been tested.
