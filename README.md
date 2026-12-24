# Cutline

Cutline is a desktop and command-line application for design and Print & Cut on
Silhouette cutters. It runs on Linux and Windows (experimental). The project
started for cutting Magic: The Gathering proxies on Linux with a Silhouette
Cameo 4, then added general design tools.

![A proxy sheet ready to cut](screenshots/send-workspace.png)

## Features

- Lay out eight cards on a Letter or A4 sheet in landscape and cut them after
  printing.
- Create designs such as stickers and gift tags from imported artwork, shapes,
  and text.
- Trace images, offset, weld, subtract, and nest shapes, and draw dashed lines
  that cut as perforations.
- Open SVG, DXF, PDF, Ai, EPS, GSD, image, embroidery (PES, DST, EXP, JEF, XXX), and
  Silhouette Studio `.studio3` files.
- Open, edit, and save StencilCraft `.stencilcraft` designs, including board
  size, layers, placed images, text, and kerf
  ([supported fields](docs/file-formats.md#stencilcraft-documents)).
- Save a design with its materials and cut settings in a single `.2mf` file.
  When opened, the materials are added and layer or color cut settings are
  restored.
- Export a design as a Silhouette Studio `.studio3` file.

![Eight-card sheet with one card selected in Design](screenshots/design-workspace.png)

### Print & Cut

- Open a printed PDF in **Send** to check that its registration marks match the
  layout before cutting.
- Select **Overlay** to view cut lines on top of the printed artwork.

![A printed sheet checked against its registration marks](screenshots/sheet-alignment.png)

### Dial In a Material

- Choose a test shape, size, and spot on a scrap sheet, then cut one pass at a
  time.
- Review the settings recorded for each pass at each spot and save the settings
  that cut cleanly as a material preset.

![Dial In a Material with a test spot selected](screenshots/material-guide.png)

### Staged Passes

- Cut the same paths in ordered stages (`Stage 1`, `Stage 2`, ...), each with
  independent force, speed, and pass count.
- Reorder stages or save the stage sequence in a material preset.
- Enable **Allow different blade depths (advanced)** (off by default) to set
  per-stage AutoBlade depth.

![Staged Passes in Cut Settings](screenshots/staged-passes.png)

### Tool Path preview

- Select **Tool Path** above the sheet preview to inspect the cut sequence and
  the lifted travel moves between cuts.
- Press **Play** to animate the cut at 0.25× to 16× viewing speed (100 mm/s at
  1×, not real cut duration), or drag the scrubber to jump to any point.
- Color cuts by order, by pass, or by tool and settings. Click a box in the
  legend to hide or show that group.
- With **Point Overcut** enabled, start and end extensions are drawn at each
  corner.

![The Tool Path view part-way through an eight-card sheet](screenshots/tool-path.png)

### Layers

- In **Layers**, view each layer and its objects. New designs start with
  **Layer 1**. Drag objects onto another layer to move them, or drag a layer to
  change the cut order.
- Double-click a layer to open **Layer Options** and edit its name, color,
  material, tool holder, and cut overrides (force, speed, blade depth, and
  passes) without modifying the material preset.
- Hide or lock a layer without modifying its objects. New or moved objects
  cannot be placed on a hidden or locked layer.

![Layers in Design, each with the material it cuts with](screenshots/design-layers.png)

### Machine calibration

- If cuts miss by the same offset on every sheet or cut at the wrong scale,
  calibrate the cutter from **Cutter → Calibrate Cutter…**, the **Calibrate…**
  button in **Send**, or `cutline calibrate`.
- Print the calibration sheet, cut it, and enter the offset needed to align the
  cuts (`+` right/down, `-` left/up). Cut the distance lines and enter the
  measured lengths. Both corrections are stored on the cutter and shared with
  Silhouette Studio and other programs.
- Calibration is offered for the Cameo 4 and Cameo 5 families, including the
  Cameo 5 Alpha.

## Getting started

1. Download Cutline from
   [GitHub Releases](https://github.com/zoro11031/cutline/releases): the
   AppImage, Flatpak, or RPM for Linux, or the installer for Windows 10
   (version 1903 or later) or Windows 11. The Windows build is experimental.
2. On Linux, choose **Help → USB Access…** to grant USB access to the cutter
   (on Flatpak, run the displayed terminal command), then unplug and reconnect
   the cutter. The RPM package includes the USB rules.
3. Open **Help → Setup Guide** for a guided first cut, or follow
   [Print & Cut a sheet of cards](docs/manual.md#6-print--cut-a-sheet-of-cards)
   in the manual.

- [Manual](docs/manual.md): installation, connecting a cutter, cutting cards,
  material settings, design, calibration, and troubleshooting.
- [Reference](docs/reference.md): every menu, panel, setting, command-line
  option, and supported file type.

## Cutter support

Cutline has been tested physically on a Silhouette Cameo 4 over USB and
Bluetooth (firmware 1.05 and 1.20), including design, Print & Cut registration,
and multi-pass cutting. One Cameo 3 owner reported a registered Print & Cut over
USB (2026-12-10). Other Silhouette models are untested on hardware. Some
Silhouette Studio features, such as Print & Emboss and the Power Engraver, are
missing. See the [Silhouette Studio parity chart](docs/studio-parity.md)
(81.5% as of 2026-12-24) for the status of each feature.

## Thanks

Thanks to Alan Cha for the card layouts and cutting guides, to the Discord
community for sharing cutting results, and to StencilCraft for `.stencilcraft`
format compatibility and design and layout references.
[Silhouette Card Maker](https://alan-cha.github.io/silhouette-card-maker/) ·
[Silhouette Card Makers Discord](https://discord.gg/jhsKmAgbXc) ·
[StencilCraft](https://github.com/storytold/stencilcraft)

Cutline is an independent project, unaffiliated with Silhouette America, and is
licensed under the [MIT License](LICENSE).
