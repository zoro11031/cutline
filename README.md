# Cutline

I built Cutline to cut my Magic: The Gathering proxies on Linux with a
Silhouette Cameo 4. I added the design tools so my wife could use it for her
own projects. It's a hobby project, and I'm sharing it so others can use it too.

![A proxy sheet ready to cut](screenshots/send-workspace.png)

## What you can do

- Lay out eight proxies on a Letter or A4 sheet and cut them after printing.
- Make stickers, gift tags, or other designs with your own artwork, shapes, and
  text.
- Trace images, offset, weld, subtract, and nest shapes, and draw dashed
  lines that cut as perforations.
- Open SVG, DXF, PDF, Ai, EPS, image, and Silhouette Studio `.studio3` files.
- Open, edit, and save StencilCraft `.stencilcraft` designs, including their
  board size, layers, placed images, text, and kerf
  ([what is read and written](docs/file-formats.md#stencilcraft-documents)).
- Save a design with its materials and cut settings as one `.2mf` file.
  Opening it adds the materials and restores how each layer or color cuts.
- Export a design as a Silhouette Studio `.studio3` file.

![Eight-card sheet with one card selected in Design](screenshots/design-workspace.png)

## Features

### Print & Cut

- Open the printed PDF in Send to check that its registration marks match
  the layout before you cut.
- Overlay shows the cut lines on top of the printed artwork.

![A printed sheet checked against its registration marks](screenshots/sheet-alignment.png)

### Dial In a Material

- Pick a test shape and size, then try one pass at a time.
- See which settings you used for each pass at each test spot, and save the
  settings that work.

![Dial In a Material with a test spot selected](screenshots/material-guide.png)

### Lighter first passes

- Start with gentler passes and finish at your regular cut settings.
- Choose how many passes run lighter, with separate force and speed settings
  for those passes.

![Lighter first passes in Cut Settings](screenshots/lighter-first-passes.png)

### Tool path preview

- Choose **Tool Path** above the sheet to see the cut as the cutter will make
  it: every cut in order, and the travel between cuts.
- Press **Play** to watch a simulated cut at 0.25× to 16×, or drag the
  scrubber to any point in it.
- Color the cuts by order, by pass, or by tool and settings, and click a
  path's box in the key to hide it or show it again.
- With Point Overcut on, the start and end extensions are drawn at each
  corner. This drawing has not been checked against a physical cut.

![The Tool Path view part-way through an eight-card sheet](screenshots/tool-path.png)

### Layers

- The Layers panel lists each layer with its objects under it. A new design
  starts with Layer 1. Drag objects onto another layer to move them, or drag
  a layer to change the cut order.
- Double-click a layer for Layer Options: its name, color, material, tool
  holder, and force, speed, blade depth, or passes without changing the
  material.
- Hide or lock a layer without changing the objects in it. A hidden or locked
  layer does not accept new or moved objects.

![Layers in Design, each with the material it cuts with](screenshots/design-layers.png)

### Machine calibration

- If cuts land in the same wrong place on every sheet, or come out slightly
  too big or small, calibrate the cutter: Cutter → Calibrate Cutter…, the
  Calibrate… button in Send, or `cutline calibrate`.
- Print the calibration sheet, cut it, and enter how far to move the cuts
  (`+` right/down, `-` left/up). Cut the distance lines and enter the
  distances you measure. The cutter stores both corrections, so Silhouette
  Studio and other programs use them too.
- Offered for the Cameo 4 and Cameo 5 families, including the 5 Alpha. Only
  the X offset has been confirmed on paper, on a Cameo 4.

## Getting started

Download the AppImage, Flatpak, or experimental Windows installer from
[GitHub Releases](https://github.com/zoro11031/cutline/releases). The Windows
installer needs Windows 10 version 1903 or later, or Windows 11. RPM and Arch
packages can be built from the recipes in `packaging/`.

On Windows, run the first update-enabled Setup over your existing installation.
For later updates, choose **Help → Check for Updates…** in Cutline. Download
the update, then choose **Quit and Run Setup** when you are ready to install.

If Cutline can't access your cutter over USB on Linux, choose **Help → USB
Access…**. The AppImage installs the USB permission rule directly; the
Flatpak shows a one-line command to copy into a terminal. You can also run
`cutline setup-usb`.

Open Cutline, create or open a design, then switch to **Send** and pick your
material. For Print & Cut, print at **Actual size (100%)** and choose
**Test Registration** before cutting.

The [manual](docs/manual.md) covers every part of Cutline in detail, and
[docs/](docs/README.md) has how it works and what has been tested.

## Cutter support

I've only tested Cutline with my Cameo 4, over USB and Bluetooth. Design,
Print & Cut registration, and multi-pass cutting work on it. Other cutter
models are untested, and some Silhouette Studio features, such as text warp,
rhinestones, and emboss, are missing. The
[Silhouette Studio parity chart](docs/studio-parity.md) (75.0%) lists each
feature.

## Thanks

Thanks to Alan Cha for the card layouts and cutting guides, and to the
Discord community for sharing what works.
[Silhouette Card Maker](https://alan-cha.github.io/silhouette-card-maker/) ·
[Silhouette Card Makers Discord](https://discord.gg/jhsKmAgbXc)

Cutline is an independent project, unaffiliated with Silhouette America.
It's licensed under the [GNU GPL v3](LICENSE).
