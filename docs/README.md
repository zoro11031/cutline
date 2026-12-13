# Cutline documentation

## Using Cutline

| Page | What it covers |
|---|---|
| [Manual](manual.md) | Installing Cutline, connecting a cutter, cutting a sheet of cards, finding settings for your paper, making a design, and fixing common problems. Start here. |
| [Reference](reference.md) | Every menu, panel and setting, the command line, and the file types Cutline reads and writes. |

Inside Cutline, **Help → Glossary** explains each setting, and **Help →
Troubleshoot a Cut…** lists common problems.

## Technical notes

These pages are for contributors and anyone curious about how Cutline works.
You do not need them to use it.

| Page | What it covers |
|---|---|
| [How Cutline works](how-it-works.md) | Layouts and marks, the commands sent to the cutter, how jobs are checked, materials, and connecting over USB and Bluetooth. |
| [File formats](file-formats.md) | SVG, DXF, PixScan photos, `.2mf` packages, Silhouette Studio `.studio3` documents and StencilCraft documents: what is read and written, and how each part was worked out. |
| [How Silhouette Studio was studied](studying-studio.md) | The rules, the sources, the Windows guest, and what Studio itself does. |
| [Status and open questions](status.md) | What has been tested on a cutter, what has not, and the experiments still to run. |
| [Silhouette Studio parity](studio-parity.md) | Studio's features beside Cutline's, each marked working, partial or missing. |
| [Packaging](packaging.md) | Building the RPM, Arch, AppImage, Flatpak and Windows packages, and checking them. |
| [Windows packaging and releasing this fork](windows-packaging.md) | What the Windows installer bundles, and how this fork builds, checks and publishes its own releases. |

Every finding in these pages is dated (all in 2026) and says how it was
established. A claim about the commands is checked by decoding them; a claim
about what a cutter does is checked only by a cutter doing it. The one raw
USB capture kept in the repository is Studio's registration traffic to a
Cameo 4, in `tests/fixtures/usb/`, where a test replays it.
