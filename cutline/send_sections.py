"""Send's three sections and the line each shows while collapsed.

Both frontends build the same column: Layout, Printed Sheet, Cut Job. Any of
them can be collapsed; a collapsed section shows one line saying what it is
set to, so the whole job stays readable without scrolling. The text lives
here so the two frontends say the same thing."""

from pathlib import Path

from . import sources
from .sheet import RegistrationDecision

LAYOUT, SHEET, CUT = "layout", "sheet", "cut"
SECTIONS = (LAYOUT, SHEET, CUT)
SETTING = "send_collapsed"


def collapsed_from_settings(settings):
    """The saved collapsed sections, ignoring anything that is not one."""
    saved = settings.get(SETTING) if isinstance(settings, dict) else None
    if not isinstance(saved, (list, tuple)):
        return set()
    return {name for name in saved if name in SECTIONS}


def to_setting(collapsed):
    """The collapsed sections in column order, as saved."""
    return [name for name in SECTIONS if name in collapsed]


def _plural(count, word, many=None):
    return f"{count} {word}" if count == 1 else f"{count} {many or word + 's'}"


def layout_summary(kind, name="", *, sheet_name="", portrait=None, cards=0):
    """(text, needs_attention) for Layout."""
    if kind in (sources.CARD, sources.TEMPLATE):
        parts = [sheet_name] if sheet_name else []
        if portrait is not None:
            parts.append("Portrait" if portrait else "Landscape")
        if cards:
            parts.append(_plural(cards, "card"))
        return " · ".join(parts) or sources.headline(kind, name), False
    if name:
        return Path(name).name, False
    return sources.headline(kind), False


def sheet_summary(file_name=None, *, state=RegistrationDecision.NONE, registration=True,
                  needs_cut_file=False, file_error=False):
    """(text, needs_attention) for Printed Sheet."""
    if not file_name:
        return "No print file", False
    name = Path(file_name).name
    if file_error:
        return f"{name} · Choose another page", True
    if needs_cut_file:
        return f"{name} · Save cut file", True
    if state == RegistrationDecision.PASSED:
        return f"{name} · Marks checked", False
    if state == RegistrationDecision.CHECKING:
        return f"{name} · Checking marks", False
    if state in (RegistrationDecision.FAILED, RegistrationDecision.ERROR):
        return f"{name} · Marks not found", True
    if registration:
        return f"{name} · Marks not checked", True
    return name, False


def cut_summary(cutter="", *, material="", passes=1):
    """(text, needs_attention) for Cut Job. `cutter` is empty when none is selected."""
    if not cutter:
        return "No cutter selected", True
    parts = [cutter.removeprefix("Silhouette ")]
    if material:
        parts.append(material)
    parts.append(_plural(passes, "pass", "passes"))
    return " · ".join(parts), False
