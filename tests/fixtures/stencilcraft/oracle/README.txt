Golden files produced by StencilCraft itself, for tests/test_kerf.py and
tests/test_stencilcraft_write.py. The tests cannot run StencilCraft, so they
compare against what it produced here.

Tool:    stencilcraft-nightly-cli, the official StencilCraft nightly build
SHA-256: 61e9e31cedb6493c6628044109cee1e5c822a255931efc8b9ae0cba6bf62a6c2
Run:     2026-12-09, offline, HOME and XDG_*_HOME pointed at a scratch folder

Inputs (written for these tests):
  kerf-squares.stencilcraft  a 50 mm square, and a 60 x 60 mm square with a 30 mm square hole
  kerf-sharp.stencilcraft    a five-pointed star (radii 40 and 12) and a thin triangle
  kerf-ring.stencilcraft     the ring that is shape 1 of ../editor-rosette.stencilcraft
                             (circles of radius 185 and 177, four cubics each)

Kerf compensation, each with:
  stencilcraft-nightly-cli run --in DOC.stencilcraft --apply-kerf 1.0 \
      --kerf-join JOIN --kerf-limit LIMIT --export OUT.svg
  kerf-squares-miter.svg         kerf-squares  miter  4
  kerf-squares-round.svg         kerf-squares  round  4
  kerf-squares-bevel.svg         kerf-squares  bevel  4
  kerf-sharp-miter-limit2.svg    kerf-sharp    miter  2
  kerf-sharp-miter-limit4.svg    kerf-sharp    miter  4
  kerf-sharp-miter-limit10.svg   kerf-sharp    miter  10
  kerf-sharp-round.svg           kerf-sharp    round  4
  kerf-sharp-bevel.svg           kerf-sharp    bevel  4
  kerf-ring-miter.svg            kerf-ring     miter  4

Writing:
  native.svg  The design native_project() in tests/test_stencilcraft_write.py, saved
              by cutline.stencilcraft.save as native.stencilcraft, then
                stencilcraft-nightly-cli run --in native.stencilcraft --export native.svg
              StencilCraft's MCP doc_open of that file answered
                {"layers":3,"operations":2,"shapes":7,"warnings":[]}

Features (written by StencilCraft itself, through its MCP interface, 2026-12-10):
  features.stencilcraft  ../starter.stencilcraft opened with doc_open, then
                         text_add "Cut me" (DejaVu Sans Book, 36 pt, anchor 15,120),
                         text_add "Ab" (DejaVu Serif Bold, 48 pt, centred on 60,140),
                         import_file of an 80 x 40 px PNG and image_set_bounds to 55,85 30 x 15 mm,
                         one compound shape (a 30 mm square with a 14 mm square hole at 20,60, tool
                         "tool2-outline") added to the JSON and loaded again, group_create "Inner"
                         (shapes 1, 2) and "Outer" (shape 7 and group Inner), grid_set (12.5 mm,
                         4 subdivisions, visible), snap_set (grid on, objects off, points on),
                         and doc_save. StencilCraft wrote the file.
  Checked: Cutline opens it in Design and saves it back; StencilCraft's doc_open of the result
  reports no warnings and its "run --export" SVG has the same paths as the original's.
  Text edited in Cutline and saved: StencilCraft's doc_open reports no warnings, but its
  text_edit refuses to lay it out again ("shape 4 was edited as a path since its text was laid
  out"), because the outline is Cutline's layout, not StencilCraft's.

If the writer changes what it writes for that design, native.svg must be made
again with the commands above; it cannot be edited by hand.

Print and cut (written and run by StencilCraft itself, 2026-12-10, same nightly and checksum):
  print-cut.stencilcraft   written through StencilCraft's MCP interface: command_execute
                           document.new-from-template {template: "print-and-cut"} (its page setup
                           says "registration_marks": true), page.set {index: 0, preset: "custom",
                           width_mm: 100, height_mm: 150}, shape.add-rect 10,10 50x50 and
                           70,20 15x40, doc_save. Its doc_open reports no warnings.
  print-cut-sheet.svg      stencilcraft-nightly-cli print-cut --in print-cut.stencilcraft --out print-cut-sheet.svg
                           (the printed sheet: the board 12 mm in on a 124 x 174 mm page, and its marks)
  print-cut-regmarks.txt   stencilcraft-nightly-cli cut --in print-cut.stencilcraft --model cameo-4 \
                               --regmarks 124,174,0,0 --regmark-search
                           (the dry-run command stream StencilCraft would send for a registered cut)
  tests/test_stencilcraft_marks.py compares Cutline's marks and registration commands with these.
