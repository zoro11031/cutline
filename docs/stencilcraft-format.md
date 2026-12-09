# StencilCraft documents

Cutline reads and writes StencilCraft's native document, `.stencilcraft`, so a
design made in StencilCraft can be cut on a Silhouette and a Cutline design can
be finished in StencilCraft. The code is `cutline/stencilcraft.py` (reading and
writing) and `cutline/kerf.py` (kerf compensation), standard library only;
kerf compensation and Design's other filled-path tools use the GEOS library
Cutline already uses for Offset.

Checked on 2026-12-09 against StencilCraft at commit
`274cccb8572be54529b23f58beaa56059e720b23` and the format's definition in
craft-libs at commit `a9949872bd91ecf6bcec4e86339e3f50ad007fb9` (the
`craft-stencilcraft-format` and `craft-stencilcraft-document` crates, and
StencilCraft's `crates/kerf`). The Rust source was read as the specification;
the Python is written from that reading. The oracle was StencilCraft's own
nightly command-line tool (`stencilcraft-nightly-cli`, SHA-256
`61e9e31cedb6493c6628044109cee1e5c822a255931efc8b9ae0cba6bf62a6c2`); its output
for the checks the tests repeat is in `tests/fixtures/stencilcraft/oracle/`.

## Where it comes in and goes out

- Send: Open… and Open Cut Template… in both windows read the cut paths.
- Design: Open… opens a document as a design (layers, curves, settings);
  Import… and files dropped on the canvas add its cut paths as plain paths.
  Save As writes a `.stencilcraft` when the name ends in `.stencilcraft` (Qt
  offers it as a file type).
- Command line: `cutline import FILE.stencilcraft`, `cutline cut --from
  FILE.stencilcraft`, and `cutline export DESIGN OUT.stencilcraft` (from a
  `.scc-template` design or a `.stencilcraft` document).
- A `.2mf` package can carry a StencilCraft document (see below).

## The file

One JSON object. A header, `"stencilcraft": {"name": "stencilcraft",
"version": 2}`, sits beside the document fields. Version 2 is the only one
StencilCraft reads and writes; Cutline refuses a newer version with a message
saying so, and refuses the obsolete development version 1 as StencilCraft does.
Unknown top-level members are ignored, as StencilCraft ignores them. Lengths are
millimetres, origin top left, y down, as on Cutline's sheet.

## What gets cut

StencilCraft's own cutter output (its `cut` command, checked on a document with
one shape per case) holds the visible members of its visible, non-Guide
operations, and nothing else. Cutline follows that:

| StencilCraft | Send | Design |
|---|---|---|
| cut, kiss-cut, die-cut, print-then-cut passes | cut | action Cut |
| score pass | cut, in its layer's Score group | action Score |
| draw, engrave, perforate, punch passes | left out, with a warning | action None, kind kept |
| a shape in no operation, or only in Guide or hidden ones | left out (StencilCraft does not send it) | action None |
| hidden shape, or every layer it is on hidden | left out | kept, hidden |
| send preview set to Ignore | left out | action None |
| shape centred on an extra page | left out (main board only) | kept |
| tool 1 / tool 2 in the send preview | that tool holder's group | the object's tool holder |
| "outline only" tool assignment | every contour cut, with a warning | the holder; outline-only kept for writing back |
| locked shape, layer or operation | cut as any other | kept locked |

StencilCraft's cutter output also blade-cuts draw, engrave, perforate and punch
passes. Cutline does not: a blade would cut through what was meant to be drawn,
engraved, dashed or punched. Open the file in Design and set them to Cut to
include them.

## Kerf

A document's kerf (width and whether it applies to output) is read, kept in the
design, written back, and shown in the import summary and in Send's warnings.
StencilCraft's model has no corner join or limit; Cutline keeps those in its
own member (below), defaulting to miter with a corner limit of 4, StencilCraft's
default.

Cut geometry changes only when the document says its kerf applies to output, or
when asked (`cutline cut --apply-kerf [MM] [--kerf-join miter|round|bevel]
[--kerf-limit N]`, or a design whose kerf is set to apply). Every time it is
applied Send says so, with the width. It is applied to the geometry before the
job is built, never inside the job. The StencilCraft nightly does not apply a
document's kerf in its own `cut` or `run` commands without `--apply-kerf`;
Cutline follows what the document says.

The rules are StencilCraft's: only plain cut passes are compensated (not kiss
cuts, die cuts or the rest); each closed contour moves half the width, outward
when solid and inward when it is a hole in its own shape (a contour inside an odd
number of the shape's other contours); separate shapes are each solid, so a
stencil frame drawn as two shapes grows both; open contours stay as drawn; a hole
narrower than the kerf is cut on its drawn line. Corners that open are joined
miter (bevelled when the miter would be longer than the limit times the offset),
round or bevel.

Cutline's Offset machinery (GEOS buffers) does the offsetting, one contour at a
time. Two things differ from Offset and are handled in `cutline/kerf.py`: GEOS
cuts a too-long miter off at the limit, where StencilCraft bevels it, and GEOS
may start a contour elsewhere or run it the other way, where StencilCraft keeps
the drawn start and direction.

Compared with StencilCraft's own `run --apply-kerf` output on 2026-12-09 (largest
distance between the two outlines, both ways):

