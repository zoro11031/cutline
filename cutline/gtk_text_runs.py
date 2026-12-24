"""Styles of single letters in the GTK text dialog."""

from dataclasses import replace

from gi.repository import Pango

from . import text_runs


class LetterStyles:
    """Keeps a TextSpec in step with the text typed and the style controls. A change of font, size, bold,
    italic or underline reaches the letters selected in the text, or all of them when none are."""

    def __init__(self, buffer, spec, wanted, controls):
        """`wanted` reads a TextSpec from the controls. `controls` has the font list as (drop-down, families),
        the size as (spin button, points per mm), and the bold, italic and underline check buttons."""
        self.buffer, self.spec, self.wanted, self.controls = buffer, spec, wanted, controls
        self.loading = False
        self.tags = {}
        buffer.connect('changed', self.typed)
        buffer.connect('mark-set', lambda _buffer, _at, mark: mark.get_name() in ('insert', 'selection_bound')
                       and self.show())
        controls['family'][0].connect('notify::selected', self.restyle)
        controls['size_mm'][0].connect('value-changed', self.restyle)
        for name in ('bold', 'italic', 'underline'):
            controls[name].connect('toggled', self.restyle)
        self.draw()
        if spec.runs:
            self.show()

    def text(self):
        return self.buffer.get_text(*self.buffer.get_bounds(), False)

    def span(self):
        bounds = self.buffer.get_selection_bounds()
        return tuple(at.get_offset() for at in bounds) if bounds else None

    def typed(self, buffer):
        caret = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
        self.spec = text_runs.retyped(self.spec, self.text(), caret)
        self.draw()

    def restyle(self, *_args):
        if not self.loading:
            self.spec = text_runs.restyled(self.spec, self.wanted(), self.span())
            self.draw()

    def show(self):
        """Show the style of the selected letters in the controls."""
        if self.spec.value != self.text():
            return
        shown = text_runs.shown(self.spec, self.span())
        self.loading = True
        try:
            fonts, families = self.controls['family']
            if shown.family in families:
                fonts.set_selected(families.index(shown.family))
            size, points = self.controls['size_mm']
            size.set_value(round(shown.size_mm * points, 1))
            for name in ('bold', 'italic', 'underline'):
                self.controls[name].set_active(getattr(shown, name))
        finally:
            self.loading = False

    def draw(self):
        """Draw each letter in its style. The size is left out, so large text still fits the dialog."""
        self.buffer.remove_all_tags(*self.buffer.get_bounds())
        for start, end, (family, _, bold, italic, underline) in text_runs.sections(self.spec):
            key = (family, bold, italic, underline)
            if key not in self.tags:
                self.tags[key] = self.buffer.create_tag(
                    None, family=family, weight=Pango.Weight.BOLD if bold else Pango.Weight.NORMAL,
                    style=Pango.Style.ITALIC if italic else Pango.Style.NORMAL,
                    underline=Pango.Underline.SINGLE if underline else Pango.Underline.NONE)
            self.buffer.apply_tag(self.tags[key], self.buffer.get_iter_at_offset(start),
                                  self.buffer.get_iter_at_offset(end))

    def finished(self):
        """The text with every option of the controls."""
        shown = text_runs.shown(self.spec)
        return text_runs.restyled(self.spec, replace(
            self.wanted(), **{name: getattr(shown, name) for name in text_runs.STYLE}))
