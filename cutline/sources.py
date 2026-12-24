"""What Send will cut, named the same way in both frontends.

Send cuts one of these sources: the card layout generated from Send's
Layout settings, a published Card Maker template, a cut file opened in
Send, a matched Print & Cut file, or the design from Design. Each is a
real job (see notes on the one-document decision); this module only names
them and decides where an opened file goes."""

from pathlib import Path

CARD, TEMPLATE, CUT_FILE, PRINT_AND_CUT, DESIGN = "card", "template", "file", "bundle", "design"

DESIGN_SUFFIXES = (".scc-template",)
EMBROIDERY_SUFFIXES = (".pes", ".dst", ".exp", ".jef", ".xxx")
CUT_SUFFIXES = (".svg", ".dxf", ".gsd", ".studio3", ".2mf", ".ai", ".eps", ".stencilcraft", *EMBROIDERY_SUFFIXES)
EMBROIDERY_PATTERNS = tuple(f"*{case}" for suffix in EMBROIDERY_SUFFIXES for case in (suffix, suffix.upper()))
PRINT_SUFFIXES = (".pdf", ".zip")
OPEN_PATTERNS = tuple(f"*{suffix}" for suffix in (*DESIGN_SUFFIXES, *CUT_SUFFIXES, *PRINT_SUFFIXES))


def headline(kind, name=""):
    """One line saying what will be cut."""
    if kind == TEMPLATE:
        return f"Card Maker template: {name}"
    if kind == CUT_FILE:
        return f"Cut file: {name}"
    if kind == PRINT_AND_CUT:
        return f"Print & Cut file: {name}"
    if kind == DESIGN:
        return f"Design: {name}" if name else "Design"
    return "Card layout"


def open_target(path):
    """Where Send's one Open… puts a file: "design" (opens in Design),
    "cut" (a cut file for Send), "print" (the printed sheet), or None."""
    suffix = Path(path).suffix.casefold()
    if suffix in DESIGN_SUFFIXES:
        return "design"
    if suffix in CUT_SUFFIXES:
        return "cut"
    if suffix in PRINT_SUFFIXES:
        return "print"
    return None
