# Reading StencilCraft documents

Cutline opens StencilCraft's native document, `.stencilcraft`, so a design
made in StencilCraft can be cut on a Silhouette. It reads the file; it never
writes one. The reader is `cutline/stencilcraft.py` and uses only the
standard library.

Checked on 2026-12-09 against StencilCraft at commit
`274cccb8572be54529b23f58beaa56059e720b23` and the format's definition in
craft-libs at commit `a9949872bd91ecf6bcec4e86339e3f50ad007fb9` (the
`craft-stencilcraft-format` and `craft-stencilcraft-document` crates). The
Rust source was read as the specification of field names, units and meaning;
the Python is written from that reading. StencilCraft's example documents are
the test fixtures (`tests/fixtures/stencilcraft/README.txt`). No document
written by a running StencilCraft other than those examples was tried.

## Where it comes in

- Send: Open… and Open Cut Template… in both windows.
- Design: Open…, Import…, and files dropped on the canvas, in both windows.
- Command line: `cutline import FILE.stencilcraft` and
  `cutline cut --from FILE.stencilcraft`.

## The file

One JSON object. A header, `"stencilcraft": {"name": "stencilcraft",
"version": 2}`, sits beside the document fields. Version 2 is the only one
StencilCraft reads and writes; Cutline refuses a newer version with a message
saying so, and refuses the obsolete development version 1 as StencilCraft
does. Unknown top-level members are ignored, as StencilCraft ignores them.

## What is read

| StencilCraft | In Cutline |
|---|---|
| `board` width and height (mm) | The page size, offered in Send as Document Size. |
| `shapes[].path` (MoveTo, LineTo, QuadTo, CurveTo, ClosePath; mm, origin top left, y down) | Cut paths at true size. No scaling or flipping: StencilCraft and Cutline share the convention. Curves are flattened to Cutline's chord tolerance (0.025 mm), as SVG curves are. |
| A path with several MoveTos (compound path, ring, letter with a counter) | One closed cut path per contour, all with the shape's label. A hole stays a separate contour inside its outline, so Sort Interior Contours First cuts it first. |
| `layers[]` name and members | Each path's layer, which Send by layer groups. A shape listed by several layers goes on the first visible one. |
| `production.line_color`, `production.fill_color` | The path's line and fill colours, for cutting by line or fill colour. |
| `operations[].kind` | The path's label (`cut 1`, `engrave 3`), shown by `cutline import -v`. |

## What decides whether a shape comes in

- Hidden shapes are left out: StencilCraft never draws or exports them.
- A shape whose layers are all hidden is left out. A shape on no layer comes
  in with no layer.
- A shape whose operations are all Guide operations or hidden operations is
  left out, since StencilCraft never sends those to a machine. A shape in no
  operation comes in, with a warning: StencilCraft's own examples leave most
  shapes outside any operation.
- A shape set to Ignore in StencilCraft's send preview is left out.
- Contours hidden with StencilCraft's Contour command are left out of their
  shape.
- Shapes whose centre lies on one of the extra pages beside the board are left
  out: Cutline imports the main board only.
- Locked shapes, layers and operations come in like any other. Locking only
  stops editing.

Each rule that removes something is counted in the import's warnings.

## What is left out, and said so

These would change what gets cut, so each one present gives a warning:

- Operation kinds other than cut (kiss-cut, die-cut, draw, score, engrave,
  perforate, print-then-cut, punch) come in as ordinary cut lines. Cutline
  does not know what the pass was for; Send by layer can give it other
  settings or leave it out.
- Operation settings (power, speed, passes, focus, kerf, tabs, tip, deboss,
  punch diameter): Cutline uses the material chosen in Send.
- Kerf compensation: outlines are cut as drawn.
- The board's mirror setting: the import is not mirrored.
- The board's registration-mark setting: Cutline draws its own marks.
- Placed raster images: StencilCraft never cuts them either.
- Tool assignments from the send preview (tool 1, tool 2, outline only):
  every contour comes in.
- Live text: the laid-out outlines come in; the text is not editable.
- Material names, Attach groups, manual mats, line widths, pattern and
  gradient fills, and the source shapes a Combine or Flatten keeps: listed in
  one "not used for cutting" warning.

Not read at all, because none of it changes a cut: groups, ruler guides, the
grid, snap settings, page names, mat and media labels, page colour, title,
notes and the stored thumbnail. Cutline does not check those fields either.

## Untrusted input

A file over 50 MiB is refused before it is parsed. Caps: 100,000 shapes,
10,000 layers, 10,000 operations, 100 pages, 1,000,000 path elements,
1,000,000 layer and operation memberships, and 1,000,000 points after curves
are flattened; coordinates beyond a kilometre are refused. Every malformed
input (truncated JSON, a value of the wrong type, NaN, a path that does not
start with MoveTo, an unknown operation kind, a duplicate shape id) is refused
with a message naming the fault, and nothing is imported. Memberships naming a
shape that does not exist are dropped, as StencilCraft drops them on load.
