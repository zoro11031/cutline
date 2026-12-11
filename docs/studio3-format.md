# Writing `.studio3` documents

`cutline/studio3_document.py` writes complete Silhouette Studio 5 documents: any number
of shapes, closed and open paths, cubic Béziers, compound paths, a page size, and the
12×12 or 12×24 CAMEO mat. `cutline/studio3_derived.py` recomputes the sections Studio
derives from geometry. This page records how the layout was established and what each
part of the writer rests on.

## Method (2026-12-03)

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

## Container

| Where | What |
|---|---|
| 0x000 | `silhouette05;` |
| 0x010..0x078 | 14 x u64 section lengths. Sections follow 0x400 end to end; 0x400 + sum = file size. |
| 0x3E8.. | three u64 (500000414, 300000000, 300000000): version numbers (guess) |
| 0x400 | section 0x10: the document. `silhouette05;` again, then the root block at 0x40D |
| after it | 0x18 image table (17 B when empty, see below); **0x20 PNG thumbnail**; 0x28 RGB565 preview 124x172; 0x30 u32 array (content box in 1/20 mm at [1..4]); **0x38, 0x40 cut-command streams, XOR 0xA9**; 0x58 CSV + root_uuid; 0x60/0x68/0x78 base64 JSON with root_uuid |

Blocks are `01 [u32 len] body`, ending at start + 1 + len.

## Document section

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

## Shape record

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

### Cut on/off: per line color (cutline#6)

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

## Per-save identifiers

Five ids (document x4, layer group x3 incl. `@surf:<id>`, Layer 1, Layer 0, root object) and root_uuid
(CSV + three base64 copies) change on every save; the writer replaces every copy with fresh random hex.
Each shape record gets its own id and a serial above every serial in the template.

## Derived sections (cutline/studio3_derived.py)

| Section | Content | Match against Studio |
|---|---|---|
| 0x38 / 0x40 | cut commands, each byte XOR 0xA9, separated by 0x03: `FN0 TB50,0 \30,30 Z<h-30>,<w-30>` (20 units/mm, y first), paths as `M`+`E` (relative, max 21 pairs per E) and `BZ0/1` (absolute cubic), `L0 \0,0 M0,0 ...`; 0x40 wraps the same paths in `TG1`/`TG2` (mat) `J1 ... J0` | byte-exact on every Studio sample (cut order rules in derived.py) |
| 0x30 | 98 x u32: [0] len(0x38), [1..4] content box floor(mm*20), [5..8] Z, [21] has shapes, [96] mat | byte-exact on every sample |
| root object +0x2CA | content box as a matrix + center + half axes | byte-exact on every sample |
| 0x28 | 124x172 RGB565 cutter preview, rotated | placement solved, pixel values approximate |
| 0x20 | 512x512 RGBA PNG thumbnail | placement and style match, not pixel-exact |

## Cut order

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

## Registration marks (Studio 5.0.556.1, 2026-12-10)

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

## Placed images (Studio 5.0.556.1, 2026-12-10)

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

## Limits

- The cutter preview (section 0x28) and the PNG thumbnail match Studio's placement and
  style but not its pixels.
- Every shape takes the template's layer and its material, action and tool settings; line color,
  width, fill and cut on/off come from its Style. Text and images are not written; registration marks are
  written only in the three-mark pattern with Card Maker's 5 mm square.
- Only Studio 5.0.414 was studied, and no written document has been cut on a cutter.
