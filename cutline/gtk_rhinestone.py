"""The Rhinestones panel of the GTK Design window. Kept apart from editor.py so that
file only calls in here."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from . import rhinestone
from .desktop_help import DESIGN_HELP


def _choice(parent, label, choices, selected=0):
    row = Gtk.Box(spacing=6)
    row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
    field = Gtk.DropDown.new_from_strings(choices)
    field.set_selected(selected)
    field.update_property([Gtk.AccessibleProperty.LABEL], [label])
    row.append(field)
    parent.append(row)
    return field


def _caption(parent):
    label = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'])
    parent.append(label)
    return label


def build(design, inspector):
    design.stone_pattern = ()
    design.stone_names = list(rhinestone.sizes())
    design.stone_place = _choice(inspector, 'Place', list(rhinestone.PLACES.values()))
    design.stone_size = _choice(inspector, 'Stone size', list(rhinestone.size_labels().values()),
                                design.stone_names.index(rhinestone.DEFAULT_SIZE))
    design.stone_hole = design.spin(inspector, 'Hole (mm)', *rhinestone.HOLE_MM,
                                    rhinestone.SIZES[rhinestone.DEFAULT_SIZE][1])
    design.stone_hole.set_tooltip_text(DESIGN_HELP['stone_hole'])
    design.stone_spacing = design.spin(inspector, 'Spacing (mm)', *rhinestone.SPACING_MM,
                                       rhinestone.DEFAULT_SPACING_MM)
    design.stone_spacing.set_tooltip_text(DESIGN_HELP['stone_spacing'])
    design.stone_size.connect('notify::selected', lambda *_: _follow_size(design))
    stones = Gtk.Box(spacing=6, homogeneous=True)
    design.stone_new = design.button(stones, 'New Stone…', lambda *_: new_stone(design))
    design.stone_new.set_tooltip_text(DESIGN_HELP['stone_new'])
    design.stone_delete = design.button(stones, 'Delete Stone', lambda *_: delete_stone(design))
    design.stone_delete.set_tooltip_text(DESIGN_HELP['stone_delete'])
    inspector.append(stones)
    design.stone_pattern_label = _caption(inspector)
    pattern = Gtk.Box(spacing=6, homogeneous=True)
    design.stone_pattern_add = design.button(pattern, 'Add to Pattern', lambda *_: change_pattern(design, add=True))
    design.stone_pattern_add.set_tooltip_text(DESIGN_HELP['stone_pattern'])
    design.stone_pattern_clear = design.button(pattern, 'Clear Pattern',
                                               lambda *_: change_pattern(design, add=False))
    inspector.append(pattern)
    design.stone_summary = _caption(inspector)
    design.stone_button = design.button(inspector, 'Add Stones', lambda *_: apply(design))
    design.stone_button.set_tooltip_text(DESIGN_HELP['stone_add'])
    design.stone_button.add_css_class('suggested-action')
    design.stone_single = Gtk.ToggleButton(label='Place Single Stones')
    design.stone_single.set_tooltip_text(DESIGN_HELP['stone_single'])
    design.stone_single.connect('toggled', lambda *_: _place_singly(design))
    inspector.append(design.stone_single)
    fields = (design.stone_place, design.stone_size, design.stone_hole, design.stone_spacing)
    design.stone_preview = design.preview_check(inspector, fields)
    for field in fields:
        field.connect('notify::selected' if isinstance(field, Gtk.DropDown) else 'value-changed',
                      lambda *_: refresh(design))


def _size(design):
    return design.stone_names[min(design.stone_size.get_selected(), len(design.stone_names) - 1)]


def _follow_size(design):
    stone = rhinestone.sizes().get(_size(design))
    if stone:
        design.stone_hole.set_value(stone[1])


def _show_stones(design, size):
    """The stones to choose from, with `size` chosen."""
    labels = rhinestone.size_labels()
    size = size if size in labels else rhinestone.DEFAULT_SIZE
    design.stone_names = list(labels)
    design.stone_size.set_model(Gtk.StringList.new(list(labels.values())))
    design.stone_size.set_selected(design.stone_names.index(size))
    _follow_size(design)


def settings(design):
    return rhinestone.Settings(
        _size(design), round(design.stone_hole.get_value(), 2), round(design.stone_spacing.get_value(), 2),
        list(rhinestone.PLACES)[design.stone_place.get_selected()], design.stone_pattern)


def call(design):
    """The operation the panel applies, as DesignWorkspace.operation_call gives it: none
    while single stones are placed, so no preview is in the way."""
    return None if placing(design) else (rhinestone.add_stones, (settings(design),), {})


def apply(design):
    function, args, kwargs = call(design)
    design.hold_preview()
    design.apply_transform(function, *args, **kwargs)


def change_pattern(design, *, add):
    chosen = settings(design)
    design.stone_pattern = (*design.stone_pattern, (chosen.size, chosen.hole_mm)) if add else ()
    refresh(design)
    design.canvas.queue_draw()


def refresh(design):
    """The stones to choose from and the counts, worked out only while the panel is open."""
    if design._active_panel != 'rhinestone':
        stop(design)
        return
    model = design.stone_size.get_model()
    shown = [model.get_string(i) for i in range(model.get_n_items())]
    if shown != list(rhinestone.size_labels().values()):
        # Another window added, changed or deleted a stone.
        _show_stones(design, _size(design))
    selection = tuple(design.selected_indices())
    single = placing(design)
    design.stone_delete.set_sensitive(_size(design) not in rhinestone.SIZES)
    design.stone_pattern_label.set_label(rhinestone.pattern_text(design.stone_pattern))
    design.stone_pattern_add.set_sensitive(not single and len(design.stone_pattern) < rhinestone.MAX_PATTERN)
    design.stone_pattern_clear.set_sensitive(not single and bool(design.stone_pattern))
    design.stone_button.set_sensitive(bool(selection) and not single)
    design.stone_summary.set_label(
        rhinestone.summary(design.project.shapes, selection, settings(design), single))


def new_stone(design):
    dialog = design.stone_dialog = Adw.AlertDialog(heading='New Stone')
    options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    name = dialog.name = Gtk.Entry(placeholder_text='Name', max_length=rhinestone.MAX_NAME)
    name.update_property([Gtk.AccessibleProperty.LABEL], ['Name'])
    options.append(name)
    stone = dialog.stone = design.spin(options, 'Stone (mm)', *rhinestone.HOLE_MM, 3)
    hole = dialog.hole = design.spin(options, 'Hole (mm)', *rhinestone.HOLE_MM, 3.5)
    problem = _caption(options)
    dialog.set_extra_child(options)
    dialog.add_response('cancel', 'Cancel')
    dialog.add_response('save', 'Save Stone')
    dialog.set_close_response('cancel')
    dialog.set_default_response('save')
    dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)

    def values():
        return name.get_text(), round(stone.get_value(), 2), round(hole.get_value(), 2)

    def check(*_):
        try:
            rhinestone.check_stone(*values())
        except ValueError as error:
            problem.set_label(str(error))
            dialog.set_response_enabled('save', False)
        else:
            problem.set_label('')
            dialog.set_response_enabled('save', True)

    def save(*_):
        try:
            saved = rhinestone.save_stone(*values())
        except (OSError, ValueError) as error:
            design.show_message(f'Could not save the stone: {error}', level='warning')
            return
        _show_stones(design, saved)
        refresh(design)
        design.canvas.queue_draw()

    stone.connect('value-changed', lambda *_: hole.set_value(stone.get_value() + 0.5))
    for field, signal in ((name, 'changed'), (stone, 'value-changed'), (hole, 'value-changed')):
        field.connect(signal, check)
    dialog.connect('response::save', save)
    check()
    dialog.present(design.parent)


def delete_stone(design):
    name = _size(design)
    try:
        rhinestone.delete_stone(name)
    except OSError as error:
        design.show_message(f'Could not delete {name}: {error}', level='warning')
        return
    refresh(design)
    design.canvas.queue_draw()
    design.show_message(f'Deleted {name}. Designs that use it keep their holes.')


def placing(design):
    """Whether a click on the canvas places or removes one stone."""
    return design.stone_single.get_active()


def stop(design):
    """End placing single stones. Returns whether it was on."""
    on = placing(design)
    design.stone_single.set_active(False)
    return on


def _place_singly(design):
    if placing(design):
        design.cancel_drag()
        design.canvas.set_cursor_from_name('crosshair')
        design.canvas.grab_focus()
    else:
        design.refresh_cursor()
    refresh(design)
    design.canvas.queue_draw()


def takes(design, x, y):
    """Whether a press at a point of the canvas widget is for a single stone."""
    return (placing(design) and not design.space_pan
            and not (design.show_rulers.get_active() and min(x, y) <= design.canvas.RULER_BAND))


def pressed(design, presses, x, y):
    """A press on the canvas. Returns True when it placed or removed a stone, or was the
    second press of a double-click, which would undo the first."""
    if not takes(design, x, y):
        return False
    if presses > 1:
        return True
    left, top, scale = design.canvas.viewport(design.canvas.get_width(), design.canvas.get_height())
    selection = design.selected_indices()
    try:
        shapes, moved = rhinestone.click(design.project, ((x - left) / scale, (y - top) / scale), settings(design),
                                         design.current_layer)
    except ValueError as error:
        design.show_message(str(error), level='warning')
        return True
    design.commit(shapes, tuple(moved[i] for i in selection if moved[i] is not None))
    return True
