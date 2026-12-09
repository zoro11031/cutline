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

If the writer changes what it writes for that design, native.svg must be made
again with the commands above; it cannot be edited by hand.
