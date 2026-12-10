# StencilCraft documents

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

## Where it comes in and goes out

- Send: Open… and Open Cut Template… in both windows read the cut paths.
- Design: Open… opens a document as a design (layers, curves, fills, holders,
  kerf, placed images, text, groups, grid and snap); Import… and files dropped
  on the canvas merge the same whole design into the open one (below). Save As
  writes a `.stencilcraft` when the name ends in `.stencilcraft` (Qt offers it
  as a file type), with Design's grid and snap settings.
- Send, Cut Settings: Kerf (mm) under Blade in both windows, and a Blade kerf
  group in Advanced Options (one width per blade, corner join, corner limit).
  A document whose kerf applies to output sets Kerf (mm) for both tool holders.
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
| a shape in no operation, or only in Guide or hidden ones | left out (StencilCraft does not send it) | action None; the Guide or hidden operations are written back |
| contours listed in a shape's `hidden_contours` | left out, counted in the warnings | left out, counted in the notes; written back unless the object is reshaped |
| hidden shape, or every layer it is on hidden | left out | kept, hidden |
| send preview set to Ignore | left out | action None |
| shape centred on an extra page | left out (main board only) | kept |
| tool 1 / tool 2 in the send preview | that tool holder's group | the object's tool holder |
| "outline only" tool assignment | the outer outline cut with that holder; the contours inside it not cut | the outline with that holder, grouped with the inner contours set not to cut; written back as one outline-only shape |
| locked shape, layer or operation | cut as any other | kept locked |

StencilCraft's cutter output also blade-cuts draw, engrave, perforate and punch
passes. Cutline does not: a blade would cut through what was meant to be drawn,
engraved, dashed or punched. Open the file in Design and set them to Cut to
include them.

Design's Send cuts the same outlines as sending the document itself, with these
differences:

- Order. Where a shape's open contour is drawn between its closed ones, Design
  cuts the closed ones first and the open one after them (it keeps a shape's
  closed contours as one compound object, so a hole stays a hole when the kerf
  moves it), while the document itself is cut in the order it was drawn.
- Points on a curve. Design flattens a curve with fewer points than the
  document route. The two outlines were within 0.025 mm of each other on the
  curves measured (2026-12-10), not the same points.
- A closed contour of two points, and a closed curve with a single anchor, are
  cut from the document itself and left out by Design, which says so when the
  document opens. Saving back to StencilCraft from Design does not write them.
- A document set to cut mirrored is mirrored from the document itself and not
  by Design, which says so when the document opens.

## Kerf

Kerf is a cut setting (2026-12-10), not a page setting. A tool holder cuts with:

1. its own override, **Kerf (mm)** under Blade in Send's Cut Settings, when one
   is set. 0 is no compensation, whatever the blade or a document says. The
   field's lowest value, "Blade's kerf", is no override;
2. else the kerf saved for its blade, in the **Blade kerf** group of Advanced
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
cuts its hole smaller, and an island inside the hole is solid again. A colour
filter keeps only the contours of that colour, so a hole cut on its own colour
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
up to 10 mm), opening it in Send or sending it from Design sets the override of
both tool holders to it, with its corner join and limit, and a message says so.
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
miter (bevelled when the miter would be longer than the limit times the offset),
round or bevel.

Cutline's Offset machinery (GEOS buffers) does the offsetting, one contour at a
time. Two things differ from Offset and are handled in `cutline/kerf.py`: GEOS
cuts a too-long miter off at the limit, where StencilCraft bevels it, and GEOS
may start a contour elsewhere or run it the other way, where StencilCraft keeps
the drawn start and direction. A hole's corners that open as it moves in are
bevelled past the limit by the same rule; no StencilCraft output covers that case.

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
| Each layer's Cut objects, Score lines | a cut operation, a score operation; a layer whose Cut is off writes them hidden, and its objects open again with their actions (only those Cutline hid: an object in a hidden operation of the document's own stays None) |
| Passes override | the operation's passes |
| Hidden, locked objects | hidden, locked shapes |
| Line and fill colour, line width | line_color, fill_color, stroke_width_mm |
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
side; see Registration marks), line styles, shadows or the cutting mat. They are not
written, and the save's notes name each one (Save As in both windows,
`cutline export`); a dashed or dotted line is written solid.

