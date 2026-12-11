# Cutline

I built Cutline to cut my Magic: The Gathering proxies on Linux with a
Silhouette Cameo 4. I added the design tools so my wife could use it for her
own projects. It's a hobby project, and I'm sharing it so others can use it too.

![A proxy sheet ready to cut](screenshots/send-workspace.png)

## What you can do

- Lay out eight proxies on a Letter or A4 sheet and cut them after printing.
- Make stickers, gift tags, or other designs with your own artwork, shapes, and
  text.
- Start a design from New Document: a sheet, a cutting mat, one of Cutline's
  card layouts or a Print & Cut page, with the sizes you created before kept
  under Recent.
- Open a design you already have, including SVG, DXF, and Silhouette Studio
  files.
- Open a StencilCraft design (`.stencilcraft`) and cut it, or open, import or
  drop it in Design and save it back: the board size, curves, layers, placed
  images, text and kerf come across. Kerf is a cut setting: each blade has its
  own, a tool holder can override it, and a document whose kerf applies to
  output sets that override
  ([what is read and written](docs/stencilcraft-format.md)).
- Save a Studio3 or StencilCraft design, or a Cutline design with its layers, with its materials and cut settings as one `.2mf`
  file. Opening it in Cutline adds the material and selects it.

![Eight-card sheet with one card selected in Design](screenshots/design-workspace.png)

## Cut settings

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
  it, like the preview in a 3D-printing slicer: every cut in order, and the
  travel between cuts.
- Press **Play** to watch a simulated cut at 0.25× to 16×, or drag the
  scrubber to any point in it.
- Color the cuts by order, by pass, or by tool and settings, and click a
  path's eye in the key to hide it or show it again.
- With Line Segment Overcut on, its start and end extensions are drawn at each
  corner, as Cutline reads the setting (not yet measured on a cutter).

![The Tool Path view part-way through an eight-card sheet](screenshots/tool-path.png)

### Layers

- The right dock is laid out as the Craft apps lay theirs out: Properties and
  Layers as tabs on top, and under them a tab for each panel (Page Setup,
  Transform, Replicate, Offset, Trace, Nest and the rest). A panel's command
  in the menus selects its tab, and the Page Setup button in the toolbar
  (Ctrl+F1) does too. Section headings inside a panel fold away.
- The Layers panel works like Adobe's: every object sits in a layer (a new
  design starts with Layer 1), and you drag objects into another layer or drag
  a layer to change the cut order.
- Double-click a layer for Layer Options: its material, tool holder, and
  force, speed, blade depth, or passes without changing the material.
- Hide or lock a layer without changing the objects in it.

![Layers in Design, each with the material it cuts with](screenshots/design-layers.png)

### Machine calibration

- If cuts land in the same wrong place on every sheet, or come out slightly
  too big or small, calibrate the cutter as Silhouette Studio does: Cutter →
  Calibrate Cutter…, the Calibrate… button in Send, or `cutline calibrate`.
- Print the calibration sheet, cut it, and enter how far to move the cuts
  (`+` right/down, `-` left/up). Cut the distance lines and enter the
  distances you measure. The cutter keeps both corrections, so other programs
  use them too.
- Works with the Cameo 4 and Cameo 5 families, including the 5 Alpha.

## Getting started

Download the Windows installer (Windows 10 version 1903 or later, or Windows 11)
from [GitHub Releases](https://github.com/CircuitBoardGames/cutline/releases).
It is not code-signed, so Windows SmartScreen may say "Windows protected your
PC": choose **More info**, then **Run anyway**. The Linux AppImage and Flatpak
are on [upstream's releases](https://github.com/zoro11031/cutline/releases).

On Windows, run the first update-enabled Setup over your existing installation.
Setup over an upstream installation keeps its settings, and from then on
updates come from this fork's releases.
For later updates, choose **Help → Check for Updates…** in Cutline. Download
the update, then choose **Quit and Run Setup** when you are ready to install.

If Cutline can't access your cutter over USB on Linux, run this once and
reconnect the cutter:

```sh
sh install-cutline.sh --udev
```

Open Cutline, create or open a design, then choose the **Send** tab and pick your
material. For Print & Cut, print at **Actual size (100%)** and choose
**Test Registration** before cutting.

## Cutter support

I've only tested Cutline with my Cameo 4 over USB and Bluetooth.
Your mileage may vary with other cutters.

Cutline already handles everyday design, Print & Cut registration, and
multi-pass cutting on a Cameo 4 over USB and Bluetooth, though some
Silhouette Studio effects and other cutter models are still missing or
untested. See the [Silhouette Studio parity chart](docs/studio-parity.md)
(74.5% parity) for the full breakdown.

## Thanks

Thanks to Alan Cha for the card layouts and cutting guides, and to the
Discord community for sharing what works.
[Silhouette Card Maker](https://alan-cha.github.io/silhouette-card-maker/) ·
[Silhouette Card Makers Discord](https://discord.gg/jhsKmAgbXc)

Cutline's icons are those of the ArtCraft Craft apps: VectorCraft's own icons
(MIT OR Apache-2.0, © VectorCraft contributors) and the
[Lucide](https://lucide.dev) icons VectorCraft uses (ISC), carried as data in
`cutline/icons.py`. `cutline/icons-NOTICE.txt` lists each one's source and
keeps both licences. Cutline is not affiliated with ArtCraft.

Cutline is an independent project, unaffiliated with Silhouette America.
It's licensed under the [GNU GPL v3](LICENSE).
