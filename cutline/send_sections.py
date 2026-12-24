"""Send's three sections and the line each shows while collapsed.

Both frontends build the same column: Layout, Printed Sheet, Cut Job. Any of
them can be collapsed; a collapsed section shows one line saying what it is
set to, so the whole job stays readable without scrolling. The text lives
here so the two frontends say the same thing."""

from dataclasses import dataclass
from pathlib import Path

from . import sources
from .sheet import RegistrationDecision

LAYOUT, SHEET, CUT = "layout", "sheet", "cut"
SECTIONS = (LAYOUT, SHEET, CUT)
SETTING = "send_collapsed"


# Why Send refuses, worded the same in both windows.
DESIGN_PENDING = "Design has unsent edits."
OTHER_DESIGN = "Another design is open in Design."
BUSY = "Cutter connection is busy."
SENDING = "Sending to the cutter…"
CHECKING_STATUS = "Checking cutter status…"
NO_PASSES = "Set at least one pass to send cut paths."
SELECT_CUTTER = "Select a cutter."
MISSING_CUTTER_REASONS = (SELECT_CUTTER, "Connect a cutter.", "Select a connected USB cutter.")


def material_summary(job):
    """A simple cut has one material even when its staged passes use several settings blocks."""
    if job.action_groups:
        if job.send_mode == "simple":
            count = sum(group.settings.passes for group in job.action_groups)
            return f"{job.preset.name} · {_plural(count, 'pass', 'passes')} in {_plural(len(job.action_groups), 'stage')}"
        holders = ", ".join(str(holder) for holder in sorted({g.settings.holder for g in job.action_groups}))
        return f"{len(job.action_groups)} Send groups · Tool holders: {holders}"
    return f"{job.preset.name} · {_plural(job.settings.passes, 'pass', 'passes')}"


def footer_summary(job):
    """The footer line under Send while the job is ready: cutter first."""
    registration = "Registration on" if job.registration else "Registration off"
    return f"{job.device.name} · {_plural(len(job.paths), 'path')} · {registration}"


def bundle_refusal(*, row_error, has_artwork, check_state):
    """Why a matched Print & Cut sheet cannot be sent before Printed Sheet
    has checked it."""
    if not has_artwork:
        return ("Choose another sheet or reopen the Print & Cut file in Printed Sheet." if row_error
                else "Save the cut file in Printed Sheet.")
    return {
        RegistrationDecision.FAILED: "Registration check failed. Open Printed Sheet to review the marks.",
        RegistrationDecision.ERROR: "Could not measure registration marks on the print file. "
                                    "Open Printed Sheet to review.",
        RegistrationDecision.CHECKING: "Registration check pending. Open Printed Sheet to review.",
    }.get(check_state, "Check the matching PDF in Printed Sheet.")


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


def cut_summary(cutter="", *, material="", passes=1, groups=None, missing=0):
    """(text, needs_attention) for Cut Job. `cutter` is empty when none is selected.
    `groups` is how many cut groups are on when Send cuts by layer, color or
    holder, None otherwise: each group has its own material and passes, so the
    summary counts groups instead of naming one material. `missing` is how many
    groups are held off because their material is not saved here."""
    if not cutter:
        return "No cutter selected", True
    parts = [cutter.removeprefix("Silhouette ")]
    if groups is not None:
        waiting = f" · {_plural(missing, 'group')} {'needs' if missing == 1 else 'need'} a material" if missing else ""
        if not groups:
            return f"{parts[0]} · No groups to cut{waiting}", True
        return f"{parts[0]} · {_plural(groups, 'cut group')}{waiting}", bool(missing)
    if material:
        parts.append(material)
    parts.append(_plural(passes, "pass", "passes"))
    return " · ".join(parts), False


def group_notes(overrides=(), missing_material=""):
    """The lines a Send group shows under its name: values its design layer sets
    over the material, then a material it names that is not saved here (the
    group stays off until one is chosen)."""
    from .actions import describe_overrides
    notes = []
    if overrides:
        notes.append(f"Layer sets {describe_overrides(overrides)}")
    if missing_material:
        notes.append(f'Material "{missing_material}" is not saved. Choose a material.')
    return notes


# Help → Setup Guide: the steps of a first cut, each saying where it stands now and offering the one
# control that does it (the same control Send has), so the guide never describes a place to go hunt for.
DONE, ATTENTION, TODO, OFF = "done", "attention", "todo", "off"


@dataclass(frozen=True)
class SetupStep:
    key: str
    title: str
    status: str
    state: str          # DONE, ATTENTION (works, but worth a look), TODO, or OFF (not part of this job)
    action: str = ""    # the button's label; "" for none


def setup_steps(*, layout, cutter="", material="", tested=False, has_tests=False, registration=True,
                sheet_file=None, marks=RegistrationDecision.NONE):
    """The Setup Guide's steps for Send as it is now. `layout` is the Layout summary, `cutter` the connected
    cutter ("" for none), `sheet_file` the open print file."""
    steps = [
        SetupStep("source", "What to cut", layout, DONE, "Open…"),
        SetupStep("cutter", "Cutter", cutter.removeprefix("Silhouette ") or "Not connected",
                  DONE if cutter else TODO, "Refresh Cutters"),
        SetupStep("material", "Material", f"{material} · {'tested' if tested else 'not tested'} on this stock"
                  if material else "None chosen", DONE if tested else ATTENTION,
                  "Resume Material Test" if has_tests else "Dial In a Material…"),
    ]
    if not registration:
        steps.append(SetupStep("sheet", "Printed sheet", "Registration marks are off", OFF))
        return steps
    steps.append(SetupStep("sheet", "Printed sheet", Path(sheet_file).name if sheet_file
                           else "Print at 100%, then open the PDF", DONE if sheet_file else TODO, "Open Print File…"))
    status, state = {RegistrationDecision.PASSED: ("Marks found", DONE),
                     RegistrationDecision.CHECKING: ("Checking marks", TODO),
                     RegistrationDecision.FAILED: ("Marks not found", ATTENTION),
                     RegistrationDecision.ERROR: ("Marks not found", ATTENTION)}.get(marks, ("Not checked", TODO))
    steps.append(SetupStep("marks", "Registration marks", status, state, "Test Registration"))
    return steps


def next_step(steps):
    """The first step still to do, or None when the job is ready to send."""
    return next((step for step in steps if step.state in (TODO, ATTENTION)), None)
