# Cutline documentation

To install Cutline and learn to use it, read the [manual](manual.md). The
other pages record how Cutline works and how what it knows about Silhouette's
cutters and Silhouette Studio was worked out.

| Page | What it covers |
|---|---|
| [Manual](manual.md) | Installing, Design, Send, materials, calibration, troubleshooting, the command line, and files. |
| [How Cutline works](how-it-works.md) | Layouts and marks, the cut stream, verification, materials, connecting to a cutter. |
| [File formats](file-formats.md) | SVG, DXF, PixScan photos, `.2mf` packages, Silhouette Studio `.studio3` documents and StencilCraft documents: what is read and written, and how each part was established. |
| [How Silhouette Studio was studied](studying-studio.md) | The rules, the sources, the Windows guest, and what Studio itself does. |
| [Status and open questions](status.md) | What is verified, what is untested, and the experiments still to run. |
| [Silhouette Studio parity](studio-parity.md) | Studio's features beside Cutline's, each marked working, partial or missing. |
| [Packaging](packaging.md) | Building the RPM, Arch, AppImage, Flatpak and Windows packages, and checking them. |

Every finding is dated (all in 2026) and says how it was established. A claim
about bytes is verified by decoding the bytes; a claim about what a cutter
does is verified only by a cutter doing it. The one raw capture kept here,
[`cameo4-studio-registration-2026-11-17.tsv`](cameo4-studio-registration-2026-11-17.tsv),
is Studio's registration traffic to a Cameo 4, and a test replays it.
