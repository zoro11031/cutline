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

### Staged Passes

- Cut the same paths in ordered stages (`Stage 1`, `Stage 2`, ...), each with
  its own force, speed, and pass count.
- Reorder stages or save the sequence in a material preset.
- Per-stage AutoBlade depth is available behind **Allow different blade depths
  (advanced)**, which defaults to off.

![Staged Passes in Cut Settings](screenshots/staged-passes.png)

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

1. Download Cutline from
   [GitHub Releases](https://github.com/zoro11031/cutline/releases): the
   AppImage, Flatpak, or RPM for Linux, or the installer for Windows 10
   (version 1903 or later) or 11. The Windows version is experimental.
2. On Linux, choose **Help → USB Access…** so Cutline can use the cutter over
   USB, then unplug the cutter and plug it in again. The RPM installs the USB
   rules itself.
3. Open **Help → Setup Guide** inside Cutline for a guided first cut, or
   follow [Print & Cut a sheet of cards](docs/manual.md#6-print--cut-a-sheet-of-cards)
   in the manual.

- [Manual](docs/manual.md): installation, connecting a cutter, cutting cards,
  material settings, design, calibration, and troubleshooting.
- [Reference](docs/reference.md): every menu, panel, setting, command-line
  option, and supported file type.

## Cutter support

I've only tested Cutline with my Cameo 4, over USB and Bluetooth. Design,
Print & Cut registration, and multi-pass cutting work on it. One Cameo 3
owner has reported a registered cut. Other models are untested. Some
Silhouette Studio features, such as text warp, rhinestones, and emboss, are
missing. The
[Silhouette Studio parity chart](docs/studio-parity.md) (75.0%) lists each
feature.

## Thanks

Thanks to Alan Cha for the card layouts and cutting guides, to the Discord
community for sharing what works, and to StencilCraft for the `.stencilcraft`
file format compatibility and design and layout references.
[Silhouette Card Maker](https://alan-cha.github.io/silhouette-card-maker/) ·
[Silhouette Card Makers Discord](https://discord.gg/jhsKmAgbXc) ·
[StencilCraft](https://github.com/storytold/stencilcraft)

Cutline is an independent project, unaffiliated with Silhouette America.
It's licensed under the [MIT License](LICENSE).