| Case | Joins | Largest deviation |
|---|---|---|
| Squares, a square with a square hole (1 mm kerf) | miter, bevel | 0.0000 mm |
| The same | round | 0.0044 mm |
| Star with sharp points, thin triangle (1 mm kerf) | miter at limits 1.2, 2, 4 and 10, bevel | 0.0000 mm |
| The same | round | 0.0089 mm |
| Stencil frame (0.2 mm) | miter | 0.0000 mm |
| Rosette ring, and the whole rosette (0.2, 0.5 mm) | miter, round, bevel | 0.0016 mm (0.0085 mm round and bevel) from each StencilCraft vertex to Cutline's outline; 0.24 mm between outlines |

The 0.24 mm on the rosette is StencilCraft's own flattening: it draws its offset
curves 32 straight steps to a segment, so on the 185 mm ring its chords sag up to
0.24 mm inside the true circle, while its vertices lie on it.

## What is written

`cutline export`, and Save As in Design, write version 2 documents. Every one
was checked by loading it in the StencilCraft nightly: none gave an error or a
warning.

| Cutline | StencilCraft |
|---|---|
| Page size | board |
| Rectangles, lines, compound paths, text outlines, traced outlines | straight lines |
| Rounded rectangles | lines and exact quarter-circle cubics |
| Ellipses | four cubic arcs (within 0.03 % of the radius) |
| Paths with curves | their own cubics; rotation and flips carried exactly |
| Layers, their order, visibility and locks | layers |
| Each layer's Cut objects, Score lines | a cut operation, a score operation; a layer whose Cut is off writes them hidden |
| Passes override | the operation's passes |
| Hidden, locked objects | hidden, locked shapes |
| Line and fill colour, line width | line_color, fill_color, stroke_width_mm |
| Gradient fill | fill_gradient (Cutline's angle runs top to bottom at 90°, StencilCraft's bottom to top) |
| Pattern fill | fill_pattern |
| Tool holder 1 or 2 | send tool1 or tool2 |
| Groups | groups |
| Guides | guides |
| Kerf width and whether it applies | kerf |
| Object names, layer materials, holders and overrides, the kerf's join and limit | Cutline's own `"cutline"` member, which StencilCraft ignores and drops if it saves the file |

The file is written to a temporary file beside the target, read back by
Cutline's own reader, and only then renamed over the target, so a failed save
leaves the old file. Placed images from Design (traced stickers) write their
outline only, and the save says so.

## Round trips

A StencilCraft document opened in Design and saved again keeps everything it
had: each shape's own path (exact curves, hidden contours, text) is written back
unless the object was reshaped, in which case its new outline is written; and
the content Design does not show (laser settings, placed images, extra pages,
board setup, title and notes, grid, snap) is kept in the design and written
back. Group names and nested groups are not: Design's groups are flat and
unnamed, so a nested group comes in as its outermost group. A design saved as `.scc-template` keeps it too (project version
13). Checked 2026-12-09 with all five StencilCraft examples (the four fixtures
and editor-herbs-label): opened in Design, saved, and loaded in the StencilCraft
nightly without warnings, each exported the same SVG paths as the original.

A Cutline design written and read back keeps its layers, kerf, guides, names,
holders, actions, visibility and locks. Rectangles, rounded rectangles and
ellipses come back as paths with the same outline. Objects with several
contours come back as compound paths: Design keeps their curves flattened, and
writes the exact curves back unless they are reshaped.

## What is read but not used for cutting

Reported in the warnings when present:

- Operation settings: power, speed, focus, kerf and the rest are laser numbers,
  never mapped onto Cutline's force, speed or depth. Passes become a layer's
  Passes override when the layer's operations agree on them and the number is in
  Cutline's range. All are kept for writing back.
- Board mirror: when set, Send cuts the board mirrored left to right and says
  so; Design shows it unmirrored and keeps the setting.
- Registration marks: StencilCraft's Print & Cut sheet puts its marks on a page
  12 mm larger than the board on every side, outside the artwork, a layout none
  of Cutline's mark settings reproduces, so they are not mapped. The setting is
  kept for writing back. Nothing here has been cut-tested.
- Placed images, material names, Attach groups and manual mats, extra pages,
  title and notes, grid and snap: kept for writing back, not shown in Design.
- Text: imported as its outlines; the text and font are kept for writing back.

## .2mf packages

A `.2mf` can carry a StencilCraft document as `design.stencilcraft`, byte for
byte, with the materials it uses: `cutline pack design.stencilcraft out.2mf
--material NAME`, or Save Design and Material as .2mf in Send after opening a
`.stencilcraft`. Such a package is version 3 of the manifest, and holds that
document alone. Releases before this one read versions 1 and 2 only and refuse
version 3 by its number; packages they wrote (version 1, a Studio3 document;
version 2, a Cutline project) open unchanged.

Opening one reads the document through the same reader, with the same caps and
warnings, so it gives the same paths as opening the document itself. When
Cutline wrote the document, its layers' materials, holders and overrides are in
its `"cutline"` member; those materials travel in the package and the design
sends by layer with them. A package holding both kinds of design, neither, a
design under any other name than `design.stencilcraft`, or a document larger
than 50 MiB once unpacked (checked before it is read) is refused.

## Untrusted input

A file over 50 MiB is refused before it is parsed. Caps: 100,000 shapes, 10,000
layers, 10,000 operations, 100 pages, 1,000 guides, 100,000 groups, 1,000,000
path elements, 1,000,000 layer and operation memberships, and 1,000,000 points
after curves are flattened; coordinates beyond a kilometre are refused. Every
malformed input (truncated JSON, a value of the wrong type, NaN, a path that does
not start with MoveTo, an unknown operation kind, a duplicate shape id) is
refused with a message naming the fault, and nothing is imported. Memberships
naming a shape that does not exist are dropped, as StencilCraft drops them on
load. Cutline's own member is used only where it checks out, and a warning says
when it does not.
