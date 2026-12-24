"""The designs open in Design's tabs, shared by both frontends.

A `Document` is one design with everything that belongs to it alone: its undo
history, what was last saved, its file, and how its tab was left. The Design
window shows one at a time and reads these through `document_field`, so a
command always works on the design on screen, and a dialog that finishes later
can say which design it was opened for."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from . import editor_model as model, regmarks, send_sections

UNTITLED = "Untitled"
DIRTY_MARK = "• "
# Compared with a design, never equal to one: Send holds another tab's design.
_ANOTHER_DESIGN = object()


def document_field(name):
    """A Design window attribute kept on the design in the open tab."""
    return property(lambda self: getattr(self.document, name),
                    lambda self, value: setattr(self.document, name, value))


class Document:
    def __init__(self, project, path=None, source=None, *, placeholder=False):
        self.history = model.History(project)
        self.saved = project
        self.path = path
        self.source = source   # the name of an unsaved design: its source file's, or one typed in New Design
        self.placeholder = placeholder   # Send's own card layout, which Design shows when it is first opened
        self.number = 1        # tells unsaved designs of one name apart
        self.collapsed_groups, self.collapsed_layers = set(), set()
        self.current_layer = None
        self.custom_page = False
        self.last_marks = project.registration or model.Registration.from_marks(
            regmarks.marks(project.width, project.height))
        self.view = {}         # selection, zoom, and grid, noted when another tab is opened

    @property
    def dirty(self):
        return self.history.current != self.saved

    @property
    def name(self):
        if self.path is not None:
            return self.path.name
        return (self.source or UNTITLED) + (f" {self.number}" if self.number > 1 else "")

    @property
    def untouched(self):
        """Nothing would be missed if another design took this tab."""
        return (self.path is None and self.source is None and not self.dirty
                and not self.history.past and not self.history.future
                and (self.placeholder or not self.history.current.shapes))


def _same_file(first, second):
    if first is None or second is None:
        return False
    try:
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return Path(first) == Path(second)


class OpenDesigns:
    """The open tabs, in order. There is always at least one, and `active` is the one on screen."""

    def __init__(self, document):
        self.documents = [document]
        self.active = document

    def __len__(self):
        return len(self.documents)

    def __iter__(self):
        return iter(self.documents)

    @property
    def index(self):
        return self.documents.index(self.active)

    def _number(self, document):
        taken = {other.number for other in self.documents
                 if other is not document and other.path is None and other.source == document.source}
        document.number = next(n for n in range(1, len(self.documents) + 2) if n not in taken)

    def add(self, document):
        """Show *document* in a tab of its own, after the open one, or in place of an untouched one."""
        if self.active.untouched:
            self.replace(document)
            return
        self.documents.insert(self.index + 1, document)
        self._number(document)
        self.active = document

    def replace(self, document):
        self.documents[self.index] = document
        self._number(document)
        self.active = document

    def remove(self, document):
        """Close a tab. The next one, or the last, is shown if it was the open one."""
        at = self.documents.index(document)
        self.documents.remove(document)
        if self.active is document:
            self.active = self.documents[min(at, len(self.documents) - 1)]

    def move(self, start, end):
        self.documents.insert(end, self.documents.pop(start))

    def neighbor(self, step):
        return self.documents[(self.index + step) % len(self.documents)]

    def holding(self, path, *, besides=None):
        """The open design saved at *path*, or None."""
        return next((document for document in self.documents
                     if document is not besides and _same_file(document.path, path)), None)

    def unsaved(self):
        return [document for document in self.documents if document.dirty]

    def labels(self):
        """A label for each tab: unsaved changes marked, files of one name told apart by folder."""
        names = [document.name for document in self.documents]
        return [(DIRTY_MARK if document.dirty else "") + name
                + (f" ({document.path.parent.name})" if document.path is not None and names.count(name) > 1 else "")
                for document, name in zip(self.documents, names)]

    def tooltips(self):
        return [str(document.path or document.name) + (" (unsaved changes)" if document.dirty else "")
                for document in self.documents]


def already_open(name):
    return f"{name} is already open."


def path_in_use(path):
    return f"{path.name} is open in another tab. Close that tab or save under another name."


# ---- what Send holds --------------------------------------------------------

def pending_reason(design, sent, sent_document=None):
    """Why Send's job is not the design on screen in Design, or "". *sent* is the project Send's job was
    made from, None for a job that did not come from Design; *sent_document* is the tab it came from."""
    if design is None or sent is None:
        return ""
    if sent_document is not None and design.document is not sent_document:
        return send_sections.OTHER_DESIGN
    return send_sections.DESIGN_PENDING if design.project != sent else ""


def handoff(design, *, origin, origin_document, sent, sent_document, exported=None, exported_document=None):
    """model.send_handoff for the design in the open tab. What Send took from another tab never counts as
    this design, even when the two are equal, so the job is always made from the tab on screen.

    *exported* is the project of the Print & Cut export Send holds, if it holds one, and
    *exported_document* the tab it was exported from."""
    document = design.document
    if origin_document is not None and origin_document is not document:
        origin = None
    if sent is not None and sent_document is not None and sent_document is not document:
        sent = _ANOTHER_DESIGN
    if sent is None and exported is not None and exported_document is not None:
        if exported_document is document:
            origin = exported
        else:
            sent = _ANOTHER_DESIGN
    return model.send_handoff(design.project, origin, sent)


# ---- copy and paste between designs -----------------------------------------

@dataclass(frozen=True)
class Clipboard:
    """Copied objects. Those from a design with layers bring the layers' settings to another design."""
    shapes: tuple = ()
    layers: tuple = ()
    document: Document | None = None

    def __bool__(self):
        return bool(self.shapes)


def copy(document, project, indices):
    shapes = tuple(project.shapes[i] for i in indices)
    if not project.layers:
        return Clipboard(shapes, (), document)
    listed = model.layer_list(project)
    used = {model.layer_of(project, shape, listed) for shape in shapes}
    return Clipboard(shapes, tuple(layer for layer in listed if layer.name in used), document)


def paste(document, project, clipboard, *, offset=False):
    """(project, layers named) with the copied objects added last. In another design they keep their layers:
    one it lacks is added with its settings, and one it has by that name keeps its own. Raises ValueError
    if that layer is hidden or locked."""
    shapes = clipboard.shapes
    named = bool(clipboard.layers) and clipboard.document is not document
    if named:
        first = clipboard.layers[0].name
        shapes = tuple(shape if shape.layer.strip() else replace(shape, layer=first) for shape in shapes)
        if not project.shapes and not project.layers:
            project = replace(project, layers=clipboard.layers)
        else:
            project = model.with_layers(project)
            present = {layer.name for layer in project.layers}
            project = replace(project, layers=(
                *project.layers, *(layer for layer in clipboard.layers if layer.name not in present)))
            for layer in clipboard.layers:
                if layer.name in present and (refusal := model.layer_refusal(project, layer.name)):
                    raise ValueError(refusal)
    return replace(project, shapes=model.paste(project.shapes, shapes, offset=offset)), named
