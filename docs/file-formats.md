# File formats

What Cutline reads and writes, and how each format was worked out. Every
finding is dated and says how it was established.

| Format | Section |
|---|---|
| SVG | [SVG import](#svg-import) |
| DXF | [DXF export](#dxf-export) |
| Embroidery (PES, DST, EXP, JEF, XXX) | [Embroidery import](#embroidery-import) |
| PixScan photos | [PixScan photos](#pixscan-photos) |
| `.2mf` packages | [`.2mf` packages](#2mf-packages) |
| Tiled Print & Cut ZIP | [Tiled Print & Cut files](#tiled-print--cut-files) |
| Silhouette Studio `.studio3` | [Silhouette Studio documents](#silhouette-studio-documents), [Writing `.studio3` documents](#writing-studio3-documents) |
| StencilCraft `.stencilcraft` | [StencilCraft documents](#stencilcraft-documents) |

## SVG import

**SVG import** always reports the scale it used, because an import at the
wrong size looks fine and cuts wrong. It follows the SVG coordinate rules
(bare numbers are pixels even on a millimeter page; `viewBox` honors
`preserveAspectRatio`), flattens curves after all transforms, and refuses a
registered job whose SVG declares a different page size. Imported outlines
render pixel-identical to the originals. Inkscape Silhouette's registration
marks are recognized by their shape.

## DXF export

**DXF export** writes rounded cards as closed polylines with bulge corners and
explicit millimeter units. Studio 5.0.556.1 opened one about 2.84% too large
(2026-11-08). The cause wasn't isolated, so the writer is not compensated;
Export Studio3 File (below) is the way to hand Studio a design without DXF.

## Embroidery import

Cutline reads PES, DST, EXP, JEF, and XXX, the formats Silhouette Studio
Designer Edition Plus opens according to
[Silhouette School's file type list](https://www.silhouetteschoolblog.com/2016/10/silhouette-studio-file-types.html)
(2016-10, read 2026-12-24). Silhouette's own edition list says only "select
embroidery format files". The code is `cutline/embroidery.py`.

An embroidery file is a list of needle moves in 0.1 mm steps. A line is drawn
through each run of stitches. It ends at a jump, a trim, or a thread change, so
the thread between two parts of a design is not cut. A run that returns to its
first point without touching any other point twice is a closed outline; an
applique placement line is usually one. Each thread is a layer named `Color 1`,
`Color 2`, and so on. Fill and satin stitches import as dense zigzags, so delete
them in Design and keep the lines to cut.

| Format | Thread colors |
|---|---|
| PES | The thread list in versions 5 to 10, or the nearest of Brother's 64 threads in other versions |
| JEF | Janome's 78 threads |
| XXX | Stored in the file |
| DST, EXP | None stored. Each thread gets one of eight colors in turn |

DST stores a stitch over 12.1 mm as a jump followed by a stitch, which cannot
be told apart from a travel move. Such a stitch is left out, and the import
reports how many single stitches it left out. Sequins are not imported.

The record layouts and palettes follow
[pystitch](https://pypi.org/project/pystitch/) 1.0.1 (MIT License). Cutline has
its own reader because pystitch reads as much of a damaged file as it can, and a
design that stops halfway would be cut that way. On 2026-12-24, 240 random
designs written by pystitch in the five formats gave the same points in Cutline
as in pystitch, and the same colors in PES, JEF, and XXX. No file from a
digitizing program has been tried, and no import has been compared with Studio.

Files over 20 MiB, 1,000 thread changes, 100,000 lines, or 1,000,000 needle
moves are refused. So is a file that ends before its stitches do, has an unknown
stitch command, or points outside itself. EXP has no end mark, so a file cut
short between two stitches cannot be detected.

## PixScan photos

**PixScan photos** are straightened using the mat's bar pattern, whose
geometry was read out of Studio (2026-11-20). The fit is refused if it is
worse than 0.5 mm RMS. On synthetic photos items land within 0.5 mm, but no
real photograph has been tried, and which physical mat each pattern belongs to
is unknown.

## `.2mf` packages

**`.2mf`** is Cutline's own package, named after the 3MF projects that
carry a slicer's print settings. It is a ZIP holding the design, each
material as the preset JSON Cutline saves (`materials/NN.json`), and
`manifest.json`: `format: cutline-2mf`, the member list, the material to
select, the cutter the materials were saved for, and, when Send cut by
line or fill color, each group's material, holder, order and on/off
switch. The design is `design.studio3`, a Cutline design
(`design.cutline.json`, with its layers), or both. With a Studio3 document
the manifest is `version: 1`, which older releases open, reading only the
Studio3; a design alone is `version: 2`, which they refuse by version.

File → Save Design and Material as .2mf… is offered when a design from
Design, a Studio3 file, or a `.2mf` file is open in Send. It packs the
current Send configuration:
the selected material with Send's edits, every saved material a group
uses, and a design's layers with the material, holder, order and on/off
switch their Send group has. A design also gets a Studio3 document beside
it when Export Studio3 File can write one, so the package stays version 1. A
design with Score lines does not, because earlier releases cut every outline in
a Studio3 document.
`cutline pack DESIGN OUT.2mf --material NAME` writes one from the command
line, from a Studio3 file or a Cutline design.

Opening a package (Send's Open…, or Design's Open and drag and drop for a
package holding a design) adds its materials to the local presets. Every
value is checked first, against the widest range any cutter takes; a
material that matches one already here by name and settings is reused, and
any other is saved as derived, renamed "Name (file)" if the name is taken,
so opening a package never changes a saved material and a cut measured
elsewhere does not count as measured here. Factory links are dropped for
the same reason. Send then selects the named material, sends a layered
design by layer and restores color groups as saved, and says so when the
materials were saved for another cutter. `cutline cut --from FILE.2mf`
uses the package's material and layers unless `--preset`, `--send-by` or
`--group` is given (2026-12-08).

A StencilCraft document travels byte for byte as `design.stencilcraft`,
alone, as `version: 3`, which releases before it refuse by version
(2026-12-09). Its layers' materials, holders and overrides are the ones
Cutline wrote into the document. See [StencilCraft documents](#stencilcraft-documents) below.

## Presets files

A presets file is JSON: `format: cutline-presets`, `version: 1`, the
cutter the presets were saved for, and `materials`, a list of presets in
the form Cutline saves them, without factory links. File → Export Presets…
lists the presets saved on this machine (personal presets and saved changes
to built-in or factory ones), all checked; it writes the checked ones.
`cutline presets --export FILE [NAME ...]` does the same, writing all saved
presets when no name is given.

File → Import Presets… and `cutline presets --import FILE` add the presets
under the same rules as opening a `.2mf`: every value is checked against
the widest range any cutter takes, a preset matching a saved one by name and
settings is reused, any other is saved as derived and renamed "Name
(imported)" if the name is taken, and no saved preset is changed. Tested
marks are not exported (2026-12-12).

## Tiled Print & Cut files

A Print & Cut ZIP from **Tile Design** has the layout of any other: `print.pdf`,
`registration.json`, and `sheet-N.svg` for each sheet. Three things differ in
`registration.json`:

- `tiles` gives the number of `rows` and `columns` and the `overlap` in mm. Only
  a design file with `tiles` may list more than one sheet.
- Each entry in `sheets` has `tile`, its row and column counted from 1.
- `cards`, the number of cut paths, is 0 for a sheet that only prints. At least
  one sheet must have cut paths.

Cutline 0.9.0 and earlier refuse a tiled file with more than one sheet.

## Silhouette Studio documents

**`.studio3`** is Studio's native document, and the only format the free
edition opens with page and marks intact. It is a plain container, neither
compressed nor encrypted. Page size, registration marks and card outlines were
decoded by comparing 32 Card Maker templates (2026-11-15). A few header fields
remain unidentified. Cutline rewrites coordinates in place without changing
the file's length, so undecoded fields stay valid; the card count cannot
change. That rewriter and the path-block encoder are kept for their tests; no
command uses them, and whether Studio opens a rewritten file has not been checked.

`studio3_document.py` writes complete documents (any shapes on or right of and
below the page origin, page size and mat) from one Studio-saved template;
Studio 5.0.414 opened and re-saved them unchanged (2026-12-03). See [Writing `.studio3` documents](#writing-studio3-documents) below. Design's File → Export Studio3 File…
and `cutline export-studio3 DESIGN OUT.studio3` use it through
`studio3_export.py`: Paths keep their Bézier curves and ellipses become four
curves, exactly through rotation and flips; other objects go as the outlines
Cutline cuts. Line color, width and fill carry over, Cut and None become cut
on or off per line color, hidden objects and layers stay out, and a no-cut
layer's objects go uncut. Score lines go with cutting off, in a line color no
other object uses, and the export names that color so the scoring action can be
chosen in Studio's Send (see [Score lines](#score-lines-2026-12-24)). An outline
that a sketch or stipple fill leaves out goes uncut. An uncut object with no line
color gets an unused one when a cut object needs black, and the export says so. A
line color set on both cut and uncut objects, objects
above or left of the page, and mats other than the CAMEO 12×12 and 12×24 are
refused by name. Placed images go in stacking order, turned and flipped, with
their image effects applied. One with a cut outline goes as Cutline prints it: a
300 dpi image trimmed to the outline and its bleed, under the outline. Text as
text, shadows, fills other than a plain color, and layers are not written yet;
the export says which it left out.

## GSD drawings

**`.gsd`** is the drawing format of Graphtec ROBO Master and the first
Silhouette software. `gsd.py` reads it; nothing writes it. No official
description was found. The record layout and the shape type numbers come from the
[Inkscape wiki](https://wiki.inkscape.org/wiki/GSD), and the rest was worked out
from real files (2026-12-24).

### Records

The file starts with `GRAPHTEC PRT&CUT` and a 128-byte header. The number at
`0x10` was 3 or 6 in the files read, with no difference in the shapes. Records
follow, little-endian: tag (u16), value type (u8), count (u8), then the values.

| Type | Value |
|---|---|
| 0 | None; the count byte is the value |
| 1, 2, 3 | 8-, 16-, 32-bit integer |
| 4 | 64-bit float |
| 5 | Text |

| Tag | Meaning |
|---|---|
| `0301` | Number of shapes, without rounded rectangles' corner arcs |
| `0302`, `0303` | Lower left and upper right of the page |
| `0400` | Start of a shape |
| `0401` | Shape type: 0 line, 1 polyline, 4 arc, 5 curve, 6 text, 7 rectangle, 9 rounded rectangle |
| `0404` | Line color, red in the low byte |
| `040A` | Point: line ends, rectangle corners, an arc's center and major axis |
| `040C` | Polyline vertex (x, y, and a third value that was always 0) |
| `040E`, `0412`, `0417` | Curve control points, knots and degree (always 3) |
| `0414`, `0415` | Arc start and end parameters in radians; axis ratio |
| `0416` | 1 for a closed polyline or a whole ellipse |
| `0440` to `0443` | Corners of the shape's bounds |
| `0444` | Rotation in degrees, already applied to the coordinates |

Coordinates are millimeters with Y up. Arcs run counterclockwise, and one whose
end is at or before its start continues into the next turn. An arc's bounds are
those of the whole ellipse. A rounded rectangle is followed by four arcs with two
extra points each, where the corner meets the sides. The radius stored beside them
did not reach the sides in any of the three examples (up to 4 mm off), so the
corners are drawn through the points instead. No picture of these corners was
available to compare, so the import asks for them to be checked.

Settings, registration marks and grouping follow the shapes and are not read.
A record there (`0B05`) is followed by a file name without a tag, so the
records cannot be walked to the end without treating it separately.

### Method

32 files from two free download sites were read: about 12,000 shapes covering all
seven types. They are free for personal use but may not be passed on, so they
are not in the repository and the tests build their own files.

- Three have an SVG of the same design, with as many paths as Cutline joins from
  the GSD (71, 144 and 57). In two, every end point and control point matches
  the SVG to 0.0001 mm. In the third the artwork differs by about 3 mm between
  the two files.
- Every line, polyline, curve and rectangle fits the bounds stored with it to
  0.02 mm, and every ellipse to 0.04 mm.
- Arc direction, rotation and colors were compared by eye with the author's
  pictures of the same files.

### Limits

- Text is left out and reported. A file with only text is refused.
- Other shape types, such as placed pictures, and fields not seen in these files
  are refused by name.
- No GST file was available, so GST is not read.
- A shape that lies outside its stored bounds, a wrong shape count, or a record that runs
  past the end of the file is refused as damage. Files are limited to 20 MiB and
  100,000 shapes.

## Writing `.studio3` documents

`cutline/studio3_document.py` writes complete Silhouette Studio 5 documents: any number
of shapes, closed and open paths, cubic Béziers, compound paths, a page size, and the
12×12 or 12×24 CAMEO mat. `cutline/studio3_derived.py` recomputes the sections Studio
derives from geometry. This page records how the layout was established and what each
part of the writer rests on.

### Method (2026-12-03)

Silhouette Studio 5.0.414 (the Windows build, signed by Silhouette Research &
Technology Ltd) ran under Wine 10.0 on Linux with a virtual display, driven by
synthetic input. Its license was accepted by the operator.

- **Controlled saves.** Studio opened DXF files with known shapes and saved them:
  a blank page, one square, the same square saved twice, two squares, a triangle, a
  circle (Béziers), Letter and custom pages, and the 12×24 mat. Diffing these
  located each field. Studio fits an opened DXF to the page, so "moved" and
  "resized" squares came out identical and were used as a same-content control.
- **Opening written files.** Every writer feature was checked by opening its output
  in Studio, then having Studio re-save it and decoding the re-save.
- **Negative controls.** A written file with stale block lengths is refused ("could
  not be loaded. It may be corrupt."); with a stale record count, Studio opens it
  and silently drops the extra shapes.
- **Holdouts.** Four documents of random shapes, made after the cut-order rules were
  fitted, were re-saved by Studio and compared byte for byte (below).

The 20 re-saved and saved documents are the fixtures in
`tests/fixtures/studio3/studio5/`.

### Container

| Where | What |
|---|---|
| 0x000 | `silhouette05;` |
| 0x010..0x078 | 14 x u64 section lengths. Sections follow 0x400 end to end; 0x400 + sum = file size. |
| 0x3E8.. | three u64 (500000414, 300000000, 300000000): version numbers (guess) |
| 0x400 | section 0x10: the document. `silhouette05;` again, then the root block at 0x40D |
| after it | 0x18 image table (17 B when empty, see below); **0x20 PNG thumbnail**; 0x28 RGB565 preview 124x172; 0x30 u32 array (content box in 1/20 mm at [1..4]); **0x38, 0x40 cut-command streams, XOR 0xA9**; 0x58 CSV + root_uuid; 0x60/0x68/0x78 base64 JSON with root_uuid |

Blocks are `01 [u32 len] body`, ending at start + 1 + len.

### Document section

| Offset | Field | Status |
|---|---|---|
| 0x40D | root block | length kept in step with every insertion (verified: T3 without it, "could not be loaded") |
| 0x44F | page-setup block | length follows the media id |
| 0x47D | f32 page width, height (mm) | verified (Letter page opens as Letter) |
| 0x499 | f32 page top-left on the mat, centered: ((mat w - w)/2, (mat h - h)/2), e.g. 304.8 or 609.6 | from 3 Studio samples |
| 0x51B | u32 len + media id: `auto:auto` (12x12), `constant:letter`, empty for custom | writer writes `auto:auto` for a full 12x12 page on the 12x12 mat, else empty (custom); for Letter Studio writes `constant:letter` |
| media end | `01 a4 ..` block: cut-margin box 10,10,w-10,h-10 at +0x27 (w-10, h-10) | from 3 Studio samples |
| 0x4AE, +0x3A | mat name "12x12" / "12x24" (twice per page-setup copy) | verified (12x24 document opens on the 12x24 mat) |
| 0x4B3 | f32 mat outer size: mat + (20, 40) mm | from 12x12 and 12x24 samples |
| ~0x2586, ~0x28F0 | page-setup copies 2 and 3 (after the root block), same layout found from their mat name: copy 2 = page as copy 1 but media id always `auto:auto`; copy 3 = the mat's size, offset 0, `auto:auto`; all three carry the page's margin box | Studio re-saves our three copies unchanged (W2 Letter, W3 12x24) |
| 0x7C5 | record container: `01 [u32 len] [i32 records-1]` | verified: a wrong count makes Studio drop shapes silently |
| 0x7CE | record "Layer 1" (opens the layer) | copied |
| 0xA6C | shape record (one per shape) | written |
| after shapes | record "Layer 0" (closes the layer) | copied |
| 0x1DD4 | root object (877 B), cached content box at +0x2CA.. | written (Studio recomputes it on save) |

### Shape record

```
01 [u32 len] 00
  01 [u32 len]  properties ... ; last child = local geometry:
      01 [u32 len] [i32 subpaths-1]
        subpath: 01 [u32 len] [u8 closed] [i32 vertices-1]
          vertex: 01 [u32 len] [f32 x][f32 y] [handle in][handle out] 00 00 00
  transform: 9 x f32 (3x3, local -> page mm) + 6 x f32 (box center, transformed half-axes) + 5 bytes
  page path: 01 [u32 len] [i32 subpaths-1] { [u32 size][u8 closed][i32 n-1] { f32 x, f32 y, handle, handle } }
  01 [u64 serial]  ... name "Polygon" ... [u32 32][32 lowercase hex id] ...
handle = 00 | 01 f32 dx f32 dy   (offset from the vertex)
```

Studio writes local coordinates in the source's own units with y up and a transform that scales and
flips; the writer writes local = (x, -y) with the matrix diag(1, -1, 1). Studio opened, drew and re-saved
such files with identical geometry (W1, W2). Several subpaths in one record are a compound path.

Style, at offsets from the properties block's start (cutline#6: each set once in Studio 5.0.414 and diffed
against a plain re-save of the same document):

| Offset | Field |
|---|---|
| +0x12 | line color, 4 x f32 RGBA in 0..1 (Studio's default: black) |
| +0x26 | line width, f32 in mm / 100 (2 pt is 0.0070556; 0 is a hairline) |
| +0x6C | after the 2nd "rounded": `00` no fill, or `01` then 4 x f32 RGBA; a fill adds 16 bytes, so the properties block and its children at +0x5 and +0xB grow by 16 |

Studio re-saved a document the writer styled this way with every value kept
(tests/fixtures/studio3/studio5-style).

#### Cut on/off: per line color (cutline#6)

Studio 5 has no per-shape cut switch. Send's "Cut by Line Color" keeps one per line color, and it
exists in a document only once the document has been through Send in that mode. Measured with three saves of
the two-rect style fixture through Send (both on, blue off, red off) and three of a single black square
(Design re-save, on, off). The three cut-off saves are committed
(tests/fixtures/studio3/studio5-style/*-cut-off-by-studio), and the writer reproduces each of them in every field
below.

- **The cut-settings map** (template 0x1023): `01 [u32 len] [u32 mode] 00 [u32 entries - 1]`, then entries
  `[u32 klen] key [u32 elen] body`, where elen counts its own 4 bytes, then a byte, `[u32 len]` and the current key.
  Standard mode: mode 4, ten `layer_@c…`/`layer_@weed:` entries, current key `01` + `@cper:`.
- **"Cut by Line Color"** sets mode 2, appends one 326-byte entry per line color present, keyed
  `layer_@line:RRGGBB` (upper-case hex of the RGB, alpha left out), and makes the current key `00` + `@line:RRGGBB`
  (the row last clicked: in all three saves the color switched off, so the writer names the last color that is
  off). The entries are byte-identical apart from the color, which appears twice, and the cut
  byte at entry offset 77 (`01` cut, `00` don't). Studio always keeps an FF0000 entry, cut on, even with no red
  shape: it comes first in all three Send saves, and when Studio re-saved a writer document whose table lacked one,
  it appended one (fixture one-square-written-cut-off-resaved-by-studio). The writer puts FF0000 first, then the
  other colors in order of first appearance. The order of several non-red colors is unsampled.
- **Each shape's record**: the first of the 5 bytes after its transform goes from `02` to `01`, for every shape,
  whether its color is cut or not. A Design re-save puts it back to `02` and keeps the table (same fixture), so
  it records the page last used, not a setting.
- **What Studio derives for cutting uses only the shapes whose color cuts**: sections 0x30, 0x38 and 0x40 and the
  root object's cached box (at +0x2CA) all match `studio3_derived` run on those shapes alone; with nothing cut they
  are the empty-document values. The thumbnail (0x20) and preview (0x28) still draw every shape.
- Not reproduced: a view float at 0x677 (1.0 to about 0.64, Send's zoom) and the Standard-mode entries' small
  differences between Design re-saves and the template.

Round trip: Studio opened two writer documents with a color switched off (two rects with blue off; one black
square) and re-saved them. It kept every cut flag, mode 2 and sections 0x30/0x38/0x40: Studio reads the table the
writer writes. The square's re-save is committed and tested. No such document has been cut on a cutter.

The writer leaves the map alone unless some Style has `cut=False`, so documents where everything is cut are
unchanged.

#### Score lines (2026-12-24)

Each entry of the table holds an action beside its material and tool, twice, right after `auto`: `no_action`, or
`unknown` in saves by some other releases. Those two are the only values in the repository's 74 Studio files and 7
public Card Maker templates, so what Studio writes for a Score action is not known, and the writer does not guess
one. It switches the Score lines' color off instead, which leaves them uncut until someone turns the color on and
picks an action. A Studio save with one color set to a scoring action would settle it.

### Per-save identifiers

Five ids (document x4, layer group x3 incl. `@surf:<id>`, Layer 1, Layer 0, root object) and root_uuid
(CSV + three base64 copies) change on every save; the writer replaces every copy with fresh random hex.
Each shape record gets its own id and a serial above every serial in the template.

### Derived sections (cutline/studio3_derived.py)

| Section | Content | Match against Studio |
|---|---|---|
| 0x38 / 0x40 | cut commands, each byte XOR 0xA9, separated by 0x03: `FN0 TB50,0 \30,30 Z<h-30>,<w-30>` (20 units/mm, y first), paths as `M`+`E` (relative, max 21 pairs per E) and `BZ0/1` (absolute cubic), `L0 \0,0 M0,0 ...`; 0x40 wraps the same paths in `TG1`/`TG2` (mat) `J1 ... J0` | byte-exact on every Studio sample (cut order rules in derived.py) |
| 0x30 | 98 x u32: [0] len(0x38), [1..4] content box floor(mm*20), [5..8] Z, [21] has shapes, [96] mat | byte-exact on every sample |
| root object +0x2CA | content box as a matrix + center + half axes | byte-exact on every sample |
| 0x28 | 124x172 RGB565 cutter preview, rotated | placement solved, pixel values approximate |
| 0x20 | 512x512 RGBA PNG thumbnail | placement and style match, not pixel-exact |

### Cut order

Studio regenerates the cut streams whenever it saves or sends; Cutline writes them so
that a file is consistent before Studio has touched it. Rules, measured against Studio's
output and exact on 42 of 43 fixtures (the exception is below):

- Subpaths are ordered individually, not by shape. A closed subpath waits until every
  subpath lying wholly inside it (boundary included) has been cut, an island inside a hole
  included (fixture 39).
- From the pen, starting at (0, 0), the next subpath is the cheapest that is not
  waiting, ties going to document order. The cost is √(dx² + (w·dy)²) in millimeters
  (y is the feed axis) with two weights, measured separately: w = 2.04 picks which
  subpath is next (the fixtures allow 2.03–2.09, fixture 35 setting the floor; ladder
  re-saves that are not fixtures put the main geometry's crossover between 2.0 and 2.05), and w = 1.79 picks where a closed
  subpath starts (sample 15's 120-gon allows only 1.711–1.826). One weight cannot do
  both. An open path's starting end is chosen with the pick weight (fixtures 42, 43).
- A closed subpath starts at its cheapest vertex. On an exact tie: the larger y, then the
  larger x if the subpath winds clockwise (y down), else the smaller x (fixtures 13, 16,
  36-41; 40 and 41 are a clockwise triangle and an counterclockwise square, so it is the
  winding, not the shape);
  an open one at its cheaper end, reversed if that is its last vertex.
- Before a picked subpath is cut, subpaths inside its bounding box but not wholly inside
  it are cut first, nearest first. The bounding box decides: a subpath with vertices or
  its centroid inside but its box outside is cut in the normal order (fixtures 27, 28).
  After such a pre-cut, the picked subpath's start is chosen again from the pen, with
  the pick weight (fixtures 29-35: the box probe, an open pre-cut, a curved subpath, a
  compound, the pen ending inside it, a small saving, and sample 19's own cluster entered
  the same way).
- Curved segments are absolute `BZ`; straight runs are relative `E`, at most 21
  pairs each; zero-length subpaths are skipped.

**Exception: sample 19.** There Studio keeps the start the octagon had when it was
picked, though ten probes choose again (seven are fixtures 29-35; the rest, and a rebuild
of all of 19's shapes that reproduces the kept start, are Studio re-saves recorded on
cutline#5, not in this tree). Its cluster alone does not reproduce it, so the cause lies in
the other shapes or the route to them; it was not found. The test pins 19's cut stream as
differing only at the octagon. Studio regenerates the streams whenever it saves or sends
(above), so this affects only a file's cached order.

The weights are fits to measured crossovers, not decoded constants.

### Registration marks (Studio 5.0.556.1, 2026-12-10)

Read from Studio saves of a blank Letter page with one Print & Cut setting changed per save, offsets from the
page block's content (0x454 in every sample, so the page size is at +0x29):

| Offset | Field |
|---|---|
| +0x04 | u8 Enable Registration Marks: 0 off, 1 on |
| +0x05 | 4 x f32 insets in mm: left, top, right, bottom (one Inset value writes all four) |
| +0x15 | 2 x u32, both 1 in every sample: the mark kind (unknown; Cutline refuses other values) |
| +0x1D | f32 arm length in mm (Studio caps it at 0.787 in) |
| +0x21 | f32 thickness in mm |
| +0x25 | f32 2.0 in every sample (unknown) |
| +0x41 | u8 page Inverted (More Settings): 1 turns the page 180°, with the angle stored as π nearby |

The same values repeat in the page-setup copies. Card Maker's templates carry marks the same way: inset 10.008
mm, thickness 0.991 mm, and arm lengths that match Cutline's Card Maker layout table (8.026 mm Letter, 9.398
mm A4). Cutline reads these for Send and for Design's Page Setup, and refuses Inverted marks and other kinds.

Copies 1 and 2 hold the same values. Copy 3, which holds the mat, adds the mat's extra width to the right inset
and its extra height to the bottom one: 15.875 mm insets on a landscape Letter page on the 12x12 mat are stored
there as 15.875, 15.875, 41.275 and 104.775 mm, in all ten saves. The writer turns the marks on in all three
copies the same way (2026-12-11), from Page Setup's three-mark pattern, and leaves the kind and the field at
+0x25 as the template has them. Studio has not yet opened a document with marks Cutline wrote.

### Placed images (Studio 5.0.556.1, 2026-12-10)

Read from saves of a merged 200 x 100 PNG, then moved, resized, flipped, and saved beside a rectangle.

Section 0x18 is the image table: `01`, u64 length, i64 entries − 1 (−1 when empty), then per entry a u64
entry length that counts itself, a u64-prefixed key (`pic.png_3879737812`), a u64 (72 in the sample), a
u64-prefixed file name, u64 width, height and resolution (200, 100, 300: Studio places at 300 dpi whatever the
file says), more fields, and the file itself after a u64 length. The PNG was stored byte for byte.

A placed image is a shape record whose properties carry `rounded`, `05`, then a u32-prefixed table key
(at +0x32 in the sample, where a vector shape keeps its fill at +0x6C). Its transform at the end of the
properties block maps a −1..1 square to the page: (a, b, tx, c, d, ty) with a and d the half width and half
height in mm and (tx, ty) the center; a horizontal flip negates a. The record also carries the image's frame
as a path, which Studio does not cut, and which Cutline therefore skips. A rotation turns both axes: the
45° clockwise sample has a = c and b = −d. Cutline opens images in Design as placed images, moved, scaled,
turned and flipped as saved, and leaves out a slanted one (axes not at right angles) with a note.

Compared byte by byte with a Polygon record, an image's record differs only here (2026-12-24; offsets from the
properties block's start):

| Offset | Polygon | Image |
|---|---|---|
| +0x05 | `02` | `01` |
| +0x10 | `00 01`, line color, width, cut style | 12 zero bytes: no line |
| fill | `00`, or `01` and a color | `05`, u32 length, the key |
| 10 bytes after the fill | `01` | `00` (unexplained) |
| +0xB0 for a Polygon | `00` | `01`, 9 x f32 taking image pixels to the −1..1 square: 2/width, 0, −1, 0, 2/height, −1, 0, 0, 1 |

After the 3x3 matrix come the center and then a, c, b, d. The writer gives the same bytes as Studio for the four
saved images, apart from the serial and id, the byte after the transform (`01` in three saves, `02` in one), and
the last bit of some rotated coordinates.

The table entry was checked against three more files: two older saves with JPEGs, shared by a planner blog
(Studio 3), and one from the MIT-licensed [shadow-garage](https://github.com/spuder/shadow-garage) with a transparent
PNG (5.0.539). They are not in the repository. After the size and resolution, 32, 0, 992 and a zero byte are the same
in all of them, whatever the image, and 8 zero bytes follow the file. A key is `name_number`, or 32 hex digits with
the file name `unknown`; the writer uses the second form, with random digits, which shadow-garage reports Studio
5.0.539 opens. Studio has not opened a file with an image Cutline wrote.

### Limits

- The PNG thumbnail and cutter preview do not show placed images until Studio saves the file.
- The cutter preview (section 0x28) and the PNG thumbnail match Studio's placement and
  style but not its pixels.
- Every shape takes the template's layer and its material, action and tool settings; line color,
  width, fill and cut on/off come from its Style. Text is not written; registration marks are
  written only in the three-mark pattern with Card Maker's 5 mm square.
- The document's list of what it uses (the `@all :` block, the eighth in the root block) stays as in the
  template: one black line and no fill. In Studio's own files it names the line colors (`@line:`), fill colors
  (`@fill:`), and, when there are images, `@noli:` and `@text:` for no line and a picture fill. Studio rebuilds
  it: two colored rectangles written with the template's list opened in 5.0.414, and its save listed their
  colors. That has not been seen with an image. No sample settles the order of more than two colors.
- With registration marks on, Studio's saved cut commands also hold the mark search. The written ones hold only
  the shapes. (Both compared 2026-12-24.)
- Only Studio 5.0.414 was studied, and no written document has been cut on a cutter.

## StencilCraft documents

Cutline reads and writes StencilCraft's native document, `.stencilcraft`, so a
design made in StencilCraft can be cut on a Silhouette and a Cutline design can
be finished in StencilCraft. The code is `cutline/stencilcraft.py` (reading and
writing) and `cutline/kerf.py` (kerf compensation), standard library only;
kerf compensation and Design's other filled-path tools use the GEOS library
Cutline already uses for Offset.

Checked on 2026-12-09 and 2026-12-10 against StencilCraft at commit
`274cccb8572be54529b23f58beaa56059e720b23` and the format's definition in
craft-libs at commit `a9949872bd91ecf6bcec4e86339e3f50ad007fb9` (the
`craft-stencilcraft-format` and `craft-stencilcraft-document` crates, and
StencilCraft's `crates/kerf`). The Rust source was read as the specification;
the Python is written from that reading. The oracle was StencilCraft's own
nightly command-line tool (`stencilcraft-nightly-cli`, SHA-256
`61e9e31cedb6493c6628044109cee1e5c822a255931efc8b9ae0cba6bf62a6c2`); its output
for the checks the tests repeat is in `tests/fixtures/stencilcraft/oracle/`.

### Import and export

- Send: Open… and Open Cut Template… in both windows read the cut paths.
- Design: Open… opens a document as a design (layers, curves, fills, holders,
  kerf, placed images, text, groups, grid and snap); Import… and files dropped
  on the canvas merge the same whole design into the open one (below). Save As
  writes a `.stencilcraft` when the name ends in `.stencilcraft` (Qt offers it
  as a file type), with Design's grid and snap settings.
- Send, More Cut Options: Kerf (mm) in the Blade group in both windows, and a
  Blade kerf group below it (one width per blade, corner join, corner limit).
  A document whose kerf applies to output sets Kerf (mm) for both tool holders.
- Command line: `cutline import FILE.stencilcraft`, `cutline cut --from
  FILE.stencilcraft`, and `cutline export DESIGN OUT.stencilcraft` (from a
  `.scc-template` design or a `.stencilcraft` document).
- A `.2mf` package can carry a StencilCraft document (see below).

### The file

One JSON object. A header, `"stencilcraft": {"name": "stencilcraft",
"version": 2}`, sits beside the document fields. Version 2 is the only one
StencilCraft reads and writes; Cutline refuses a newer version with a message
saying so, and refuses the obsolete development version 1 as StencilCraft does.
Unknown top-level members are ignored, as StencilCraft ignores them. Lengths are
millimeters, origin top left, y down, as on Cutline's sheet.

### Cut paths

StencilCraft's own cutter output (its `cut` command, checked on a document with
one shape per case) holds the visible members of its visible, non-Guide
operations, and nothing else. Cutline follows that:

| StencilCraft | Send | Design |
|---|---|---|
| cut, kiss-cut, die-cut, print-then-cut passes | cut | action Cut |
| score pass | cut, in its layer's Score group | action Score |
| draw, engrave, perforate, punch passes | left out, with a warning | action None, kind kept |
| a shape in no operation, or only in Guide or hidden ones | left out (StencilCraft does not send it) | action None; the Guide or hidden operations are written back |
| contours listed in a shape's `hidden_contours` | left out, counted in the warnings | left out, counted in the notes; written back unless the object is reshaped |
| hidden shape, or every layer it is on hidden | left out | kept, hidden |
| send preview set to Ignore | left out | action None |
| shape centered on an extra page | left out (main board only) | kept |
| tool 1 / tool 2 in the send preview | that tool holder's group | the object's tool holder |
| "outline only" tool assignment | the outer outline cut with that holder; the contours inside it not cut | the outline with that holder, grouped with the inner contours set not to cut; written back as one outline-only shape |
| locked shape, layer or operation | cut as any other | kept locked |

StencilCraft's cutter output also blade-cuts draw, engrave, perforate and punch
passes. Cutline does not: a blade would cut through what was meant to be drawn,
engraved, dashed or punched. Open the file in Design and set them to Cut to
include them.

Design's Send cuts the same paths as sending the document itself, but not always
in the same order: where a shape's open contour is drawn between its closed
ones, Design cuts the closed ones first and the open one after them (it keeps a
shape's closed contours as one compound object, so a hole stays a hole when the
kerf moves it), while the document itself is cut in the order it was drawn.

### Kerf

Kerf is a cut setting (2026-12-10), not a page setting. A tool holder cuts with:

1. its own override, **Kerf (mm)** in the Blade group of Send's More Cut
   Options, when one is set. 0 is no compensation, whatever the blade or a document says. The
   field's lowest value, "Blade's kerf", is no override;
2. else the kerf saved for its blade, in the **Blade kerf** group of More Cut
   Options: one width per blade, every one 0 until set, kept in `settings.json`
   under `blade_kerf_mm`. The blade is the one chosen in Blade, else the one
   the cutter reports. A reported "Kraft blade" does not say 2 mm or 3 mm, so
   it has a kerf only when both are saved the same;
3. else none. When blades have a kerf saved and a holder's blade cannot be
   told, the job says no kerf was applied on that holder.

Which contours are holes: a StencilCraft document, an SVG or a Design project
says which contours make one shape, and a contour inside an odd number of its
own shape's others is a hole. A DXF, a Studio file or a PDF says nothing of
that, so all of its contours are taken together: a washer drawn as two circles
cuts its hole smaller, and an island inside the hole is solid again. A color
filter keeps only the contours of that color, so a hole cut on its own color
without its outline is taken for an outline and moves outward.

The corner join and limit are one pair for the window, in the Blade kerf group.
A Layer, Line or Fill job compensates each group for the holder that cuts it;
a Standard job for the one holder it uses. The generated card layout and the
published card layouts are never compensated (a job with a kerf says so), nor
are calibration and test cuts. Every time a kerf is applied the job says so,
with the holder, the width and where the width came from.

A document's kerf (width and whether it applies to output) is read, kept with
the design and written back unchanged; only `cutline export`'s `--kerf`
options still edit it. When the
document says it applies to output, and the width is one Cutline takes (over 0,
up to 10 mm), opening it in Send or sending it from Design applies it as the
override for both tool holders, with its corner join and limit, and displays a
message.
That happens once per document: a value typed afterwards stays when the same
document is sent again. Other artwork takes the document's override away again;
a typed override lasts the session. A kerf that does not apply, or is wider
than 10 mm, sets nothing, and the import summary says why.

StencilCraft's model has no corner join or limit; Cutline keeps those in its
own member (below), defaulting to miter with a corner limit of 4, StencilCraft's
default. A kerf wider than the 10 mm Cutline takes is written back unchanged.

On the command line, per tool holder, the first of: `--kerf [HOLDER:]MM` (MM
from 0 to 10; `2:0.3` is holder 2 alone; 0 is none); the document's own kerf
when it applies, or when `--apply-kerf` asks with no width; the kerf saved for
`--blade [HOLDER:]BLADE`. `--apply-kerf MM` is `--kerf MM` for both holders.
`--kerf-join miter|round|bevel` and `--kerf-limit N` go with any of them.

Paths are read and drawn uncompensated everywhere: the kerf is applied when
the job is built (`job.build`, with `kerf.compensate_paths`), to the paths each
holder cuts. A Print & Cut bundle exported from a design holds the drawn
outlines; the kerf is whatever Send cuts it with. The StencilCraft nightly does
not apply a document's kerf in its own `cut` or `run` commands without
`--apply-kerf`; Cutline follows what the document says.

The rules are StencilCraft's: only plain cut passes are compensated (not kiss
cuts, die cuts or the rest); each closed contour moves half the width, outward
when solid and inward when it is a hole in its own shape (a contour inside an odd
number of the shape's other contours); separate shapes are each solid, so a
stencil frame drawn as two shapes grows both; open contours stay as drawn; a hole
narrower than the kerf is cut on its drawn line. Corners that open are joined
miter (beveled when the miter would be longer than the limit times the offset),
round or bevel.

Cutline's Offset machinery (GEOS buffers) does the offsetting, one contour at a
time. Two things differ from Offset and are handled in `cutline/kerf.py`: GEOS
cuts a too-long miter off at the limit, where StencilCraft bevels it, and GEOS
may start a contour elsewhere or run it the other way, where StencilCraft keeps
the drawn start and direction. A hole's corners that open as it moves in are
beveled past the limit by the same rule; no StencilCraft output covers that case.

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

### Output format

`cutline export`, and Save As in Design, write version 2 documents. Every one
was checked by loading it in the StencilCraft nightly: none gave an error or a
warning.

| Cutline | StencilCraft |
|---|---|
| Page size | board |
| Rectangles, lines, straight compound paths, text outlines, traced outlines | straight lines |
| Rounded rectangles | lines and exact quarter-circle cubics |
| Ellipses | four cubic arcs (within 0.03 % of the radius) |
| Paths and compound paths with curves | their own cubics; rotation and flips carried exactly |
| Layers, their order, visibility and locks | layers |
| Each layer's Cut objects, Score lines | a cut operation, a score operation; a layer whose Cut is off writes them hidden, and its objects open again with their actions (only those Cutline hid: an object in a hidden operation of the document's own stays None) |
| Passes override | the operation's passes |
| Hidden, locked objects | hidden, locked shapes |
| Line and fill color, line width | line_color, fill_color, stroke_width_mm |
| Gradient fill | fill_gradient (Cutline's angle runs top to bottom at 90°, StencilCraft's bottom to top) |
| Pattern fill | fill_pattern |
| Tool holder 1 or 2 | send tool1 or tool2 |
| Groups | groups |
| Guides | guides |
| Kerf width and whether it applies | kerf |
| Object names, layer materials, holders and overrides, the kerf's join and limit, the operations hidden for a layer whose Cut is off | Cutline's own `"cutline"` member, which StencilCraft ignores and drops if it saves the file |

The file is written to a temporary file beside the target, read back by
Cutline's own reader, and only then renamed over the target, so a failed save
leaves the old file. Placed images are written as StencilCraft placed images
(a traced one with its outline too, as a shape of its own); edited text as live
text (see Text).

StencilCraft has no field for Page Setup's registration marks (its only
registration setting prints its own sheet, 12 mm larger than the board on every
side; see Registration marks), line styles, shadows or the cutting mat, and
sketch fills and edges are saved as their outlines only, set not to cut when the fill or edge leaves the outline out. They are not written, and the save's notes name each one (Save As in both windows,
`cutline export`); a dashed or dotted line is written solid.

### Round trips

An object reshaped in Design (warped, sliced, converted to a path, or split by
Tile Design's cut files) keeps how it is cut, such as kiss cut, and its
operation's settings. Tile Design's Print & Cut file cannot hold them, and its
window says so.

A StencilCraft document opened in Design and saved again keeps its shapes and
settings: each shape's own path (exact curves, hidden contours, text) is written back
unless the object was reshaped, in which case its new outline is written; and
the content Design does not show (laser settings, Guide and hidden operations,
extra pages, board setup, title and notes, a kerf wider than Cutline takes) is
kept in the design and written back. Operations are written one per layer and
kind, each with the settings of the operation its objects came from, so two
operations of one kind on one layer come back as one. A StencilCraft-written
document with text, a placed image, nested named groups, an outline-only shape,
grid and snap settings (tests/fixtures/stencilcraft/oracle/features.stencilcraft)
came back with the same paths, text, production settings, image, groups, grid
and snap, and StencilCraft exported the same SVG paths from it (2026-12-10). A design saved as `.scc-template` keeps it too (project version
13), up to the 16 MiB of kept data a project holds: Cutline refuses to save a
larger one as a project, which it could not open again, and says to save it as
`.stencilcraft`. Checked 2026-12-09 with all five StencilCraft examples (the four fixtures
and editor-herbs-label): opened in Design, saved, and loaded in the StencilCraft
nightly without warnings, each exported the same SVG paths as the original.
Operation settings `strategy`, `fill`, and `raster` (StencilCraft commit
`ff90aab4`) are tracked as unused settings when present, trigger a warning in
`load()` stating that Cutline cuts outlines only, and round-trip in the kept
`operations` list. Compressed SVG (`.svgz`) files import through the same SVG
path with an incremental 50 MiB decompressed limit.

A Cutline design written and read back keeps its layers, kerf, guides, names,
holders, actions, visibility and locks. Rectangles, rounded rectangles and
ellipses come back as paths with the same outline. Objects with several
contours come back as compound paths: their curves are kept flattened in
Design, and exact curves are written back unless they are reshaped.

### Merging on Import and drop

Import… and a dropped `.stencilcraft` add the document's whole design on top of
the open one, as one undo step. Its layers come after the open design's; a layer
it shares by name with the open design takes its objects with the open design's
settings. Its groups are renumbered past the open design's. The page, mat and
registration stay the open design's. Kerf: the open design keeps its own when it
has one, and the import's kerf is not taken (the note says so); a design with
none takes the import's, which Send then takes as above. The import's operations (with their laser settings),
groups (names and nesting) and unreadable images are kept with the open
design's and written back, its StencilCraft ids moved clear of the open
design's. Its document settings (board setup, extra pages, title and notes,
grid, snap) are taken only by a design that has none of its own; otherwise the
note names those not taken.

### Placed images

StencilCraft's placed images open as Cutline placed images (never cut, printed
on the Print & Cut sheet like Cutline's own) at their place and size, and are
written back with the same pixels, place and size. An image is decoded within
the limits Cutline sets for placed images (one PNG frame, at most 3,200 pixels a
side, Pillow's decompression-bomb check); one it cannot read is not shown, kept,
written back unchanged, and named in the notes. A traced image (a sticker) is
written as its image and its cut outline, a shape of its own, so it opens
again as a placed image and an outline. StencilCraft's images do not turn or
flip, so a turned one is written upright in its box, saying so.

### Text

StencilCraft's live text opens as editable Cutline text when Cutline can draw it
the same: straight text in an installed font with a regular, bold, italic or bold
italic style, no letter nudges, vertical text, underline, weld, kerning off or
turn since layout, and Cutline's own outline of it (Pango) lands within 0.1 mm of
StencilCraft's stored outline (StencilCraft's example "Cut me" in DejaVu Sans
36 pt: 0.07 mm; "Ab" in DejaVu Serif Bold 48 pt: 0.02 mm). Otherwise it stays an
outline and the notes say why. Cutline text that is underlined
or in mixed styles is written as its outline. Unchanged text is written back exactly. Text
edited in Cutline is written as StencilCraft live text (string, font, size,
spacing, alignment, and the anchor at the first line's baseline, computed from
Cutline's layout: an edit of "Cut me" to "Cut you" kept the anchor at 15, 120 mm
within 0.001 mm) with Cutline's outline. StencilCraft opens it without warnings,
but its text.edit will not lay it out again ("was edited as a path since its text
was laid out"): its outline is Cutline's layout, not StencilCraft's.

### Groups, grid and snap

StencilCraft's groups nest and have names; Cutline's are flat. A nested group
opens as its outermost group, and is written back as it was (names and nesting)
when its members are the same; a changed group is written flat, keeping its
name while it still holds some of the shapes it had. Grid spacing, subdivisions and visibility, and snap to grid and to objects,
set Design's grid and snapping controls when the document opens, and Design's
settings are written back on Save As (StencilCraft's other snap settings, such as
points and tolerance, stay as they were).

### Registration marks (print and cut)

**Never cut-tested** (2026-12-10). Everything below was checked by building and
decoding command streams and by comparing with StencilCraft's own output; no
cutter has scanned or cut a StencilCraft sheet with Cutline. Run Test Registration
on scrap before using good material.

A board whose page setup says `"registration_marks": true` is printed by
StencilCraft's `print-cut` command on a page 12 mm larger than the board on every
side (124 x 174 mm for a 100 x 150 mm board), the board drawn 12 mm in, with three
marks at the page corners: a filled 6 x 6 mm square at (0, 0), and L marks at the
top-right and bottom-left corners, arms 6 mm long and 1.5 mm thick, their outer
corners on the page corners. Checked 2026-12-10 with the nightly's `print-cut` on
every fixture (the margin and marks do not change with the board) and on
`tests/fixtures/stencilcraft/oracle/print-cut.stencilcraft`, which StencilCraft
itself wrote from its Print & Cut template.

In Cutline's terms that is inset 0, a 6 mm square, 6 mm arms, 1.5 mm lines, and
L marks placed by their **outer edge** (Card Maker's are placed by their center
lines). Design opens such a document on that sheet: the page is the board plus
the margin, every object sits 12 mm in, and Page Setup shows StencilCraft's marks,
with the never-cut-tested warning in the import notes and in Page Setup. Send and
`cutline cut --from` register against the same marks, whatever Send's own mark
settings say (a warning says when they differ). Save As writes the board back
inside the sheet: the board size, every object 12 mm back, and
`registration_marks` kept (removed if marks are switched off in Design; if
Page Setup's marks were changed, StencilCraft still prints its own, and the notes
say so). Import into an open design keeps that design's page and marks and the
objects' board positions (on a design itself opened on the printed sheet, on its
board, 12 mm in). A document without print-and-cut marks opens, sends and
saves exactly as before.

**What the cutter is told.** On a Cameo 4: `TB51,120` and `TB53,30` (the 6 mm arm
and 1.5 mm line, in the encoding of Studio's captured `TB51,200 TB53,20` for 10 mm
and 1 mm), and `TB123,3465,2465,0,0`: marks 173.25 mm and 123.25 mm apart,
searching from the page corner. Other models are sent the reference `TB51,400
TB53,10`, as for every sheet. No command carries the square's size, so the cutter
is never told it is 6 mm; nor is it told the inset, only where to start searching.

**Compared with StencilCraft's own dry run** (`cut --model cameo-4 --regmarks
124,174,0,0 --regmark-search`, kept as `oracle/print-cut-regmarks.txt`), command by
command:

| StencilCraft | Cutline | Reading |
|---|---|---|
| `TB51,400` | `TB51,120` | StencilCraft sends the reference default (20 mm) whatever it printed. Cutline tells a Cameo 4 the printed 6 mm, as Studio does for its own marks. |
| `TB53,10` | `TB53,30` | The same for the line: StencilCraft says 0.5 mm, it prints 1.5 mm. |
| `TB54,0,0` | (not sent) | Not in Studio's captured sequence or inkscape-silhouette; meaning unknown. Cutline does not send unsourced bytes. |
| `TB123,3480,2480,0,0` | `TB123,3465,2465,0,0` | StencilCraft measures to the L's outer edge (174 x 124 mm). Cutline measures to the L's center lines, as for every sheet it has cut and as its PDF mark check measures them: 173.25 x 123.25 mm. Neither has been cut; this 0.75 mm is the number most worth a Test Registration. |
| `M200,200` (first cut) | `M440,440` | StencilCraft cuts the board as if it started at the first mark, 12 mm off what it prints (its issue 211; its `--regmarks` cannot take the sheet's true origin, which is at -12, -12 on the board). Cutline cuts where the board is printed: (22, 22) mm from the square. |

The mat set-up differs too (StencilCraft `TG2` and a 3000 mm window; Cutline
picks the 12 x 12 mat the sheet fits, `TG1`), as for any job.

**StencilCraft's printed marks are not L's.** The nightly's `print-cut` SVG draws
each corner mark as one outline that doubles back, so it fills as a block: at the
top-right a 4.5 mm square and a thin triangle, at the bottom-left a 4.5 x 6 mm
block and a 1.5 mm square (rendered with `rsvg-convert` and measured,
2026-12-10; Cutline's PDF mark check reports both as the wrong shape, held by a
test). A cutter looking for L's may not find them. Cutline's own Export Print & Cut
of the same design prints whole L's at the same place and size, which the PDF
check finds within 0.2 mm; print from Cutline until StencilCraft is fixed.

### Non-cut fields

Reported in the warnings when present:

- Operation settings: power, speed, focus, kerf and the rest are laser numbers,
  never mapped onto Cutline's force, speed or depth. Passes become a layer's
  Passes override when the layer's operations agree on them and the number is in
  Cutline's range. All are kept for writing back.
- Board mirror: when set, the board is cut mirrored left to right and Send
  reports that state; the board appears unmirrored in Design while the setting
  is preserved.
- Registration marks: mapped since 2026-12-10, never cut-tested (see above).
- Material names, Attach groups and manual mats, extra pages, title and notes:
  kept for writing back, not shown in Design.

### StencilCraft designs in a `.2mf`

A design opened from a StencilCraft document, edited in Design and sent to
Send, is saved by Save Design and Material as its Cutline project (version 2),
not as a StencilCraft document: the project keeps everything Cutline has (line
styles, shadows, image effects, text on a path) as well as the StencilCraft data
kept for writing back, while a StencilCraft document would drop what Cutline has
that StencilCraft does not. Use **File → Save As…** in Design to save it as
`.stencilcraft`.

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

### Untrusted input

A file over 50 MiB is refused before it is parsed. Caps: 100,000 shapes, 10,000
layers, 10,000 operations, 100 pages, 1,000 guides, 100,000 groups, 1,000,000
path elements, 1,000,000 layer and operation memberships, and 1,000,000 points
after curves are flattened; coordinates beyond a kilometer are refused. Every
malformed input (truncated JSON, a value of the wrong type, NaN, a path that does
not start with MoveTo, an unknown operation kind, a duplicate shape id) is
refused with a message naming the fault, and nothing is imported. Memberships
naming a shape that does not exist are dropped, as StencilCraft drops them on
load. Cutline's own member is used only where it checks out, and a warning says
when it does not.