## Round trips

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

A Cutline design written and read back keeps its layers, kerf, guides, names,
holders, actions, visibility and locks. Rectangles, rounded rectangles and
ellipses come back as paths with the same outline. Objects with several
contours come back as compound paths: Design keeps their curves flattened, and
writes the exact curves back unless they are reshaped.

## Merging on Import and drop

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

## Placed images

StencilCraft's placed images open as Cutline placed images (never cut, printed
on the Print & Cut sheet like Cutline's own) at their place and size, and are
written back with the same pixels, place and size. An image is decoded within
the limits Cutline sets for placed images (one PNG frame, at most 3,200 pixels a
side, Pillow's decompression-bomb check); one it cannot read is not shown, kept,
written back unchanged, and named in the notes. A traced image (a sticker) is
written as its image and its cut outline, a shape of its own, so it opens
again as a placed image and an outline. StencilCraft's images do not turn or
flip, so a turned one is written upright in its box, saying so.

## Text

StencilCraft's live text opens as editable Cutline text when Cutline can draw it
the same: straight text in an installed font with a regular, bold, italic or bold
italic style, no letter nudges, vertical text, underline, weld, kerning off or
turn since layout, and Cutline's own outline of it (Pango) lands within 0.1 mm of
StencilCraft's stored outline (StencilCraft's example "Cut me" in DejaVu Sans
36 pt: 0.07 mm; "Ab" in DejaVu Serif Bold 48 pt: 0.02 mm). Otherwise it stays an
outline and the notes say why. Unchanged text is written back exactly. Text
edited in Cutline is written as StencilCraft live text (string, font, size,
spacing, alignment, and the anchor at the first line's baseline, computed from
Cutline's layout: an edit of "Cut me" to "Cut you" kept the anchor at 15, 120 mm
within 0.001 mm) with Cutline's outline. StencilCraft opens it without warnings,
but its text.edit will not lay it out again ("was edited as a path since its text
was laid out"): its outline is Cutline's layout, not StencilCraft's.

## Groups, grid and snap

StencilCraft's groups nest and have names; Cutline's are flat. A nested group
opens as its outermost group, and is written back as it was (names and nesting)
when its members are the same; a changed group is written flat, keeping its
name while it still holds some of the shapes it had. Grid spacing, subdivisions and visibility, and snap to grid and to objects,
set Design's grid and snapping controls when the document opens, and Design's
settings are written back on Save As (StencilCraft's other snap settings, such as
points and tolerance, stay as they were).

## Registration marks (print and cut)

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
L marks placed by their **outer edge** (Card Maker's are placed by their centre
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
| `TB123,3480,2480,0,0` | `TB123,3465,2465,0,0` | StencilCraft measures to the L's outer edge (174 x 124 mm). Cutline measures to the L's centre lines, as for every sheet it has cut and as its PDF mark check measures them: 173.25 x 123.25 mm. Neither has been cut; this 0.75 mm is the number most worth a Test Registration. |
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

## What is read but not used for cutting

Reported in the warnings when present:

- Operation settings: power, speed, focus, kerf and the rest are laser numbers,
  never mapped onto Cutline's force, speed or depth. Passes become a layer's
  Passes override when the layer's operations agree on them and the number is in
  Cutline's range. All are kept for writing back.
- Board mirror: when set, Send cuts the board mirrored left to right and says
  so; Design shows it unmirrored and keeps the setting.
- Registration marks: mapped since 2026-12-10, never cut-tested (see above).
- Material names, Attach groups and manual mats, extra pages, title and notes:
  kept for writing back, not shown in Design.

## .2mf packages

A design opened from a StencilCraft document, edited in Design and sent to
Send, is saved by Save Design and Material as its Cutline project (version 2),
not as a StencilCraft document: the project keeps everything Cutline has (line
styles, shadows, image effects, text on a path) as well as the StencilCraft data
kept for writing back, while a StencilCraft document would drop what Cutline has
that StencilCraft does not. Saving it to `.stencilcraft` from Design stays one
Save As away.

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
