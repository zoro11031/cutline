"""Full-window GTK design workspace and shape inspector."""

from dataclasses import dataclass, replace
import locale
import math
from pathlib import Path
import threading

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from . import (config, design_text, design_tools, editor_model, geometry, graphtec, importer, linux_usb, new_document,
               path_edit, pixscan, presets, regmarks, sources, sticker_assets, sticker_print, sticker_trace, transforms, twomf)
from .design_tools import (ALIGNMENT_ROWS, CLICK_PATH_TOOLS, COMMAND_ICONS, DRAWING_TOOLS, NOTICE_LINES, OBJECT_ICONS,
                           GTK_TOOL_GROUPS as TOOL_GROUPS, GTK_TOOL_KEYS as TOOL_KEYS, GTK_TOOL_NAMES as TOOL_NAMES,
                           GTK_TOOLS as TOOLS, TRANSFORM_FIELDS, TRANSFORM_ICONS, TRANSFORM_MODES,
                           HANDLE_ROTATE_MODES, HANDLE_SCALE_MODES, RotationHandle, constrain_angle, contextual_hint, radius_at, radius_handle,
                           rotation_handle, scale_from_corner, segment_measurement, stretch_factor)
from .desktop_help import CONTROL_HELP, DESIGN_HELP, GLOSSARY_TITLE, LAYER_HELP
from . import gtk_emboss
from . import gtk_regmarks, gtk_rhinestone, gtk_stencilcraft, gtk_text_runs, open_designs, sketch, stipple, text_box, text_runs
from . import sketch_edge
from . import warp
from .open_designs import Document, OpenDesigns, document_field
from .editor_canvas import DesignCanvas, draw_icon
from .editor_model import (ACTIONS, ALIGNMENTS,
                           Registration, Shape,
                           load_project, save_project)
from .gtk_controls import (DockTabs, NoticeText, PanelColumn, Section, choose_inkscape_page, disclosure, menu_item,
                           protect_settings_wheel, workspace_header, workspace_tools, zoom_controls)


ACTION_LABELS = {'Cut': 'Cut', 'Score': 'Score', 'None': 'None (not cut)'}
POINTS_PER_MM = 72 / 25.4


@dataclass
class Drag:
    mode: str
    x: float
    y: float
    scale: float
    indices: tuple[int, ...] = ()
    points: list | None = None
    node: tuple[path_edit.Nodes, str, int, int | None] | None = None
    start_pan: tuple[float, float] | None = None
    rotation: RotationHandle | None = None
    angle: float = 0
    scale_anchor: tuple | None = None  # a corner, or (anchor, axis) for a side stretch


def panel(width, title=""):
    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
    body = PanelColumn(title, spacing=8, margin_top=8, margin_bottom=12, margin_start=12, margin_end=12)
    scroll.set_size_request(width, -1)
    scroll.set_child(body)
    return scroll, body


def draw_tool_icon(area, context, width, height, tool):
    color = area.get_style_context().get_color()
    context.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    scale = min(width, height, 24) / 24
    context.translate((width - 24 * scale) / 2, (height - 24 * scale) / 2)
    context.scale(scale, scale)
    draw_icon(context, tool)


def design_icon_button(tool, *, toggle=False, size=36, icon_size=20):
    button_type = Gtk.ToggleButton if toggle else Gtk.Button
    button = button_type(css_classes=["image-button", "flat"])
    button.set_size_request(size, size)
    set_tool_button_icon(button, tool, icon_size=icon_size)
    return button


def show_choice(picker, choices, values):
    """Selects the one value the selected objects share, or an added "Mixed" entry. GTK 4.24
    keeps the old choice when a DropDown is set to INVALID_LIST_POSITION; 4.14 cleared it."""
    names, count = picker.get_model(), len(choices)
    shared = next(iter(values)) if len(values) == 1 else None
    if shared in choices:
        picker.set_selected(tuple(choices).index(shared))
        names.splice(count, names.get_n_items() - count, [])
    else:
        names.splice(count, names.get_n_items() - count, ['Mixed' if values else ''])
        picker.set_selected(count)


def tool_image(tool, size=20):
    icon = Gtk.DrawingArea(content_width=size, content_height=size)
    icon.set_draw_func(draw_tool_icon, tool)
    return icon


def color_stripe(color):
    """A layer's color down the left of its row and its objects' rows, as in Illustrator."""
    stripe = Gtk.DrawingArea(content_width=4)
    rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    stripe.set_draw_func(lambda _area, cr, _w, _h: (cr.set_source_rgb(*rgb), cr.paint()))
    return stripe


def disclosure_slot(indent, expander=None):
    """A row's expander, past its indent; empty on an object's row, so the names line up."""
    slot = Gtk.Box(width_request=26, margin_start=16 * indent)
    if expander is not None:
        slot.append(expander)
    return slot


def ribbon_button(tool, label_text, callback, *, tip=''):
    """Icon+label button for the GTK Design command ribbon."""
    button = Gtk.Button()
    content = Gtk.Box(spacing=6)
    content.append(tool_image(tool, 18))
    content.append(Gtk.Label(label=label_text))
    button.set_child(content)
    button.set_tooltip_text(tip or tool.tooltip)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label_text])
    button.connect('clicked', callback)
    return button


def set_tool_button_icon(button, tool, *, icon_size=20):
    button.set_tooltip_text(tool.tooltip)
    button.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                           [tool.name, tool.hint])
    if tool.shortcut:
        button.update_property([Gtk.AccessibleProperty.KEY_SHORTCUTS], [tool.shortcut])
    else:
        button.reset_property(Gtk.AccessibleProperty.KEY_SHORTCUTS)
    button.set_child(tool_image(tool, icon_size))


class GtkToolStrip(Gtk.Box):
    """A left drawing toolbox with grouped tools and flyouts."""

    def __init__(self, *, changed):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                         margin_start=4, margin_end=4, margin_top=8, margin_bottom=8)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Design toolbox"])
        self.slots = {}
        self.menus = {}
        self.menu_buttons = {}
        self.choices = {}
        self._checks = {}
        self._buttons_by_tool = {}
        self._last_choice = {}
        self._selected = 0
        self._changed = changed
        for title, tools in TOOL_GROUPS:
            if title in ("Shape tools", "Cut tools", "View tools"):
                self.append(Gtk.Separator(margin_top=2, margin_bottom=2))
            row = Gtk.Box(spacing=0)
            primary = design_icon_button(tools[0], toggle=True, size=38, icon_size=22)
            if self.slots:
                primary.set_group(self.slots["Select"])
            self.slots[title] = primary
            self._last_choice[primary] = TOOL_NAMES.index(tools[0].name)
            primary.connect("clicked", lambda button: self.set_selected(self._last_choice[button]))
            row.append(primary)
            for tool in tools:
                self._buttons_by_tool[tool.name] = primary
            if len(tools) > 1:
                self.add_flyout(title, row, primary, tools)
            self.append(row)
        self.slots["Select"].set_active(True)

    def add_flyout(self, title, row, primary, tools):
        menu = Gtk.Popover(position=Gtk.PositionType.RIGHT)
        menu.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.menus[title] = menu
        choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        menu.set_child(choices)
        for tool in tools:
            entry = Gtk.Box(spacing=10)
            entry.append(tool_image(tool))
            entry.append(Gtk.Label(label=tool.label, xalign=0, hexpand=True))
            if tool.shortcut:
                entry.append(Gtk.Label(label=tool.shortcut, css_classes=["dim-label", "caption"]))
            check = Gtk.Label(label="✓", opacity=1 if tool is tools[0] else 0)
            entry.append(check)
            self._checks[tool.name] = check
            command = Gtk.Button(child=entry, css_classes=["flat"], tooltip_text=tool.tooltip)
            command.update_property([Gtk.AccessibleProperty.LABEL], [tool.label])
            command.connect("clicked", lambda _button, name=tool.name: self.choose(menu, name))
            self.choices[tool.name] = command
            choices.append(command)
        arrow = Gtk.MenuButton(child=tool_image(COMMAND_ICONS["expand"], 12), direction=Gtk.ArrowType.RIGHT,
                               css_classes=["flat", "scc-tool-flyout"], tooltip_text=title)
        arrow.update_property([Gtk.AccessibleProperty.LABEL], [title])
        arrow.set_popover(menu)
        self.menu_buttons[title] = arrow
        row.append(arrow)
        context = Gtk.GestureClick(button=3)
        context.connect("pressed", lambda *_args: arrow.popup())
        primary.add_controller(context)
        hold = Gtk.GestureLongPress(button=1)

        def show_on_hold(gesture, _x, _y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            arrow.popup()

        hold.connect("pressed", show_on_hold)
        primary.add_controller(hold)

    def choose(self, menu, name):
        menu.popdown()
        self.set_selected(TOOL_NAMES.index(name))

    def button_for(self, tool):
        return self._buttons_by_tool[tool]

    def get_selected(self) -> int:
        return self._selected

    def set_selected(self, index: int):
        if 0 <= index < len(TOOLS):
            tool = TOOLS[index]
            primary = self.button_for(tool.name)
            last = self._last_choice[primary]
            if last != index:
                self._checks[TOOLS[last].name].set_opacity(0)
                self._checks[tool.name].set_opacity(1)
                set_tool_button_icon(primary, tool)
                self._last_choice[primary] = index
            self._selected = index
            primary.set_active(True)
            self._changed()


class DesignWorkspace:
    # What belongs to the design in the open tab, not to the window.
    history = document_field('history')
    saved = document_field('saved')
    project_path = document_field('path')
    source_name = document_field('source')
    collapsed_groups = document_field('collapsed_groups')
    collapsed_layers = document_field('collapsed_layers')
    current_layer = document_field('current_layer')
    custom_page = document_field('custom_page')
    last_registration = document_field('last_marks')

    def __init__(self, parent, project, open_send, on_review, *, cutter=None):
        self.designs = OpenDesigns(Document(project))
        self.on_tab_chosen = None   # set by the window: the person went to another open design
        self.view = Adw.ToolbarView()
        self.parent = parent
        self.on_review = on_review
        self.loading = False
        self._restoring_ui = True
        self._ui_state = config.load_design_ui()
        self.unit = self._ui_state['units']
        self._saved_sidebar_width = self._ui_state['sidebar_width']
        self._sidebar_open = not self._ui_state['sidebar_collapsed']
        self.space_pan = False
        self.drag = None
        self.draft = None
        self.marquee = None
        self.drawing = False
        self.polygon = []
        self.selected_node = None
        self.measurement = None
        self.rotation_center = None
        # Align To and the reference point are session-only state.
        self.align_to = 'Selection'
        self.reference = editor_model.CENTER_REFERENCE
        self.shown_fields = {}
        self.guide_preview = None
        self.refreshing_effects = False  # true while the Image Effects fields follow the selection
        self.trace_area = None        # (left, top, right, bottom) in 0..1 of the selected image
        self.tracing_area = False
        self.knife = None
        self.eraser_stroke = []
        self.cutter = cutter or graphtec.device_by_name(presets.DEFAULT_CUTTER)

        # Send is a tab of the dock, beside Properties and Layers: `open_send` chooses it.
        self.open_send = open_send
        self.on_changed = None        # set by the window: called after the document is shown again
        self.on_send_toggled = None   # set by the window: the Send tab was chosen (True) or left (False)
        self.open_for_send = None     # set by the window: Send's Open…, which File › Open… is while Send is on view
        self.keep_dock = lambda: False   # set by the window: whether a cut is running, whose Pause and Cancel are in the dock
        header = workspace_header()
        self.view.add_top_bar(header)
        self.shortcuts = shortcuts = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        self.view.add_controller(shortcuts)
        # GTK moves the focus with Ctrl+Tab, so the tabs take it on the way in.
        tab_keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED,
                                          propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for keys, name in (('<Control>Tab', 'next-design'),
                           ('<Control><Shift>Tab|<Control><Shift>ISO_Left_Tab', 'previous-design')):
            tab_keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(keys),
                                                   Gtk.NamedAction.new(f'design.{name}')))
        self.view.add_controller(tab_keys)

        command_style = dict(margin_start=0, margin_end=0, margin_bottom=0, css_classes=['scc-design-commands'])
        if hasattr(Adw, 'WrapBox'):
            self.commands = Adw.WrapBox(wrap_policy=Adw.WrapPolicy.NATURAL, **command_style)
        else:
            self.commands = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, **command_style)
        self.view.add_top_bar(self.commands)
        self.tools_bar = toolbar = workspace_tools(margin_start=8, margin_end=8, margin_top=4, margin_bottom=4)
        self.commands.append(toolbar)
        doc_tools = Gtk.Box(spacing=4)
        # Save, Import and New. Open lives in the File menu (Ctrl+O), and Page Setup is a dock tab
        # reached from File > Page Setup… (Ctrl+F1).
        self.save_button = self.icon_button(doc_tools, 'save', self.save)
        self.save_button.set_tooltip_text('Save (Ctrl+S)')
        self.import_button = self.icon_button(doc_tools, 'import', lambda *_: self.import_vector(None))
        self.import_button.set_tooltip_text('Import… (Ctrl+Shift+O)\nAdd artwork or an image to the page.')
        # A page with a folded corner reads as "new page", so that is what the button beside Import does.
        self.new_button = self.icon_button(doc_tools, 'new', lambda *_: self.new_project(None))
        self.new_button.set_tooltip_text('New Design (Ctrl+N)\nStart a blank design.')
        self.new_button.update_property([Gtk.AccessibleProperty.LABEL], ['New Design'])
        toolbar.append(doc_tools)
        toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=6, margin_bottom=6))
        edit_tools = Gtk.Box(spacing=4)
        self.undo_button = self.icon_button(edit_tools, 'undo', lambda *_: self.change_history(self.history.undo))
        self.undo_button.set_tooltip_text('Undo (Ctrl+Z)')
        self.redo_button = self.icon_button(edit_tools, 'redo', lambda *_: self.change_history(self.history.redo))
        self.redo_button.set_tooltip_text('Redo (Ctrl+Shift+Z)')
        self.duplicate_ribbon_button = self.icon_button(edit_tools, 'duplicate', self.duplicate_shape)
        self.duplicate_ribbon_button.set_tooltip_text('Duplicate (Ctrl+D)')
        self.delete_ribbon_button = self.icon_button(edit_tools, 'delete', self.delete_shape)
        self.delete_ribbon_button.set_tooltip_text('Delete (Delete)')
        toolbar.append(edit_tools)
        self.selection_separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=6, margin_bottom=6)
        toolbar.append(self.selection_separator)
        self.selection_tools = Gtk.Box(spacing=4, visible=False)
        selection_inline = Gtk.Box(spacing=4)
        self.group_ribbon_button = self.icon_button(selection_inline, 'group', lambda *_: self.group_selected())
        self.group_ribbon_button.set_tooltip_text('Group selected objects (Ctrl+G)')
        self.ungroup_ribbon_button = self.icon_button(selection_inline, 'ungroup',
                                                      lambda *_: self.group_selected(release=True))
        self.ungroup_ribbon_button.set_tooltip_text('Ungroup selected objects (Ctrl+Shift+G)')
        align_box = Gtk.Box(spacing=4)
        align_box.append(tool_image(COMMAND_ICONS['align'], 18))
        self.align_button = Gtk.MenuButton(child=align_box, css_classes=['flat'],
                                           tooltip_text='Align or space selected objects')
        self.align_button.set_size_request(32, 32)
        self.align_button.update_property([Gtk.AccessibleProperty.LABEL], ['Align'])
        align_popover = Gtk.Popover()
        align_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.ribbon_align_buttons = {}
        for icons in ALIGNMENT_ROWS:
            for icon in icons:
                def run_align(_btn, option=icon.name):
                    align_popover.popdown()
                    self.align_objects(option)

                item = ribbon_button(icon, icon.name, run_align, tip=icon.name)
                item.add_css_class('flat')
                align_list.append(item)
                self.ribbon_align_buttons[icon.name] = item
        align_list.append(Gtk.Separator())

        def run_center(_btn):
            align_popover.popdown()
            self.center_on_page()

        self.ribbon_center_on_page = Gtk.Button(label=editor_model.CENTER_ON_PAGE, css_classes=['flat'])
        self.ribbon_center_on_page.connect('clicked', run_center)
        align_list.append(self.ribbon_center_on_page)
        align_list.append(Gtk.Separator())
        self.ribbon_align_to = {}
        first = None
        for choice in editor_model.ALIGN_TO:
            item = Gtk.CheckButton(label=f'Align to {choice}')
            if first is None:
                first = item
            else:
                item.set_group(first)
            handler = item.connect('toggled',
                                   lambda button, picked=choice: button.get_active() and self.set_align_to(picked))
            self.ribbon_align_to[choice] = (item, handler)
            align_list.append(item)
        align_popover.set_child(align_list)
        self.align_button.set_popover(align_popover)
        selection_inline.append(self.align_button)
        compact_menu = Gio.Menu()
        self.selection_menu = Gtk.MenuButton(label='Selection', menu_model=compact_menu,
                                             halign=Gtk.Align.START, hexpand=False)
        self.compact_selection = compact_menu
        self.selection_squeezer = Adw.Squeezer(transition_type=Adw.SqueezerTransitionType.NONE,
                                               halign=Gtk.Align.START, hexpand=False)
        self.selection_squeezer.add(selection_inline)
        self.selection_squeezer.add(self.selection_menu)
        self.selection_tools.append(self.selection_squeezer)
        self.selection_squeezer.connect('notify::visible-child', self.selection_presentation)
        self.selection_tools.append(self.path_operation_commands())
        self.trace_button = self.icon_button(self.selection_tools, 'trace', lambda *_: self.trace_sticker())
        self.edit_text_ribbon_button = ribbon_button(COMMAND_ICONS['text'], 'Edit Text…',
                                                     lambda *_: self.text_dialog(), tip='Edit the selected text')
        self.selection_tools.append(self.edit_text_ribbon_button)
        toolbar.append(self.selection_tools)
        document = Gtk.Box(spacing=6)
        self.document_title = Gtk.Label(width_chars=1, max_width_chars=28,
                                        ellipsize=Pango.EllipsizeMode.MIDDLE, css_classes=['heading'])
        document.append(self.document_title)
        self.save_state = Gtk.Label(css_classes=['caption', 'dim-label'], visible=False)
        document.append(self.save_state)
        header.set_title_widget(document)

        fit_popover = Gtk.Popover()
        fit_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for label, cb in (('Fit to Page (Ctrl+0)', lambda: self.canvas.fit_page()),
                          ('Fit to Mat (Ctrl+Alt+0)', lambda: self.canvas.fit_mat()),
                          ('Fit to Selection (Ctrl+Shift+0)', lambda: self.canvas.fit_selection())):
            item = Gtk.Button(label=label, css_classes=['flat'])
            item.connect('clicked', lambda _b, fn=cb: (fit_popover.popdown(), fn()))
            fit_list.append(item)
        fit_list.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        for label, cb in (('Page Focus', lambda: self.toggle_page_focus()),
                          ('Fit All', lambda: self.fit(None))):
            item = Gtk.Button(label=label, css_classes=['flat'])
            item.connect('clicked', lambda _b, fn=cb: (fit_popover.popdown(), fn()))
            fit_list.append(item)
        fit_popover.set_child(fit_list)
        fit_button = Gtk.MenuButton(label='Fit', css_classes=['scc-pill'],
                                    popover=fit_popover, tooltip_text='Fit view (Page, Mat, Selection)')
        fit_button.update_property([Gtk.AccessibleProperty.LABEL], ['Fit to view'])
        # log10 of the canvas's zoom, so a step is the same change anywhere.
        self.zoom_slider = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, *(math.log10(limit) for limit in DesignCanvas.ZOOM_LIMITS), 0.01)
        self.zoom_slider.set_draw_value(False)
        self.zoom_slider.set_size_request(100, -1)
        self.zoom_slider.set_tooltip_text('Zoom')
        self.zoom_slider.update_property([Gtk.AccessibleProperty.LABEL], ['Zoom'])
        self.zoom_slid = self.zoom_slider.connect(
            'value-changed', lambda slider: self.canvas.zoom_by(10 ** slider.get_value() / self.canvas.zoom))
        zoom, self.zoom_readout = zoom_controls(lambda factor: self.canvas.zoom_by(factor),
                                                lambda: self.fit(None), fit_button=fit_button,
                                                slider=self.zoom_slider, center=lambda: self.canvas.center_page())
        self.tools = TOOL_NAMES
        self.tool = GtkToolStrip(changed=self.tool_changed)
        self.tool.add_css_class('scc-design-rail')
        # Studio's basic shapes, where people look for shapes: under the shape tools.
        shapes_menu = self.tool.menus['Shape tools']
        shape_list = shapes_menu.get_child()
        shape_list.append(Gtk.Separator(margin_top=4, margin_bottom=2))
        shape_list.append(Gtk.Label(label='Add a shape', xalign=0, margin_start=8,
                                    css_classes=['dim-label', 'caption']))
        for name in design_tools.BASIC_SHAPES:
            item = Gtk.Button(label=name, css_classes=['flat'])
            item.get_child().set_xalign(0)
            item.connect('clicked', lambda _button, name=name: (shapes_menu.popdown(), self.commit(
                self.project.shapes + (design_tools.basic_shape(name, self.project.width, self.project.height),),
                (len(self.project.shapes),))))
            shape_list.append(item)
        self.clipboard = open_designs.Clipboard()
        self.options_bar = self.tool_options_bar()
        self.commands.append(self.options_bar)
        self.tile_options = None   # what Tile Design last saved with
        self.exporting_stickers = False

        self.canvas = DesignCanvas(self)
        self.canvas.set_cursor_from_name('default')
        file_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        file_drop.connect('drop', self.files_dropped)
        self.canvas.add_controller(file_drop)
        # The right dock as the Craft apps have it: Properties | Layers on top,
        # and under them a second tab strip with the panels that used to open
        # as windows (Page Setup, Transform, Replicate, …), one tab each.
        # Properties stacks the sections that apply to the selection.
        self.inspector = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.panel_tabs, self.panel_sections, self.panel_scrolls = {}, {}, {}
        self._panel_context, self._pinned_panel = frozenset(), None
        # key, title, builder, tab (else a Properties section), and the tab's label
        # when the title is too long for a strip 260 px wide (the title is the tooltip).
        self._panels = (
            ('line', 'Cut and Fill', self.style_panel, False, None),
            ('text', 'Text', self.text_panel, False, None),
            ('effects', 'Image', self.effects_panel, False, None),
            ('align', 'Arrange', self.align_panel, False, None),
            ('page', 'Page Setup', self.page_panel, True, 'Page'),
            ('grid', 'Grid and Guides', self.grid_panel, True, 'Grid'),
            ('transform', 'Transform', self.transform_panel, True, None),
            ('replicate', 'Replicate', self.replicate_panel, True, None),
            ('modify', 'Path Operations', self.modify_panel, True, 'Paths'),
            ('offset', 'Offset', self.offset_panel, True, None),
            ('warp', 'Warp', self.warp_panel, True, None),
            ('rhinestone', 'Rhinestones', lambda inspector: gtk_rhinestone.build(self, inspector), True, 'Stones'),
            ('emboss', 'Emboss', lambda inspector: gtk_emboss.build(self, inspector), True, None),
            ('trace', 'Trace', self.trace_panel, True, None),
            ('nesting', 'Nest', self.nesting_panel, True, None),
        )
        self.properties_empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                        margin_start=12, margin_end=12, margin_top=10)
        self.properties_empty.append(Gtk.Label(label='Select an object to see its properties.', xalign=0,
                                               wrap=True, css_classes=['dim-label']))
        self.inspector.append(self.properties_empty)
        self.dock_tabs = DockTabs('Panels')
        for key, label, build, tab, short in self._panels:
            scroll, content = panel(260, label)
            build(content)
            content.end_section()
            self.panel_scrolls[key] = scroll
            if tab:
                self.panel_tabs[key] = scroll
                self.dock_tabs.add(key, label, scroll, label=short)
            else:
                scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)
                scroll.set_vexpand(False)
                section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
                expander = Section(label, owner='Properties')
                expander.set_margin_start(12)
                expander.set_margin_end(8)
                expander.set_margin_top(6)
                expander.body.append(scroll)
                section.append(expander)
                section.append(Gtk.Separator())
                section.section = expander
                self.panel_sections[key] = section
                self.inspector.append(section)
        self.option_snap.set_active(self.snap.get_active())
        self.option_snap.connect('toggled', lambda widget: self.snap.set_active(widget.get_active()))
        self.snap.connect('toggled', lambda widget: self.option_snap.set_active(widget.get_active()))

        inspector_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        inspector_scroll.set_child(self.inspector)
        self.inspector_scroll = inspector_scroll
        self.dock_top = DockTabs('Properties and Layers')
        self.dock_top.add('properties', 'Properties', inspector_scroll)
        self.dock_top.add('layers', 'Layers', self.objects_panel())
        self.dock_top.connect('switch-page', lambda *_: self.canvas.queue_draw())
        # Send, when the window adds it (set_send), is a third tab here and has the dock to itself.
        self._sending = False
        self._design_tab = 'properties'   # the tab Send goes back to when it is left
        self.dock_top.connect('notify::page', lambda *_: self._top_changed())
        self.dock_tabs.connect('switch-page', lambda *_: self.canvas.queue_draw())
        self.dock_tabs.connect('notify::page', lambda *_: (gtk_rhinestone.refresh(self), gtk_emboss.refresh(self)))
        self._user_split = self._ui_state['sidebar_split_user']
        default_pos = round(600 * self._ui_state['properties_ratio']) if self._user_split else 340
        self.property_position = default_pos
        self.dock = dock = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, position=self.property_position,
                         width_request=self._saved_sidebar_width,
                         css_classes=['scc-design-sidebar'],
                         resize_start_child=False, resize_end_child=True,
                         shrink_start_child=False, shrink_end_child=False)
        dock.set_start_child(self.dock_top)
        dock.set_end_child(self.dock_tabs)
        dock.connect('notify::position', self._on_dock_split)
        self.workspace_panes = workspace_panes = Gtk.Paned(
            orientation=Gtk.Orientation.HORIZONTAL, wide_handle=False,
            resize_start_child=True, resize_end_child=False,
            shrink_start_child=False, shrink_end_child=False, hexpand=True)
        canvas_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.notice_bar = Gtk.Frame(visible=False, css_classes=['scc-notice'])
        notice_row = Gtk.Box(spacing=8, margin_start=10, margin_end=6, margin_top=5, margin_bottom=5)
        self.notice_label = Gtk.Label(xalign=0, yalign=0, hexpand=True, wrap=True, selectable=True)
        # At most NOTICE_LINES lines over the canvas; a longer message scrolls inside the notice.
        self.notice_text = NoticeText(self.notice_label, NOTICE_LINES)
        self.dismiss_notice_button = dismiss = self.button(notice_row, 'Dismiss', lambda *_: self.clear_notice())
        dismiss.update_property([Gtk.AccessibleProperty.LABEL], ['Dismiss notice'])
        dismiss.set_valign(Gtk.Align.START)
        notice_row.append(self.notice_text)
        notice_row.reorder_child_after(self.notice_text, None)
        self.notice_bar.set_child(notice_row)
        canvas_box.append(self.tab_strip())
        canvas_box.append(self.notice_bar)
        self.canvas.set_vexpand(True)
        # The canvas under an overlay, so a widget laid over it (Send's preview) takes exactly its place.
        self.canvas_area = Gtk.Overlay(child=self.canvas, vexpand=True)
        canvas_box.append(self.canvas_area)
        workspace_panes.set_start_child(canvas_box)
        workspace_panes.set_end_child(dock)
        workspace = Gtk.Box()
        workspace.append(self.tool)
        self.rail_divider = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        workspace.append(self.rail_divider)
        workspace.append(workspace_panes)
        self.panel_rail_divider = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        workspace.append(self.panel_rail_divider)
        self.panel_rail = self.build_panel_rail()
        workspace.append(self.panel_rail)
        self.view.set_content(workspace)

        footer_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.export_requirement = Gtk.Label(xalign=0, wrap=True, visible=False,
                                            margin_start=12, margin_end=12, margin_top=4,
                                            css_classes=['caption', 'warning'])
        footer_column.append(self.export_requirement)
        footer = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=6, margin_bottom=8)
        footer_column.append(footer)
        footer.append(self.tool_hint)
        # One line, cut short with an ellipsis: long messages are in the notice over the canvas.
        self.status = Gtk.Label(xalign=1, hexpand=True, single_line_mode=True, ellipsize=Pango.EllipsizeMode.END,
                                width_chars=8)
        footer.append(self.status)
        self.option_grid.set_active(self.show_grid.get_active())
        self.option_grid.connect('toggled', lambda widget: self.show_grid.set_active(widget.get_active()))
        self.show_grid.connect('toggled', lambda widget: self.option_grid.set_active(widget.get_active()))
        for widget in (self.option_snap, self.option_grid, self.unit_button):
            footer.append(widget)
        footer.append(zoom)
        self.trace_next = self.button(footer, 'Trace and Bleed…', self.trace_next_sticker)
        self.review = self.button(footer, 'Export Print & Cut…', lambda *_: self.export_stickers())
        # A design with nothing to print goes straight to Send for review.
        self.cut_button = self.button(footer, 'Review in Send', lambda *_: self.open_send())
        self.cut_button.set_tooltip_text('Open design in Send (Ctrl+F2)')
        for widget in (self.trace_next, self.review, self.cut_button):
            widget.add_css_class('suggested-action')
        self.view.add_bottom_bar(footer_column)
        self.canvas.connect('resize', self._update_footer_compact)
        if self.parent is not None:
            self.parent.connect('notify::default-width', self._update_footer_compact)
        self.menu_bar = self.build_design_menus(shortcuts)
        header.pack_start(self.menu_bar)
        protect_settings_wheel(self.view)
        self.view.add_css_class('scc-workspace')
        self.view.add_css_class('scc-design')
        self.update_field_units()
        self.refresh_objects((0,) if project.shapes else ())
        if not self._sidebar_open:
            self.set_sidebar_visible(False, persist=False)
        self.tool_changed()
        self._restoring_ui = False

    def _persist_ui(self, **updates):
        if self._restoring_ui:
            return
        try:
            config.save_design_ui(updates)
        except OSError:
            pass

    def _on_dock_split(self, *_args):
        if self._restoring_ui:
            return
        height = self.dock.get_height()
        if height > 100 and self.dock.get_visible():
            self._user_split = True
            self._pending_split_ratio = self.dock.get_position() / height
            if getattr(self, '_split_save_id', None) is not None:
                GLib.source_remove(self._split_save_id)

            def flush():
                self._split_save_id = None
                self._persist_ui(properties_ratio=self._pending_split_ratio, sidebar_split_user=True)
                return GLib.SOURCE_REMOVE

            self._split_save_id = GLib.timeout_add(250, flush)

    def set_sidebar_visible(self, visible, *, persist=True):
        if not visible and self.keep_dock():
            self.show_message('The cutter is running: Pause Cut and Cancel Cut are in the Send tab, so the dock stays open.')
            return False
        self._sidebar_open = bool(visible)
        self.dock.set_visible(self._sidebar_open)
        if persist:
            self._persist_ui(sidebar_collapsed=not self._sidebar_open)
        return True

    SEND = 'send'

    def set_send(self, pane):
        """The Send tab, after Layers."""
        self.dock_top.add(self.SEND, 'Send', pane)

    def sending(self):
        """Whether the Send tab is the one on view."""
        return self.dock_top.current_key() == self.SEND

    def show_send(self, on=True):
        """Choose the Send tab, or go back from it to the tab it was chosen from."""
        if on and not self._sidebar_open:
            self.set_sidebar_visible(True, persist=False)
        if bool(on) != self.sending():
            self.dock_top.select(self.SEND if on else self._design_tab)

    def leave_send(self):
        """Window › Design: leave the Send tab for the design, if Send is on view."""
        self.show_send(False)
        if not self.sending():
            self.canvas.grab_focus()

    def _top_changed(self):
        key = self.dock_top.current_key()
        sending = key == self.SEND
        if not sending and key is not None:
            self._design_tab = key
        if sending != self._sending:
            self._sending = sending
            if sending:
                # Send has the dock's whole height: the panel tabs edit the design, which its
                # preview covers. The dock keeps the width the panel tabs gave it.
                self.dock.set_size_request(max(self._saved_sidebar_width,
                                               self.dock.measure(Gtk.Orientation.HORIZONTAL, -1)[1]), -1)
            self.dock_tabs.set_visible(not sending)
            gtk_rhinestone.refresh(self)
            gtk_emboss.refresh(self)
            if not sending:
                self.dock.set_size_request(self._saved_sidebar_width, -1)
            if self.on_send_toggled is not None:
                self.on_send_toggled(sending)

    def cover_canvas(self, widget):
        """Lay a widget over the canvas, edge to edge: Send's preview. It starts hidden; showing
        and hiding it moves nothing, the canvas under it included."""
        widget.set_visible(False)
        self.canvas_area.add_overlay(widget)
        self.canvas_area.set_clip_overlay(widget, True)

    def set_panel_context(self, keys):
        """Show the Properties sections that apply now. One opened by hand
        stays until the selection changes what applies."""
        keys = frozenset(keys)
        if keys != self._panel_context:
            self._pinned_panel = None
        self._panel_context = keys
        shown = set(keys) | ({self._pinned_panel} if self._pinned_panel in self.panel_sections else set())
        for key, section in self.panel_sections.items():
            section.set_visible(key in shown)
        self.properties_empty.set_visible(not shown)

    def build_panel_rail(self):
        icons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                        margin_top=4, margin_bottom=4, margin_start=3, margin_end=3,
                        css_classes=['scc-panel-rail'])
        self.panel_rail_buttons = {}
        self._syncing_rail = False
        for idx, key in enumerate(design_tools.PANEL_ORDER):
            if idx == 1:
                icons.append(Gtk.Separator(margin_top=2, margin_bottom=2))
            icon = design_tools.PANEL_ICONS[key]
            btn = design_icon_button(icon, toggle=True, size=30, icon_size=17)
            btn.set_tooltip_text(icon.tooltip)
            btn.update_property([Gtk.AccessibleProperty.LABEL], [icon.name])
            btn.connect('toggled', self._on_panel_rail_toggled, key)
            icons.append(btn)
            self.panel_rail_buttons[key] = btn
        self.dock_top.connect('notify::page', self._sync_panel_rail)
        self.dock_tabs.connect('notify::page', self._sync_panel_rail)
        self.dock.connect('notify::visible', self._sync_panel_rail)
        self._sync_panel_rail()
        # A short window scrolls the icons instead of growing to fit them.
        return Gtk.ScrolledWindow(child=icons, width_request=38, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                  vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)

    def _sync_panel_rail(self, *_args):
        self._syncing_rail = True
        try:
            visible = self.dock.get_visible() and not self.sending()
            for key, btn in self.panel_rail_buttons.items():
                tabs = self.dock_top if key == 'properties' else self.dock_tabs
                btn.set_active(visible and tabs.current_key() == key)
        finally:
            self._syncing_rail = False

    def _on_panel_rail_toggled(self, button, key):
        if self._syncing_rail:
            return
        if key == 'properties' and not button.get_active():
            self.set_sidebar_visible(False)
        elif not (self.sending() and self.keep_dock()):
            if key == 'page':
                self.open_page_setup()
            else:
                self.open_panel(key)
        self._sync_panel_rail()

    @property
    def _active_panel(self):
        """The panel whose tab is on view under Properties, or None."""
        shown = self.dock.get_visible() and self.dock_tabs.get_visible()
        return self.dock_tabs.current_key() if shown else None

    def shown_panels(self):
        """The Properties sections on view, then the panel whose tab is selected."""
        current = self._active_panel
        return [key for key, *_ in self._panels
                if (key in self.panel_sections and self.panel_sections[key].get_visible()) or key == current]

    def open_panel(self, key):
        """Show a panel: its tab, or its Properties section."""
        if key != 'properties' and key not in self.panel_tabs and key not in self.panel_sections:
            return
        self._sidebar_open = True
        self.dock.set_visible(True)
        if self.sending():
            # Every panel edits the design: leave Send, which hides the panel tabs.
            self.show_send(False)
            if self.sending():
                return   # the window kept Send (a cut is running, say)
        if key in self.panel_tabs:
            self.dock_tabs.select(key)
            gtk_rhinestone.refresh(self)
            gtk_emboss.refresh(self)
            self.canvas.queue_draw()
            return
        if key == 'properties':
            self.dock_top.select(key)
            return
        self._pinned_panel = key
        self.set_panel_context(self._panel_context)
        self.panel_sections[key].section.set_expanded(True)
        self.dock_top.select('properties')

    def set_unit(self, unit, *, persist=True):
        if unit not in ('mm', 'in'):
            return
        previous_unit = getattr(self, 'unit', 'mm')
        self.unit = unit
        if hasattr(self, 'unit_button'):
            index = 0 if unit == 'mm' else 1
            if self.unit_button.get_selected() != index:
                self.unit_button.set_selected(index)
        self.update_field_units()
        if previous_unit != unit:
            old_factor = design_tools.mm_per_unit(previous_unit)
            new_factor = design_tools.mm_per_unit(unit)
            for attr, digits in (('shape_radius', 2), ('eraser_size', 1)):
                widget = getattr(self, attr, None)
                if widget is not None:
                    adj = widget.get_adjustment()
                    val = widget.get_value() * old_factor / new_factor
                    lo = adj.get_lower() * old_factor / new_factor
                    hi = adj.get_upper() * old_factor / new_factor
                    step = max(0.01, adj.get_step_increment() * old_factor / new_factor)
                    widget.set_digits(3 if unit == 'in' else digits)
                    widget.set_range(lo, hi)
                    widget.set_increments(step, step * 5)
                    widget.set_value(val)
        self.refresh_objects(self.selected_indices())
        if persist:
            self._persist_ui(units=unit)

    def update_field_units(self):
        for key, _, label in TRANSFORM_FIELDS:
            if key == 'rotation':
                continue
            caption = label.replace('(mm)', f'({self.unit})')
            for widget in (self.fields[key], self.context_fields[key][0]):
                widget.set_tooltip_text(caption)
                widget.update_property([Gtk.AccessibleProperty.LABEL], [caption])
        caption = f'Corner radius ({self.unit})'
        for widget in (self.fields['radius'], self.prop_radius):
            widget.get_parent().get_first_child().set_label(caption)
            widget.update_property([Gtk.AccessibleProperty.LABEL], [caption])

    def toggle_page_focus(self):
        hide_mat = self.show_mat.get_active()
        self.show_mat.set_active(not hide_mat)
        if hide_mat:
            self.canvas.fit_page()
        else:
            self.fit(None)

    def _to_unit(self, mm):
        return mm / design_tools.mm_per_unit(self.unit)

    def _from_unit(self, value):
        return value * design_tools.mm_per_unit(self.unit)

    def path_operation_commands(self):
        """Weld, Subtract and Intersect, with the other path operations in a
        More menu, while two or more shapes are selected; as in Qt."""
        def action(name):
            return 'design.' + name.lower().replace(' ', '-')

        inline = Gtk.Box(spacing=4)
        self.path_buttons = {}
        for name in design_tools.TOOLBAR_PATH_OPERATIONS:
            widget = Gtk.Button(label=name, css_classes=['flat'])
            widget.connect('clicked', lambda *_, name=name: self.modify_shapes(name))
            inline.append(widget)
            self.path_buttons[name] = widget
        more = Gio.Menu()
        for name in (*editor_model.PATH_OPERATIONS, 'Detach Lines'):
            if name not in design_tools.TOOLBAR_PATH_OPERATIONS:
                more.append(name, action(name))
        more_button = Gtk.MenuButton(label='More', menu_model=more, css_classes=['flat'])
        more_button.update_property([Gtk.AccessibleProperty.LABEL], ['More path operations'])
        inline.append(more_button)
        compact = Gio.Menu()
        for name in (*editor_model.PATH_OPERATIONS, 'Detach Lines'):
            compact.append(name, action(name))
        compact_button = Gtk.MenuButton(label='Path', menu_model=compact, halign=Gtk.Align.START)
        compact_button.update_property([Gtk.AccessibleProperty.LABEL], ['Path operations'])
        squeezer = Adw.Squeezer(transition_type=Adw.SqueezerTransitionType.NONE, halign=Gtk.Align.START,
                                hexpand=False)
        squeezer.add(inline)
        squeezer.add(compact_button)
        self.path_tools = Gtk.Box(spacing=4, visible=False)
        self.path_tools.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=6, margin_bottom=6))
        self.path_tools.append(squeezer)
        return self.path_tools

    def tool_options_bar(self):
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=['scc-design-options'])
        frame.update_property([Gtk.AccessibleProperty.LABEL], ['Tool options'])
        row = Gtk.Box(spacing=6, margin_start=8, margin_end=12, margin_top=4, margin_bottom=4)
        frame.append(row)
        self.context_transform = Gtk.Box(spacing=6)
        self.context_fields = {}
        for field, prefix, name in TRANSFORM_FIELDS:
            if field in ('width', 'rotation'):
                self.context_transform.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
            entry = Gtk.Entry(width_chars=7, max_width_chars=9, input_purpose=Gtk.InputPurpose.NUMBER)
            entry.update_property([Gtk.AccessibleProperty.LABEL], [name])
            entry.set_tooltip_text(name)
            entry.connect('activate', self.apply_context_field, field)
            focus_ctl = Gtk.EventControllerFocus()
            focus_ctl.connect('leave', lambda _c, e=entry, f=field: self.apply_context_field(e, f))
            entry.add_controller(focus_ctl)
            label = Gtk.Label(label='↻' if field == 'rotation' else prefix, css_classes=['dim-label'])
            self.context_transform.append(label)
            self.context_transform.append(entry)
            self.context_fields[field] = entry, label
            if field == 'height':
                self.context_lock_aspect = design_icon_button(COMMAND_ICONS['lock_ratio'], toggle=True, size=28, icon_size=16)
                self.context_lock_aspect.set_tooltip_text('Lock aspect ratio')
                self.context_lock_aspect.update_property([Gtk.AccessibleProperty.LABEL], ['Lock aspect ratio'])
                self.context_lock_aspect.connect('toggled', lambda btn: self.lock_aspect.set_active(btn.get_active())
                                                 if hasattr(self, 'lock_aspect') and self.lock_aspect.get_active() != btn.get_active() else None)
                self.context_transform.append(self.context_lock_aspect)
        row.append(self.context_transform)
        self.context_type = Gtk.Box(spacing=6)
        self.type_families = ()
        self.type_font = Gtk.DropDown()
        self.type_font.set_enable_search(True)
        self.type_font.update_property([Gtk.AccessibleProperty.LABEL], ['Font'])
        self.type_size = Gtk.SpinButton.new_with_range(3, 283, 1)
        self.type_size.set_digits(1)
        self.type_size.set_value(28.3)
        self.type_size.set_width_chars(5)
        self.type_size.update_property([Gtk.AccessibleProperty.LABEL], ['Text size (pt)'])
        self.type_size.set_tooltip_text('Text size (pt)')
        self.type_align = Gtk.DropDown.new_from_strings(['Left', 'Center', 'Right'])
        self.type_align.update_property([Gtk.AccessibleProperty.LABEL], ['Text alignment'])
        self.type_font.connect('notify::selected', self.apply_context_text)
        self.type_size.connect('value-changed', self.apply_context_text)
        self.type_align.connect('notify::selected', self.apply_context_text)
        self.context_type.append(self.type_font)
        self.context_type.append(self.type_size)
        self.context_type.append(self.type_align)
        row.append(self.context_type)

        self.draw_options = Gtk.Box(spacing=6, visible=False)
        self.draw_options.append(Gtk.Label(label='Action', css_classes=['dim-label']))
        self.new_action = Gtk.DropDown.new_from_strings([ACTION_LABELS[a] for a in ACTIONS])
        self.new_action.update_property([Gtk.AccessibleProperty.LABEL], ['New object action'])
        self.new_action.set_tooltip_text('Cut action for new shapes.')
        self.draw_options.append(self.new_action)
        row.append(self.draw_options)

        self.radius_option = Gtk.Box()
        self.shape_radius = self.spin(self.radius_option, 'Radius (mm)', 0, 100, 3, step=0.5)
        row.append(self.radius_option)
        self.sides_option = Gtk.Box(visible=False)
        self.sides = self.spin(self.sides_option, 'Sides', 3, 64, 5, step=1, digits=0)
        self.sides.set_width_chars(3)
        self.sides.update_property([Gtk.AccessibleProperty.LABEL], ['Sides'])
        row.append(self.sides_option)
        self.close_polygon = self.button(row, 'Close Shape', lambda *_: self.finish_polygon(closed=True))
        self.close_polygon.set_visible(False)
        self.close_polygon.set_tooltip_text('Close outline (Double-click or Enter to leave open).')
        self.eraser_options = Gtk.Box(spacing=6, visible=False)
        self.eraser_size = self.spin(self.eraser_options, 'Size (mm)', 0.2, 50, 3.0, step=0.5, digits=1)
        self.eraser_size.set_width_chars(4)
        row.append(self.eraser_options)
        self.measure_options = Gtk.Box(spacing=6, visible=False)
        self.measure_label = Gtk.Label(label='Drag to measure', xalign=0)
        self.measure_label.update_property([Gtk.AccessibleProperty.LABEL], ['Measurement'])
        self.measure_options.append(self.measure_label)
        self.scale_to_button = self.button(self.measure_options, 'Scale Selection to Length…', self.scale_to_length)
        self.scale_to_button.set_tooltip_text('Scale selection to a measured length.')
        row.append(self.measure_options)
        self.point_menu_items = Gio.Menu()
        self.point_menu = Gtk.MenuButton(label='Point Actions', menu_model=self.point_menu_items,
                                         visible=False)
        point_inline = Gtk.Box(spacing=4)
        self.point_inline_buttons = {}
        for label in path_edit.POINT_ACTIONS:
            btn = self.button(point_inline, label, lambda _b=None, option=label: self.point_action(option))
            btn.add_css_class('flat')
            self.point_inline_buttons[label] = btn
        self.point_options = Adw.Squeezer(transition_type=Adw.SqueezerTransitionType.NONE,
                                          homogeneous=False, allow_none=False, visible=False)
        self.point_options.add(point_inline)
        self.point_options.add(self.point_menu)
        row.append(self.point_options)
        # Snap, Grid and units sit in the status bar, labeled, as in Qt.
        self.option_snap = Gtk.CheckButton(label='Snap', tooltip_text='Snap to the grid')
        self.option_grid = Gtk.CheckButton(label='Grid', tooltip_text='Show the grid')
        self.unit_button = Gtk.DropDown.new_from_strings(['mm', 'in'])
        self.unit_button.update_property([Gtk.AccessibleProperty.LABEL], ['Units'])
        self.unit_button.set_selected(0 if self.unit == 'mm' else 1)
        self.unit_button.connect('notify::selected', lambda drop, _p: self.set_unit(('mm', 'in')[drop.get_selected()]))
        # Shown in the status bar, left, as in Qt: what the tool does next.
        self.tool_hint = Gtk.Label(label=TOOLS[0].hint, xalign=0, hexpand=True,
                                   css_classes=['dim-label', 'caption'], ellipsize=Pango.EllipsizeMode.END)
        self.tool_hint.set_tooltip_text(TOOLS[0].hint)
        return frame

    def refresh_measurement(self):
        if self.measurement is None:
            self.measure_label.set_text('Drag to measure')
            self.scale_to_button.set_sensitive(False)
            return
        length, angle = segment_measurement(*self.measurement)
        self.measure_label.set_text(f'{length:.2f} mm at {round(angle, 1) + 0.0:.1f}°')
        self.scale_to_button.set_sensitive(length > 0.05 and bool(self.selected_indices()))

    def scale_to_length(self, _button):
        if not self.scale_to_button.get_sensitive():
            return
        start, end = self.measurement
        measured, _ = segment_measurement(start, end)
        alert = Adw.AlertDialog(heading='Scale to Length', body='Enter actual length of measured distance.')
        field = Gtk.SpinButton.new_with_range(0.1, 1000, 0.1)
        field.set_value(measured)
        field.set_digits(2)
        field.update_property([Gtk.AccessibleProperty.LABEL], ['Length (mm)'])
        row = Gtk.Box(spacing=6)
        row.append(field)
        row.append(Gtk.Label(label='mm'))
        alert.set_extra_child(row)
        alert.add_response('cancel', 'Cancel')
        alert.add_response('scale', 'Scale')
        alert.set_close_response('cancel')
        alert.set_default_response('scale')

        def apply(_alert, response):
            if response != 'scale':
                return
            selection = self.selected_indices()
            if not selection:
                return
            field.update()
            length = field.get_value()
            factor = length / measured
            try:
                shapes = editor_model.scale_selection(self.project.shapes, selection, start, factor)
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return
            self.measurement = (start, (start[0] + (end[0] - start[0]) * factor,
                                        start[1] + (end[1] - start[1]) * factor))
            self.commit(shapes, selection)
            self.show_message(f'Scaled selection to {length:g} mm.')

        alert.connect('response', apply)
        alert.present(self.parent)

    def apply_context_field(self, entry, field):
        try:
            value = locale.atof(entry.get_text())
            if not math.isfinite(value):
                raise ValueError
        except ValueError:
            self.show_message('Enter a number.', level='warning')
        else:
            self.fields[field].set_value(value)
        self.refresh_context_fields()

    def refresh_context_fields(self):
        has_selection = bool(self.selected_indices())
        self.context_transform.set_visible(has_selection and
                                           self.active_tool in ('Select', *TRANSFORM_MODES))
        for key, (entry, label) in self.context_fields.items():
            source = self.fields[key]
            entry.set_visible(source.get_sensitive())
            label.set_visible(source.get_sensitive())
            entry.set_text(locale.format_string('%.3f', source.get_value()).rstrip('0').rstrip(
                locale.localeconv()['decimal_point']))

    def context_text_spec(self):
        selection = self.selected_indices()
        if len(selection) == 1:
            shape = self.project.shapes[selection[0]]
            if shape.text:
                return selection[0], shape.text
        return None, None

    def apply_context_text(self, *_args):
        if self.loading or not self.type_families:
            return
        index, spec = self.context_text_spec()
        if spec is None:
            return
        family = self.type_font.get_selected()
        if family >= len(self.type_families):
            return
        spec = text_runs.restyled(spec, replace(
            text_runs.shown(spec), family=self.type_families[family],
            size_mm=round(self.type_size.get_value() / POINTS_PER_MM, 3),
            align=('left', 'center', 'right')[self.type_align.get_selected()]))
        try:
            shapes, selection = design_text.edit(self.project, spec, index)
        except ValueError as error:
            self.show_message(str(error), level='warning')
        else:
            self.commit(shapes, selection)

    def refresh_context_type(self):
        typing = self.active_tool == 'Type'
        self.context_type.set_visible(typing)
        if not typing:
            return
        _, spec = self.context_text_spec()
        previous, self.loading = self.loading, True
        try:
            if not self.type_families:
                families, family, _ = design_text.font_choices(spec)
                self.type_families = families
                self.type_font.set_model(Gtk.StringList.new(families))
                self.type_font.set_selected(families.index(family))
            if spec:
                if spec.family in self.type_families:
                    self.type_font.set_selected(self.type_families.index(spec.family))
                self.type_size.set_value(round(spec.size_mm * POINTS_PER_MM, 1))
                self.type_align.set_selected(('left', 'center', 'right').index(spec.align))
        except ValueError as error:
            self.show_message(str(error), level='warning')
        finally:
            self.loading = previous

    @staticmethod
    def icon_button(parent, icon, callback):
        button = design_icon_button(COMMAND_ICONS[icon] if isinstance(icon, str) else icon)
        button.connect('clicked', callback)
        parent.append(button)
        return button

    def objects_panel(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                        margin_start=8, margin_end=8, margin_top=6, margin_bottom=8)
        header = Gtk.Box(spacing=4)
        # The Layers tab names the pane; as in Illustrator, one panel holds the layers with their objects nested in them.
        header.append(Gtk.Box(hexpand=True))
        # Labeled, so the button that makes layers stands out among the icon-only ones.
        self.new_layer_button = ribbon_button(COMMAND_ICONS['new_layer'], 'New Layer',
                                              lambda *_: self.change_layers(self.new_layer),
                                              tip='Add layer on top and set as current')
        header.append(self.new_layer_button)
        self.add_button = design_icon_button(COMMAND_ICONS['plus'], size=28, icon_size=16)
        self.add_button.set_tooltip_text(editor_model.ADD_SHAPE_TIP)
        self.add_button.update_property([Gtk.AccessibleProperty.LABEL], ['Add Shape'])
        self.add_button.connect('clicked', self.add_shape)
        header.append(self.add_button)
        options = Gtk.MenuButton(child=tool_image(COMMAND_ICONS['more'], 16), tooltip_text='Object options',
                                 css_classes=['flat'])
        options.update_property([Gtk.AccessibleProperty.LABEL], ['Object options'])
        menu = Gtk.Popover()
        more_objects = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for field, label, callback in (
                ('rename_button', 'Rename…', lambda: self.rename_object()),
                ('visibility_button', 'Hide', lambda: self.toggle_selected_visibility()),
                ('lock_button', 'Lock', lambda: self.toggle_lock()),
                ('toggle_group_button', 'Collapse Group', lambda: self.toggle_selected_group()),
                ('duplicate', 'Duplicate', lambda: self.duplicate_shape(None)),
                ('remove', 'Delete', lambda: self.delete_shape(None)),
                ('group_button', 'Group', lambda: self.group_selected()),
                ('ungroup_button', 'Ungroup', lambda: self.group_selected(release=True)),
                ('forward', 'Bring Forward', lambda: self.reorder(1)),
                ('backward', 'Send Backward', lambda: self.reorder(-1)),
                ('layer_options_button', 'Layer Options…', lambda: self.open_layer_options()),
                ('move_to_layer_button', 'Move Selection to Current Layer', lambda: self.move_selection_to_layer()),
                ('delete_layer_button', 'Delete Layer', lambda: self.delete_layer())):
            def activate(_button, command=callback):
                menu.popdown()
                command()

            item = self.button(more_objects, label, activate)
            item.add_css_class('flat')
            setattr(self, field, item)
        menu.set_child(more_objects)
        self.object_options_popover = menu
        options.set_popover(menu)
        header.append(options)
        panel.append(header)
        self.layer_options_window()
        self.objects = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE, css_classes=['scc-objects-list'])
        self.objects.update_property([Gtk.AccessibleProperty.LABEL], ['Layers and objects'])
        placeholder = Gtk.Label(label='No objects.',
                                margin_top=14, margin_bottom=14, margin_start=8, margin_end=8,
                                wrap=True, justify=Gtk.Justification.CENTER, css_classes=['dim-label'])
        self.objects.set_placeholder(placeholder)
        menu_items = Gio.Menu()
        for label, action in (('Rename…', 'rename-object'), ('Hide / Show', 'toggle-visibility'),
                              ('Lock / Unlock', 'toggle-lock'), ('Collapse / Expand Group', 'toggle-group'),
                              ('Duplicate', 'duplicate'), ('Delete', 'delete'), ('Group', 'group'),
                              ('Ungroup', 'ungroup'), ('Bring Forward', 'forward'),
                              ('Send Backward', 'backward'), ('Layer Options…', 'layer-options'),
                              ('Move Selection to Current Layer', 'move-to-layer'),
                              ('Delete Layer', 'delete-layer')):
            menu_items.append(label, f'design.{action}')
        self.object_context_items = menu_items
        click = Gtk.GestureClick(button=3)
        click.connect('pressed', self.open_object_context)
        self.objects.add_controller(click)
        obj_keys = Gtk.EventControllerKey()
        obj_keys.connect('key-pressed', self.objects_key)
        self.objects.add_controller(obj_keys)
        self.objects.connect('selected-rows-changed', self.select_shape)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroller.set_child(self.objects)
        scroller.set_min_content_height(72)
        panel.append(scroller)
        return panel

    # Override fields as Layer Options shows them, in LAYER_OVERRIDES' order.
    LAYER_OVERRIDE_LABELS = {'force': 'Force', 'speed': 'Speed', 'depth': 'Blade depth', 'passes': 'Passes'}
    LAYER_HOLDERS = (None, 1, 2)

    def destroy_windows(self):
        """Destroy windows opened beside the main window so GTK releases them."""
        if getattr(self, "_notice_timer_id", None) is not None:
            GLib.source_remove(self._notice_timer_id)
            self._notice_timer_id = None
        if getattr(self, "_split_save_id", None) is not None:
            GLib.source_remove(self._split_save_id)
            self._split_save_id = None
            self._persist_ui(properties_ratio=self._pending_split_ratio, sidebar_split_user=True)
        self.layer_details.destroy()

    def layer_options_window(self):
        """Illustrator's Layer Options for the current layer, in a window of its
        own: its name, the material it cuts with, tool holder, cut on/off, lock
        and overrides. A double-click on a layer opens it, as does the menu."""
        self.current_layer = None
        self.layer_marks = {}
        window = self.layer_details = Gtk.Window(title='Layer Options', hide_on_close=True, resizable=False)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                          margin_start=14, margin_end=14, margin_top=12, margin_bottom=12)
        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.layer_name = Gtk.Entry(hexpand=True, tooltip_text='Layer name')
        self.layer_name.update_property([Gtk.AccessibleProperty.LABEL], ['Layer name'])
        self.layer_name.connect('activate', lambda entry: self.edit_layer(name=entry.get_text()))
        name_focus = Gtk.EventControllerFocus()
        name_focus.connect('leave', lambda *_: self.edit_layer(name=self.layer_name.get_text()))
        self.layer_name.add_controller(name_focus)
        grid.attach(Gtk.Label(label='Name', xalign=0), 0, 0, 1, 1)
        grid.attach(self.layer_name, 1, 0, 1, 1)
        self.layer_colors = tuple(value for _label, value in editor_model.LAYER_COLORS)
        self.layer_color_names = Gtk.StringList.new([label for label, _value in editor_model.LAYER_COLORS])
        self.layer_color = Gtk.DropDown(model=self.layer_color_names, hexpand=True,
                                        tooltip_text="Color of the layer's rows and its selected objects")
        self.layer_color.update_property([Gtk.AccessibleProperty.LABEL], ['Layer color'])
        self.layer_color.connect('notify::selected', lambda drop, _p: self.edit_layer(
            color=self.layer_colors[drop.get_selected()]))
        self.layer_color_swatch = Gtk.DrawingArea(content_width=16, content_height=16, valign=Gtk.Align.CENTER)
        self.layer_color_swatch.set_draw_func(lambda _area, cr, _w, _h: (
            cr.set_source_rgb(*(int(self.layer_colors[self.layer_color.get_selected()][i:i + 2], 16) / 255
                                for i in (1, 3, 5))), cr.paint()))
        color_row = Gtk.Box(spacing=6)
        color_row.append(self.layer_color_swatch)
        color_row.append(self.layer_color)
        grid.attach(Gtk.Label(label='Color', xalign=0), 0, 1, 1, 1)
        grid.attach(color_row, 1, 1, 1, 1)
        self.picking_layer_option = False
        self.layer_materials = ('',)
        self.layer_material_names = Gtk.StringList.new(['Current Send settings'])
        self.layer_material = Gtk.DropDown(model=self.layer_material_names, hexpand=True)
        self.layer_material.set_tooltip_text('The material this layer cuts with')
        self.layer_material.update_property([Gtk.AccessibleProperty.LABEL], ['Layer material'])
        self.layer_material.connect('notify::selected', lambda drop, _p: self.pick_layer_option(
            'material', self.layer_materials, drop.get_selected()))
        grid.attach(Gtk.Label(label='Material', xalign=0), 0, 2, 1, 1)
        grid.attach(self.layer_material, 1, 2, 1, 1)
        self.layer_holders = (None, 1, 2) if self.cutter.two_tools else (None, 1)
        self.layer_holder = Gtk.DropDown.new_from_strings(
            ('From material', '1', '2') if self.cutter.two_tools else ('From material', '1'))
        self.layer_holder.set_hexpand(True)
        self.layer_holder.update_property([Gtk.AccessibleProperty.LABEL], ['Layer tool holder'])
        self.layer_holder.connect('notify::selected', lambda drop, _p: self.pick_layer_option(
            'holder', self.layer_holders, drop.get_selected()))
        grid.attach(Gtk.Label(label='Tool Holder', xalign=0), 0, 3, 1, 1)
        grid.attach(self.layer_holder, 1, 3, 1, 1)
        details.append(grid)
        self.layer_cut = Gtk.CheckButton(label='Cut this layer')
        self.layer_cut.connect('toggled', lambda check: self.edit_layer(cut=check.get_active()))
        details.append(self.layer_cut)
        self.layer_cut_edge = Gtk.CheckButton(label='Cut Edge', tooltip_text=LAYER_HELP['cut_edge'])
        self.layer_cut_edge.connect('toggled', lambda check: self.edit_layer(cut_edge=check.get_active()))
        details.append(self.layer_cut_edge)
        self.layer_pause = Gtk.CheckButton(label='Pause after cutting', tooltip_text=LAYER_HELP['pause_after'])
        self.layer_pause.connect('toggled', lambda check: self.edit_layer(pause_after=check.get_active()))
        details.append(self.layer_pause)
        self.layer_overrides = {}
        for field, label in self.LAYER_OVERRIDE_LABELS.items():
            low, high = editor_model.LAYER_OVERRIDES[field]
            row = Gtk.Box(spacing=6)
            use = Gtk.CheckButton(label=label, hexpand=True,
                                  tooltip_text=f"Override material {label.lower()} for this layer.")
            value = Gtk.SpinButton.new_with_range(low, high, 1)
            value.set_numeric(True)
            value.update_property([Gtk.AccessibleProperty.LABEL], [f'Layer {label.lower()}'])
            use.connect('toggled', lambda *_: self.edit_layer(overrides=self.layer_override_values()))
            value.connect('value-changed', lambda *_: self.edit_layer(overrides=self.layer_override_values()))
            row.append(use)
            row.append(value)
            details.append(row)
            self.layer_overrides[field] = (use, value)
        self.layer_lock = Gtk.CheckButton(label='Lock this layer')
        self.layer_lock.connect('toggled', lambda check: self.edit_layer(locked=check.get_active()))
        details.append(self.layer_lock)
        actions_row = Gtk.Box(spacing=4)
        for label, tip, step in (('Up', 'Cut this layer earlier', -1), ('Down', 'Cut this layer later', 1)):
            self.button(actions_row, label, lambda *_, s=step: self.change_layers(
                lambda p: editor_model.move_layer(p, self.current_layer, s))).set_tooltip_text(tip)
        actions_row.append(Gtk.Box(hexpand=True))
        remove = self.button(actions_row, 'Delete Layer', lambda *_: self.delete_layer())
        remove.add_css_class('destructive-action')
        remove.set_tooltip_text('Delete layer and its objects.')
        details.append(actions_row)
        self.button(details, 'Close', lambda *_: window.set_visible(False))
        protect_settings_wheel(details)
        window.set_child(details)

    def new_layer(self, project):
        project, self.current_layer = editor_model.add_layer(project)
        return project

    def change_layers(self, change):
        """Apply a layer edit as one undoable step, or say why it was refused."""
        try:
            project = change(self.project)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            self.load_layer_options()
            return
        old = self.project
        self.history.commit(project)
        self.refresh_objects(editor_model.kept_selection(old, project, self.selected_indices()))

    def edit_layer(self, **changes):
        if self.current_layer is None or self.loading:
            return
        if 'name' in changes:
            changes['name'] = changes['name'].strip()
            if changes['name'] == self.current_layer:
                return
        old = self.current_layer

        def change(project):
            project = editor_model.update_layer(project, old, **changes)
            self.current_layer = changes.get('name', old)
            return project
        self.change_layers(change)

    def layer_override_values(self):
        return tuple((field, int(value.get_value())) for field, (use, value) in self.layer_overrides.items()
                     if use.get_active())

    def move_selection_to_layer(self):
        indices = self.selected_indices()
        if self.current_layer is None or not indices:
            self.show_message('Select objects and a layer first.', level='warning')
            return
        if self.refuse_locked(indices):
            return
        if refusal := editor_model.layer_refusal(self.project, self.current_layer):
            self.show_message(refusal, level='warning')
            return
        self.change_layers(lambda p: editor_model.move_to_layer(p, indices, self.current_layer))

    def open_layer_options(self, name=None):
        if name is not None:
            self.set_current_layer(name)
        if self.current_layer is None:
            self.show_message('Choose a layer first.', level='warning')
            return
        self.load_layer_options()
        root = self.objects.get_root()
        if isinstance(root, Gtk.Window):
            self.layer_details.set_transient_for(root)
        self.layer_details.present()

    def set_current_layer(self, name):
        """The layer new objects go on, marked in the panel as Illustrator marks it."""
        if name == self.current_layer:
            return
        self.current_layer = name
        for layer, mark in self.layer_marks.items():
            mark.set_opacity(1 if layer == name else 0)
        self.load_layer_options()

    def delete_layer(self):
        name = self.current_layer
        count = sum(editor_model.layer_of(self.project, shape) == name for shape in self.project.shapes)
        self.change_layers(lambda p: editor_model.remove_layer(p, name))
        if name not in {layer.name for layer in editor_model.layer_list(self.project)}:
            self.show_message(f"Deleted {name} and its {count} object{'s' if count != 1 else ''}. "
                              'Undo restores them.')

    def drop_on_layer(self, name, value):
        """Something dragged onto a layer's row: objects join that layer, and a
        dragged layer takes its place in the list (its cut order)."""
        if isinstance(value, str):
            names = [layer.name for layer in editor_model.layer_list(self.project)]
            if value not in names or value == name:
                return False
            position = names.index(name)
            self.change_layers(lambda p: editor_model.place_layer(p, value, position))
            return True
        indices = self.selected_indices()
        if value not in indices:
            indices = (value,)
        if not 0 <= value < len(self.project.shapes) or self.refuse_locked(indices):
            return False
        self.drop_into_layer(indices, name, None)
        return True

    def drop_into_layer(self, indices, layer, spot):
        try:
            project, selected = editor_model.drop_objects(self.project, indices, layer, spot)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        self.history.commit(project)
        self.set_current_layer(layer)
        self.refresh_objects(selected)

    def pick_layer_option(self, field, choices, index):
        """Apply a choice from the material or tool holder drop-down."""
        if not 0 <= index < len(choices):
            return
        previous, self.picking_layer_option = self.picking_layer_option, True
        try:
            self.edit_layer(**{field: choices[index]})
        finally:
            self.picking_layer_option = previous

    def refresh_layer_materials(self):
        if self.picking_layer_option:
            return   # GTK crashes when a drop-down's list is replaced while it reports a choice
        names = sorted(presets.all_presets(self.cutter.name),
                       key=lambda name: (name != presets.STARTING_NAME, name.lower()))
        wanted_materials = ('', *names)
        if tuple(self.layer_materials[:len(wanted_materials)]) != wanted_materials or len(self.layer_materials) != len(wanted_materials):
            self.layer_materials = wanted_materials
            self.layer_material_names = Gtk.StringList.new(['Current Send settings', *names])
            self.layer_material.set_model(self.layer_material_names)
        wanted_holders = (None, 1, 2) if self.cutter.two_tools else (None, 1)
        if getattr(self, 'layer_holders', None) != wanted_holders:
            self.layer_holders = wanted_holders
            holder_labels = ('From material', '1', '2') if self.cutter.two_tools else ('From material', '1')
            self.layer_holder.set_model(Gtk.StringList.new(holder_labels))

    def load_layer_options(self):
        """Fill Layer Options from the current layer."""
        current = next((layer for layer in editor_model.layer_list(self.project) if layer.name == self.current_layer), None)
        if current is None:
            self.layer_details.set_visible(False)
            return
        previous, self.loading = self.loading, True
        try:
            self.refresh_layer_materials()
            self.layer_details.set_title(f'Layer Options: {current.name}')
            self.layer_name.set_text(current.name)
            color = editor_model.layer_color(current)
            if color not in self.layer_colors:   # from a file: show it as it is
                self.layer_colors += (color,)
                self.layer_color_names.append(f'Custom ({color})')
            self.layer_color.set_selected(self.layer_colors.index(color))
            self.layer_color_swatch.queue_draw()
            if current.material and current.material not in self.layer_materials:
                self.layer_materials += (current.material,)
                self.layer_material_names.append(f'{current.material} (not saved here)')
            self.layer_material.set_selected(self.layer_materials.index(current.material))
            if current.holder not in self.layer_holders:
                self.layer_holders += (current.holder,)
                self.layer_holder.get_model().append(f'{current.holder} (not on this cutter)')
            self.layer_holder.set_selected(self.layer_holders.index(current.holder))
            self.layer_cut.set_active(current.cut)
            self.layer_lock.set_active(current.locked)
            self.layer_cut_edge.set_active(current.cut_edge)
            self.layer_pause.set_active(current.pause_after)
            chosen = dict(current.overrides)
            for field, (use, value) in self.layer_overrides.items():
                use.set_active(field in chosen)
                value.set_sensitive(field in chosen)
                if field in chosen:
                    value.set_value(chosen[field])
        finally:
            self.loading = previous

    @staticmethod
    def spin(parent, label, low, high, value, step=0.1, digits=2):
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=label, xalign=0, hexpand=True, wrap=True))
        spin = Gtk.SpinButton.new_with_range(low, high, step)
        spin.set_value(value)
        spin.set_digits(digits)
        spin.set_numeric(True)
        spin.update_property([Gtk.AccessibleProperty.LABEL], [label])
        row.append(spin)
        parent.append(row)
        return spin

    @staticmethod
    def heading(parent, label, *, folds=True):
        """A collapsible section in a panel's column; a plain heading elsewhere."""
        if folds and isinstance(parent, PanelColumn):
            parent.section(label)
        else:
            parent.append(Gtk.Label(label=label, xalign=0, css_classes=['heading'], margin_top=4))

    def page_panel(self, inspector):
        self.page_options = inspector
        self.heading(inspector, 'Media Size')
        self.page_sizes = (*geometry.SHEETS, 'Custom')
        self.page = Gtk.DropDown.new_from_strings(self.page_sizes)
        inspector.append(self.page)
        self.orientation = Gtk.DropDown.new_from_strings(('Portrait', 'Landscape'))
        inspector.append(self.orientation)
        self.rotate_objects = Gtk.CheckButton(label='Rotate objects with page')
        self.rotate_objects.set_tooltip_text(DESIGN_HELP['rotate_objects'])
        inspector.append(self.rotate_objects)
        self.page_width = self.spin(inspector, 'Width (mm)', 1, 1000, self.project.width)
        self.page_height = self.spin(inspector, 'Height (mm)', 1, 1000, self.project.height)
        self.page.connect('notify::selected', self.change_page)
        self.orientation.connect('notify::selected', self.change_orientation)
        self.rotate_objects.connect('toggled', self.change_rotate_objects)
        for spin in (self.page_width, self.page_height):
            spin.connect('value-changed', self.change_custom_page)
        self.heading(inspector, 'Cutting Mat')
        self.mat = Gtk.DropDown.new_from_strings(list(graphtec.MAT_OPTIONS.values()))
        self.mat.connect('notify::selected', self.change_mat)
        inspector.append(self.mat)
        self.reveal_mat = self.spin(inspector, 'Reveal cutting mat (%)', 0, 100, 0, step=5, digits=0)
        self.reveal_mat.set_tooltip_text("Fade page to show cutting mat grid.")
        self.reveal_mat.connect('value-changed', lambda *_: self.canvas.queue_draw())
        self.heading(inspector, 'Registration Marks')
        self.register = Gtk.CheckButton(label='Add registration marks')
        self.register.connect('toggled', self.change_registration)
        inspector.append(self.register)
        inspector.end_section()
        inspector, self.page_advanced = disclosure(inspector)
        self.heading(inspector, 'Mark Geometry')
        self.mark_pattern = Gtk.DropDown.new_from_strings(('Type 1 (3 marks)', '4 marks'))
        self.mark_pattern.update_property([Gtk.AccessibleProperty.LABEL], ['Pattern'])
        self.mark_pattern.connect('notify::selected', self.change_registration)
        pattern_row = Gtk.Box(spacing=6)
        pattern_row.append(Gtk.Label(label='Pattern', xalign=0, hexpand=True))
        pattern_row.append(self.mark_pattern)
        inspector.append(pattern_row)
        self.mark_inset = self.spin(inspector, 'Inset (mm)', regmarks.INSET.low, regmarks.INSET.high, 10)
        self.separate_insets = Gtk.CheckButton(label='Separate insets')
        self.separate_insets.set_tooltip_text(CONTROL_HELP['separate_insets'])
        self.separate_insets.connect('toggled', self.change_registration)
        inspector.append(self.separate_insets)
        self.side_insets = tuple(self.spin(inspector, f'{side.title()} (mm)', regmarks.INSET.low, regmarks.INSET.high, 10)
                                 for side in regmarks.INSET_SIDES)
        self.mark_length = self.spin(inspector, 'Length (mm)', regmarks.MIN_LENGTH_MM,
                                     regmarks.MAX_LENGTH_MM, 20, step=0.1, digits=4)
        self.mark_thickness = self.spin(inspector, 'Thickness (mm)', regmarks.MIN_THICKNESS_MM,
                                        regmarks.MAX_THICKNESS_MM, 1, step=0.05)
        for spin in (self.mark_inset, self.mark_length, self.mark_thickness, *self.side_insets):
            spin.connect('value-changed', self.change_registration)
        self.mark_shape = gtk_regmarks.MarkShape(self, inspector)

    def grid_panel(self, inspector):
        self.grid_options = inspector
        self.heading(inspector, 'Grid and Snapping')
        state = self._ui_state
        self.show_grid = self.view_toggle(inspector, 'Show Paper Grid', state['grid'], 'grid')
        self.grid_spacing = self.spin(inspector, 'Spacing (mm)', 0.5, 100, 5, step=0.5)
        self.grid_spacing.connect('value-changed', lambda *_: self.canvas.queue_draw())
        self.grid_divisions = self.spin(inspector, 'Divisions', 1, 10, 1, step=1, digits=0)
        self.grid_divisions.connect('value-changed', lambda *_: self.canvas.queue_draw())
        style_row = Gtk.Box(spacing=6)
        style_row.append(Gtk.Label(label='Grid style', xalign=0, hexpand=True))
        self.grid_style = Gtk.DropDown.new_from_strings(list(design_tools.GRID_STYLES.values()))
        self.grid_style.update_property([Gtk.AccessibleProperty.LABEL], ['Grid style'])
        self.grid_style.connect('notify::selected', lambda *_: self.canvas.queue_draw())
        style_row.append(self.grid_style)
        inspector.append(style_row)
        color_row = Gtk.Box(spacing=6)
        color_row.append(Gtk.Label(label='Grid color', xalign=0, hexpand=True))
        self.grid_color = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
        grid_rgba = Gdk.RGBA()
        grid_rgba.parse('#dce1e5')
        self.grid_color.set_rgba(grid_rgba)
        self.grid_color.connect('notify::rgba', lambda *_: self.canvas.queue_draw())
        color_row.append(self.grid_color)
        inspector.append(color_row)
        # Spacing matters while the grid shows or snapping uses it; style and
        # color only while it shows.
        def show_grid_settings(*_args):
            shown, snapping = self.show_grid.get_active(), self.snap.get_active()
            for row in (self.grid_spacing.get_parent(), self.grid_divisions.get_parent()):
                row.set_visible(shown or snapping)
            for row in (style_row, color_row):
                row.set_visible(shown)

        self.snap = self.view_toggle(inspector, 'Snap to Grid', state['snap'], 'snap')
        self.smart_snap = self.view_toggle(inspector, 'Enable Smart Snapping', state['smart_snap'], 'smart_snap')
        self.smart_snap.set_tooltip_text('Snap moving shapes to nearby edges and centers.')
        self.show_grid.connect('toggled', show_grid_settings)
        self.snap.connect('toggled', show_grid_settings)
        show_grid_settings()

        self.heading(inspector, 'Guides and Overlays')
        self.show_rulers = self.view_toggle(inspector, 'Show Rulers', state['rulers'], 'rulers')
        self.show_rulers.set_tooltip_text('Show rulers (drag from ruler to add guide; drag back to remove).')
        self.show_guides = self.view_toggle(inspector, 'Show Guides', state['guides'], 'guides')
        self.show_mat = self.view_toggle(inspector, 'Show Cutting Mat', state['mat'], 'mat')
        self.show_mat_grid = self.view_toggle(inspector, 'Show Mat Grid', state['mat_grid'], 'mat_grid')
        self.show_cut_border = self.view_toggle(inspector, 'Show Cut Border', state['cut_border'], 'cut_border')
        self.print_border = self.view_toggle(inspector, 'Show Print Border', state['print_border'], 'print_border')
        self.print_margin = self.spin(inspector, 'Print margin (mm)', 0, 25, 5, step=0.5)
        self.print_margin.set_tooltip_text('Printer margin (mm).')
        self.print_margin.connect('value-changed', lambda *_: self.canvas.queue_draw())
        self.crosshairs = self.view_toggle(inspector, 'Crosshairs', False)
        self.crosshairs.set_tooltip_text('Lines through the pointer across the whole page.')

    def modify_panel(self, inspector):
        hint = Gtk.Label(label=design_tools.PATH_OPERATION_HINT, xalign=0, wrap=True,
                         css_classes=['dim-label', 'caption'])
        inspector.append(hint)
        self.modify_buttons = {}
        labels = (*editor_model.PATH_OPERATIONS, 'Detach Lines')
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for index, name in enumerate(labels):
            btn = Gtk.Button(child=Gtk.Label(label=name, wrap=True, justify=Gtk.Justification.CENTER))
            btn.connect('clicked', lambda _b, op=name: self.modify_shapes(op))
            grid.attach(btn, index % 2, index // 2, 1, 1)
            self.modify_buttons[name] = btn
        inspector.append(grid)
        inspector.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        self.button(inspector, 'Convert to Path', lambda *_: self.convert_selection(False))
        self.button(inspector, 'Simplify', lambda *_: self.convert_selection(True))

    def offset_panel(self, inspector):
        hint = Gtk.Label(label='Positive expands; negative insets.',
                         xalign=0, wrap=True, css_classes=['dim-label', 'caption'])
        inspector.append(hint)
        amount = self.spin(inspector, 'Distance (mm)', -20, 20, 1)
        corners_row = Gtk.Box(spacing=6)
        corners_row.append(Gtk.Label(label='Corners', xalign=0, hexpand=True))
        corners = Gtk.DropDown.new_from_strings(['Corner', 'Round'])
        corners.update_property([Gtk.AccessibleProperty.LABEL], ['Corners'])
        corners_row.append(corners)
        inspector.append(corners_row)
        self.offset_fields = (amount, corners)
        self.offset_preview = self.preview_check(inspector, (amount, corners))
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.offset_apply_button = self.button(buttons, 'Apply Offset', lambda *_: self.apply_offset(internal=False))
        self.offset_apply_button.add_css_class('suggested-action')
        self.offset_internal_button = self.button(buttons, 'Internal Offset', lambda *_: self.apply_offset(internal=True))
        inspector.append(buttons)

    def warp_panel(self, inspector):
        inspector.append(Gtk.Label(label=design_tools.WARP_HINT, xalign=0, wrap=True,
                                   css_classes=['dim-label', 'caption']))
        style = Gtk.Box(spacing=6)
        style.append(Gtk.Label(label='Style', xalign=0, hexpand=True))
        self.warp_style = Gtk.DropDown.new_from_strings(list(warp.STYLES.values()))
        self.warp_style.update_property([Gtk.AccessibleProperty.LABEL], ['Style'])
        style.append(self.warp_style)
        inspector.append(style)
        self.warp_amount = self.spin(inspector, 'Amount (%)', -100, 100, warp.DEFAULT_AMOUNT, step=5, digits=0)
        slider = Gtk.Scale(adjustment=self.warp_amount.get_adjustment(), draw_value=False)
        slider.update_property([Gtk.AccessibleProperty.LABEL], ['Amount (%)'])
        inspector.append(slider)
        self.warp_button = self.button(inspector, 'Apply Warp', lambda *_: self.apply_warp())
        self.warp_button.add_css_class('suggested-action')
        self.warp_preview = self.preview_check(inspector, (self.warp_style, self.warp_amount))

    def apply_warp(self):
        function, args, kwargs = self.operation_call('warp')
        self.hold_preview()
        self.apply_transform(function, *args, **kwargs)

    def apply_offset(self, *, internal=False):
        if not self.selected_indices():
            return
        call = self.operation_call('offset')
        if call is None:
            return
        function, args, kwargs = call
        self.hold_preview()
        try:
            shapes, made = function(self.project.shapes, self.selected_indices(), *args,
                                    internal=internal, **kwargs)
        except ValueError as error:
            self.show_message(str(error), level='warning')
        else:
            self.commit(shapes, made)

    def text_panel(self, inspector):
        self.text_panel_families = ()
        try:
            families = design_text.installed_families()
        except ValueError:
            families = ()
        self.text_panel_families = families
        self.text_font = Gtk.DropDown.new_from_strings(families) if families else Gtk.DropDown()
        self.text_font.set_enable_search(True)
        self.text_font.update_property([Gtk.AccessibleProperty.LABEL], ['Font'])
        if 'DejaVu Sans' in families:
            self.text_font.set_selected(families.index('DejaVu Sans'))
        self.text_font.connect('notify::selected', self.apply_text_panel_style)
        inspector.append(self.text_font)
        style_row = Gtk.Box(spacing=6)
        self.text_bold = Gtk.ToggleButton(label='B', tooltip_text='Bold')
        self.text_bold.update_property([Gtk.AccessibleProperty.LABEL], ['Bold'])
        self.text_italic = Gtk.ToggleButton(label='I', tooltip_text='Italic')
        self.text_italic.update_property([Gtk.AccessibleProperty.LABEL], ['Italic'])
        self.text_underline = Gtk.ToggleButton(label='U', tooltip_text='Underline')
        self.text_underline.update_property([Gtk.AccessibleProperty.LABEL], ['Underline'])
        self.text_align = Gtk.DropDown.new_from_strings(['Left', 'Center', 'Right'])
        self.text_align.set_hexpand(True)
        self.text_align.update_property([Gtk.AccessibleProperty.LABEL], ['Alignment'])
        self.text_bold.connect('toggled', self.apply_text_panel_style)
        self.text_italic.connect('toggled', self.apply_text_panel_style)
        self.text_underline.connect('toggled', self.apply_text_panel_style)
        self.text_align.connect('notify::selected', self.apply_text_panel_style)
        for widget in (self.text_bold, self.text_italic, self.text_underline, self.text_align):
            style_row.append(widget)
        inspector.append(style_row)
        self.text_size = self.spin(inspector, 'Size (pt)', 3, 283, 28.3, step=1, digits=1)
        self.text_char_spacing = self.spin(inspector, 'Character spacing (%)', 10, 500, 100, step=5, digits=0)
        self.text_line_spacing = self.spin(inspector, 'Line spacing (%)', 10, 500, 100, step=5, digits=0)
        self.text_wrap = self.spin(inspector, 'Box width (mm)', 0, 1000, 0, step=5, digits=1)
        for spin in (self.text_size, self.text_char_spacing, self.text_line_spacing, self.text_wrap):
            spin.connect('value-changed', self.apply_text_panel_style)
        self.button(inspector, 'Edit Text…', lambda *_: self.text_dialog())

    def apply_text_panel_style(self, *_args):
        if self.loading or not self.text_panel_families:
            return
        index, spec = self.context_text_spec()
        if spec is None:
            return
        if self.refuse_locked((index,)):
            self.select_shape()
            return
        family_index = self.text_font.get_selected()
        if family_index >= len(self.text_panel_families):
            return
        updated = text_runs.restyled(spec, replace(
            text_runs.shown(spec),
            family=self.text_panel_families[family_index],
            size_mm=round(self.text_size.get_value() / POINTS_PER_MM, 3),
            bold=self.text_bold.get_active(),
            italic=self.text_italic.get_active(),
            underline=self.text_underline.get_active(),
            align=editor_model.TEXT_ALIGNMENTS[self.text_align.get_selected()],
            char_spacing=self.text_char_spacing.get_value(),
            line_spacing=self.text_line_spacing.get_value(),
            wrap_mm=self.text_wrap.get_value(),
        ))
        try:
            shapes, selection = design_text.edit(self.project, updated, index)
        except ValueError as error:
            self.show_message(str(error), level='warning')
        else:
            self.commit(shapes, selection)

    def view_toggle(self, parent, label, active=False, state_key=None):
        toggle = Gtk.CheckButton(label=label, active=active)

        def changed(widget):
            if state_key:
                self._persist_ui(**{state_key: bool(widget.get_active())})
            self.canvas.queue_draw()

        toggle.connect('toggled', changed)
        parent.append(toggle)
        return toggle

    def transform_panel(self, inspector):
        inspector.set_spacing(8)
        self.fields = {}

        def _make_spin(field, label, *, rotation=False):
            limit = 360 if rotation else 1000
            spin = Gtk.SpinButton.new_with_range(-limit, limit, 1 if rotation else 0.1)
            spin.set_digits(3)
            spin.set_numeric(True)
            spin.set_width_chars(7)
            spin.set_hexpand(True)
            spin.update_property([Gtk.AccessibleProperty.LABEL], [label])
            spin.set_tooltip_text(label)
            spin.connect('value-changed', self.change_field, field)
            self.fields[field] = spin
            return spin

        def _pair_section(title, specs):
            inspector.section(title)
            row = Gtk.Grid(column_spacing=8, row_spacing=6, css_classes=['scc-transform-grid'])
            for col_idx, (field, short, label) in enumerate(specs):
                cell = Gtk.Box(spacing=6, hexpand=True)
                cell.append(Gtk.Label(label=short, css_classes=['dim-label']))
                cell.append(_make_spin(field, label))
                row.attach(cell, col_idx, 0, 1, 1)
            inspector.append(row)

        _pair_section('Position', (('x', 'X', 'X (mm)'), ('y', 'Y', 'Y (mm)')))
        _pair_section('Dimensions', (('width', 'W', 'Width (mm)'), ('height', 'H', 'Height (mm)')))

        lock_row = Gtk.Box(spacing=8, margin_top=2, margin_bottom=2)
        lock_row.append(Gtk.Label(label='Lock aspect ratio', xalign=0, hexpand=True))
        self.lock_aspect = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.lock_aspect.update_property([Gtk.AccessibleProperty.LABEL], ['Lock aspect ratio'])
        self.lock_aspect.set_tooltip_text('Lock aspect ratio')
        self.lock_aspect.connect('notify::active', lambda sw, *_: self.context_lock_aspect.set_active(sw.get_active())
                                 if hasattr(self, 'context_lock_aspect') and self.context_lock_aspect.get_active() != sw.get_active() else None)
        lock_row.append(self.lock_aspect)
        inspector.append(lock_row)
        inspector.end_section()

        rot_ref = Gtk.Box(spacing=12, margin_top=4, margin_bottom=2)
        rot_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        rot_col.append(Gtk.Label(label='Rotation', xalign=0, css_classes=['dim-label', 'caption']))
        rot_col.append(_make_spin('rotation', 'Rotation (degrees)', rotation=True))
        row = Gtk.Box(spacing=4, margin_top=2)
        rot_col.append(row)
        self.transform_buttons = {
            action: self.icon_button(row, icon, lambda _button, command=action: self.transform_objects(command))
            for action, icon in TRANSFORM_ICONS.items()
        }
        for widget in self.transform_buttons.values():
            widget.set_size_request(32, 32)
        rot_ref.append(rot_col)

        ref_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        ref_col.append(Gtk.Label(label='Reference point', xalign=0, css_classes=['dim-label', 'caption']))
        self.origin_grid = self.build_origin_grid()
        self.origin_grid.set_tooltip_text('Reference point for X, Y, typed sizes, and rotation.')
        ref_col.append(self.origin_grid)
        rot_ref.append(ref_col)
        inspector.append(rot_ref)

        advanced, _ = disclosure(inspector, 'Advanced transformation')
        self.flips = {}
        for field, label in (('flip_x', 'Flip local X'), ('flip_y', 'Flip local Y'),
                             ('visible', 'Visible')):
            toggle = Gtk.CheckButton(label=label)
            toggle.connect('toggled', self.change_toggle, field)
            advanced.append(toggle)
            self.flips[field] = toggle
        self.fields['radius'] = self.spin(advanced, 'Corner radius (mm)', 0, 1000, 0, digits=3)
        self.fields['radius'].connect('value-changed', self.change_field, 'radius')
        column = PanelColumn('Advanced transformation')
        advanced.append(column)
        self.build_advanced_transform(column)

    def align_panel(self, inspector):
        self.alignment_buttons = {}
        for icons in ALIGNMENT_ROWS:
            row = Gtk.Box(spacing=4)
            inspector.append(row)
            for icon in icons:
                btn = self.icon_button(row, icon, lambda _button, option=icon.name: self.align_objects(option))
                btn.set_size_request(32, 32)
                self.alignment_buttons[icon.name] = btn
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label='Align To', xalign=0, hexpand=True))
        self.align_to_choice = Gtk.DropDown.new_from_strings(editor_model.ALIGN_TO)
        self.align_to_choice.update_property([Gtk.AccessibleProperty.LABEL], ['Align To'])
        self._align_to_handler = self.align_to_choice.connect(
            'notify::selected', lambda drop, _p: self.set_align_to(editor_model.ALIGN_TO[drop.get_selected()]))
        row.append(self.align_to_choice)
        inspector.append(row)


    def build_advanced_transform(self, advanced):
        """Studio's Transform panel beyond position and size, as in Qt's
        Advanced Transform: Move By, Rotate By, Scale, and Shear."""
        buttons = {}

        def row(*widgets):
            box = Gtk.Box(spacing=4, homogeneous=False)
            for widget in widgets:
                box.append(widget)
            advanced.append(box)

        def action(label, operation, *values):
            button = Gtk.Button(label=label, hexpand=True)
            button.connect('clicked', lambda *_: self.apply_transform(
                operation, *(value() if callable(value) else value for value in values)))
            buttons[label] = button
            return button

        def number(label, low, high, value, step, digits):
            spin = Gtk.SpinButton.new_with_range(low, high, step)
            spin.set_value(value)
            spin.set_digits(digits)
            spin.set_numeric(True)
            spin.set_hexpand(True)
            # Narrow enough that two fit the 260 px panel.
            spin.set_width_chars(4)
            spin.update_property([Gtk.AccessibleProperty.LABEL], [label])
            spin.set_tooltip_text(label)
            return spin

        self.heading(advanced, 'Move')
        move_x = number('Move by X (mm)', -1000, 1000, 0, 1, 2)
        move_y = number('Move by Y (mm)', -1000, 1000, 0, 1, 2)
        row(move_x, move_y)
        row(action('Move By', transforms.move_by, move_x.get_value, move_y.get_value))

        self.heading(advanced, 'Rotate')
        center = lambda: self.rotation_center  # noqa: E731
        presets = [action(f'{angle:+g}°', transforms.rotate_by, angle, center) for angle in (-90, -45, 45, 90, 180)]
        row(*presets[:3])
        row(*presets[3:])
        rotate = number('Rotate By (°)', -360, 360, 0, 5, 2)
        row(rotate, action('Rotate By', transforms.rotate_by, rotate.get_value, center))
        self.center_check = Gtk.CheckButton(label='Center of rotation (O)')
        self.center_check.set_tooltip_text('Show draggable rotation pivot.')
        self.center_check.connect('toggled', lambda check: self.set_rotation_center(check.get_active()))
        advanced.append(self.center_check)

        self.heading(advanced, 'Scale')
        steps = [action(f'{percent}%', transforms.scale_by, percent) for percent in (50, 90, 110, 200)]
        row(*steps[:2])
        row(*steps[2:])
        scale = number('Scale (%)', 1, 1000, 100, 5, 1)
        row(scale, action('Scale', transforms.scale_by, scale.get_value))

        self.heading(advanced, 'Shear')
        shear_h = number('Horizontal shear (°)', -80, 80, 0, 1, 1)
        shear_v = number('Vertical shear (°)', -80, 80, 0, 1, 1)
        row(shear_h, shear_v)
        row(action('Shear', transforms.shear, shear_h.get_value, shear_v.get_value))
        self.advanced_transform = {'buttons': buttons, 'move_x': move_x, 'move_y': move_y, 'rotate': rotate,
                                   'scale': scale, 'shear_h': shear_h, 'shear_v': shear_v}

    def apply_transform(self, operation, *args, **kwargs):
        """One shared transforms operation on the selection, as one undo step."""
        selection = self.selected_indices()
        if self.refuse_locked(selection):
            return
        try:
            result = operation(self.project.shapes, selection, *args, **kwargs)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], tuple):
            shapes, made = result
            self.commit(shapes, made or selection)
        else:
            self.commit(result, selection)

    def build_origin_grid(self):
        overlay = Gtk.Overlay()
        overlay.set_size_request(60, 60)
        overlay.update_property([Gtk.AccessibleProperty.LABEL], ['Reference point'])
        frame = Gtk.DrawingArea(content_width=60, content_height=60)

        def _draw_outline(_area, cr, width, height):
            inset = 10.0
            cr.set_source_rgba(0.55, 0.58, 0.64, 0.55)
            cr.set_line_width(1.25)
            cr.rectangle(inset, inset, width - 2 * inset, height - 2 * inset)
            cr.stroke()

        frame.set_draw_func(_draw_outline)
        overlay.set_child(frame)
        grid = Gtk.Grid(column_spacing=2, row_spacing=2, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.origin_cells = {}
        self._active_origin = (0.5, 0.5)
        for row, vertical in enumerate(('Top', 'Middle', 'Bottom')):
            for column, horizontal in enumerate(('left', 'center', 'right')):
                key = (column / 2, row / 2)
                label = f'{vertical} {horizontal}'
                cell = Gtk.Button(tooltip_text=label, css_classes=['flat', 'scc-origin-cell'])
                cell.set_size_request(18, 18)
                cell.update_property([Gtk.AccessibleProperty.LABEL], [label])
                if key == self._active_origin:
                    cell.add_css_class('active')
                cell.connect('clicked', lambda _b, point=key: self.set_rotation_origin(*point))
                grid.attach(cell, column, row, 1, 1)
                self.origin_cells[key] = cell
        overlay.add_overlay(grid)
        return overlay

    def set_reference(self, index):
        """Choose the reference point (an index into REFERENCE_POINTS) without touching the rotation
        centre: the grid shows it, the fields show where it is, nothing moves."""
        self.reference = index
        self.mark_origin((index % 3) / 2, (index // 3) / 2)
        self.select_shape()

    def set_align_to(self, choice):
        """Align To: what Align and Space measure against while several objects are selected."""
        self.align_to = choice
        self.refresh_alignment()

    def set_rotation_center(self, on):
        if on:
            selection = self.selected_indices()
            if selection:
                box = editor_model.bounds(self.project.shapes[i] for i in selection)
                self.rotation_center = (box.x + box.w / 2, box.y + box.h / 2)
            else:
                self.rotation_center = (self.project.width / 2, self.project.height / 2)
        else:
            self.rotation_center = None
        self.canvas.queue_draw()

    def mark_origin(self, x, y):
        """Highlight (x, y), as fractions of the box, on the reference point grid."""
        self._active_origin = (x, y)
        if hasattr(self, 'origin_cells'):
            for point, cell in self.origin_cells.items():
                if point == self._active_origin:
                    cell.add_css_class('active')
                else:
                    cell.remove_css_class('active')

    def set_rotation_origin(self, x, y, popover=None):
        """Set both the rotation pivot and the X/Y reference point from the grid."""
        if popover is not None:
            popover.popdown()
        self.mark_origin(x, y)
        self.reference = round(y * 2) * 3 + round(x * 2)
        selection = self.selected_indices()
        if selection:
            self.rotation_center = editor_model.reference_point(self.project.shapes, selection, self.reference)
            self.canvas.queue_draw()
        self.select_shape()

    def build_design_menus(self, shortcuts):
        self.menu_actions = Gio.SimpleActionGroup()
        self.view.insert_action_group('design', self.menu_actions)
        self.command_keys = {}   # every key of every command, second keys too: design.<name> -> (key, ...)

        def command(menu, label, name, callback, shortcut=None, field=None, *, canvas=False):
            if field is None:
                action = Gio.SimpleAction.new(name, None)
            else:
                action = Gio.SimpleAction.new_stateful(name, None, GLib.Variant.new_boolean(field.get_active()))
                field.connect('toggled', lambda widget: action.set_state(GLib.Variant.new_boolean(widget.get_active())))
            action.connect('activate', lambda *_: callback())
            self.menu_actions.add_action(action)
            full_name = f'design.{name}'
            menu.append_item(menu_item(label, full_name, shortcut))
            self.command_keys[full_name] = tuple(shortcut.split('|')) if shortcut else ()
            if shortcut and not canvas:
                shortcuts.add_shortcut(Gtk.Shortcut.new(
                    Gtk.ShortcutTrigger.parse_string(shortcut), Gtk.NamedAction.new(full_name)))

        # The Craft apps' menu bar: File, Edit, Object, Type, Select, Effect,
        # Cutter (their Machine), View, Window, Help. Keys follow Silhouette
        # Studio where it has one, else Illustrator.
        files = Gio.Menu()
        for label, name, shortcut, callback in (
                ('New', 'new', '<Control>n', self.new_project),
                ('Open…', 'open', '<Control>o', self.open_file),
                ('Save', 'save', '<Control>s', self.save),
                ('Save As…', 'save-as', '<Control><Shift>s', self.save_as)):
            command(files, label, name, lambda handler=callback: handler(None), shortcut)
        # Studio's Open Recent, rebuilt whenever the list changes.
        self.recent_menu = Gio.Menu()
        files.insert_submenu(2, 'Open Recent', self.recent_menu)
        open_recent = Gio.SimpleAction.new('open-recent', GLib.VariantType.new('s'))
        open_recent.connect('activate', lambda _action, path: self.open_recent(Path(path.get_string())))
        self.menu_actions.add_action(open_recent)
        command(self.recent_menu, 'Clear Recent', 'clear-recent', self.clear_recent)
        command(files, 'Save Selection…', 'save-selection', self.save_selection)
        # Studio's Merge: artwork into the open design.
        command(files, 'Import…', 'import-artwork', lambda: self.import_vector(None), '<Control><Shift>o')
        command(files, 'Place Image…', 'place-sticker', self.place_sticker)
        command(files, 'Import PixScan Photo…', 'import-pixscan', self.import_pixscan)
        command(files, 'Library…', 'library', self.open_library)
        command(files, 'Page Setup…', 'page-options', self.open_page_setup, '<Control>F1')
        command(files, 'Export Print & Cut…', 'export-stickers', self.export_stickers)
        command(files, 'Tile Design…', 'tile-design', self.open_tiles)
        command(files, 'Export Studio3 File…', 'export-studio3', self.export_studio3)
        command(files, 'Close Design', 'close-design', self.close_shown_design, '<Control>w')

        edit = Gio.Menu()
        command(edit, 'Undo', 'undo', lambda: self.change_history(self.history.undo), '<Control>z', canvas=True)
        command(edit, 'Redo', 'redo', lambda: self.change_history(self.history.redo), '<Control><Shift>z|<Control>y',
                canvas=True)
        command(edit, 'Cut', 'cut', lambda: self.copy(cut=True), '<Control>x', canvas=True)
        command(edit, 'Copy', 'copy', self.copy, '<Control>c', canvas=True)
        command(edit, 'Paste', 'paste', self.paste, '<Control>v', canvas=True)
        command(edit, 'Paste in Front', 'paste-front', lambda: self.paste(in_front=True),
                '<Control>f|<Control><Shift>v', canvas=True)
        command(edit, 'Duplicate', 'duplicate', lambda: self.duplicate_shape(None), '<Control>d', canvas=True)
        command(edit, 'Delete', 'delete', lambda: self.delete_shape(None), 'Delete', canvas=True)
        command(edit, 'Command Palette…', 'command-palette', self.open_command_palette, '<Control><Alt>k')
        # Preferences belong to the whole window: Send's settings and Design's.
        if callable(getattr(self.parent, 'open_preferences', None)):
            command(edit, 'Preferences…', 'preferences', lambda: self.parent.open_preferences(), '<Control>k')

        objects = Gio.Menu()
        command(objects, 'Group', 'group', self.group_selected, '<Control>g', canvas=True)
        command(objects, 'Ungroup', 'ungroup', lambda: self.group_selected(release=True), '<Control><Shift>g',
                canvas=True)
        transform = Gio.Menu()
        objects.append_submenu('Transform', transform)
        for label, operation in (('Rotate 90° Counterclockwise', 'left'), ('Rotate 90° Clockwise', 'right'),
                                 ('Flip Horizontally', 'horizontal'), ('Flip Vertically', 'vertical')):
            command(transform, label, operation, lambda op=operation: self.transform_objects(op))
        command(transform, 'Transform…', 'transform-window', lambda: self.open_panel('transform'))
        arrange = Gio.Menu()
        objects.append_submenu('Arrange', arrange)
        command(arrange, 'Bring to Front', 'front', lambda: self.arrange('front'), '<Control><Shift>bracketright', canvas=True)
        command(arrange, 'Bring Forward', 'forward', lambda: self.reorder(1), '<Control>bracketright', canvas=True)
        command(arrange, 'Send Backward', 'backward', lambda: self.reorder(-1), '<Control>bracketleft', canvas=True)
        command(arrange, 'Send to Back', 'back', lambda: self.arrange('back'), '<Control><Shift>bracketleft', canvas=True)
        align = Gio.Menu()
        objects.append_submenu('Align', align)
        for index, label in enumerate(ALIGNMENTS):
            command(align, label, f'align-{index}', lambda option=label: self.align_objects(option))
        command(align, editor_model.CENTER_ON_PAGE, 'center-on-page', self.center_on_page)
        align_to = Gio.Menu()
        align.append_section(None, align_to)
        for choice in editor_model.ALIGN_TO:
            name = f'align-to-{choice.lower()}'
            action = Gio.SimpleAction.new_stateful(name, None, GLib.Variant.new_boolean(choice == self.align_to))
            action.connect('activate', lambda *_, picked=choice: self.set_align_to(picked))
            self.menu_actions.add_action(action)
            align_to.append_item(menu_item(f'Align to {choice}', f'design.{name}'))
        # Studio's Modify: the weld family; compound paths, Simplify and
        # Convert to Path sit beside it in the Object menu.
        modify = Gio.Menu()
        objects.append_submenu('Modify', modify)
        for operation in (*editor_model.PATH_OPERATIONS, 'Detach Lines'):
            command(modify if operation in editor_model.MODIFY_OPERATIONS else objects, operation,
                    operation.lower().replace(' ', '-'), lambda name=operation: self.modify_shapes(name),
                    '<Control><Shift>w' if operation == 'Weld' else None)
        command(modify, 'Path Operations…', 'path-operations', lambda: self.open_panel('modify'))
        command(objects, 'Simplify', 'simplify', lambda: self.convert_selection(True), '<Control>j')
        command(objects, 'Convert to Path', 'convert', self.convert_selection)
        command(objects, 'Replicate…', 'object-replicate', lambda: self.open_panel('replicate'))
        command(objects, 'Nest…', 'object-nest', lambda: self.open_panel('nesting'))
        basic = Gio.Menu()
        for name in design_tools.BASIC_SHAPES:
            command(basic, name, 'shape-' + name.lower().replace(' ', '-'), lambda name=name: self.commit(
                self.project.shapes + (design_tools.basic_shape(name, self.project.width, self.project.height),),
                (len(self.project.shapes),)))
        command(objects, 'Add Shape', 'add-shape', lambda: self.add_shape(None))
        objects.append_submenu('Basic Shapes', basic)
        command(objects, 'Rename…', 'rename-object', self.rename_object)
        command(objects, 'Lock / Unlock', 'toggle-lock', self.toggle_lock)
        for name, cb in (('toggle-visibility', self.toggle_selected_visibility),
                         ('toggle-group', self.toggle_selected_group),
                         ('layer-options', self.open_layer_options),
                         ('move-to-layer', self.move_selection_to_layer),
                         ('delete-layer', self.delete_layer)):
            extra_action = Gio.SimpleAction.new(name, None)
            extra_action.connect('activate', lambda *_args, fn=cb: fn())
            self.menu_actions.add_action(extra_action)
        holders = Gio.Menu()
        objects.append_submenu('Tool Holder', holders)
        for label, slot in (('Use Current Settings', None), ('Tool Holder 1', 1), ('Tool Holder 2', 2)):
            command(holders, label, f'holder-{slot}', lambda holder=slot: self.change_properties(holder=holder))
        self.menu_actions.lookup_action('holder-2').set_enabled(self.cutter.two_tools)
        for index, label in enumerate(path_edit.POINT_ACTIONS):
            name = f'point-action-{index}'
            self.point_menu_items.append(label, f'design.{name}')
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda *_args, option=label: self.point_action(option))
            self.menu_actions.add_action(action)

        type_menu = Gio.Menu()
        command(type_menu, 'Add or Edit Text…', 'text', self.text_dialog)
        command(type_menu, 'Text to Path…', 'text-to-path', self.text_to_path_dialog)
        command(type_menu, 'Release Path', 'release-path', self.release_text_path)

        select = Gio.Menu()
        command(select, 'Select All', 'select-all', lambda: self.set_selection(
            i for i, shape in enumerate(self.project.shapes) if editor_model.selectable(self.project, shape)),
            '<Control>a', canvas=True)
        command(select, 'Deselect', 'deselect', lambda: self.set_selection(()), '<Control><Shift>a', canvas=True)
        same = Gio.Menu()
        select.append_submenu('Select Same', same)
        for label, field in (('Line Color', 'stroke'), ('Fill Color', 'fill')):
            command(same, label, f'select-{field}', lambda channel=field: self.select_color(channel))

        effect = Gio.Menu()
        command(effect, 'Offset…', 'offset', self.offset_selection)
        command(effect, 'Warp…', 'warp', lambda: self.open_panel('warp'))
        command(effect, 'Rhinestones…', 'rhinestone', lambda: self.open_panel('rhinestone'))
        command(effect, 'Emboss…', 'emboss', lambda: self.open_panel('emboss'))
        command(effect, 'Trace…', 'trace-window', lambda: self.open_panel('trace'))
        command(effect, 'Trace and Bleed…', 'trace-sticker', self.trace_sticker)
        command(effect, 'Image Effects', 'image-effects', lambda: self.open_panel('effects'))

        view = Gio.Menu()
        zoom = Gio.Menu()
        view.append_submenu('Zoom', zoom)
        command(zoom, 'Zoom In', 'zoom-in', lambda: self.canvas.zoom_by(1.25), '<Control>equal|<Control>plus')
        command(zoom, 'Zoom Out', 'zoom-out', lambda: self.canvas.zoom_by(0.8), '<Control>minus')
        command(zoom, 'Fit to Page', 'fit-page', self.canvas.fit_page, '<Control>0')
        command(zoom, 'Fit to Mat', 'fit-mat', self.canvas.fit_mat, '<Control><Alt>0')
        command(zoom, 'Fit to Selection', 'fit-selection', self.canvas.fit_selection, '<Control><Shift>0')
        command(zoom, 'Fit All', 'fit', lambda: self.fit(None))
        rotate = Gio.Menu()
        view.append_submenu('Rotate Page', rotate)
        command(rotate, 'Left', 'rotate-page-left', lambda: self.rotate_page(False))
        command(rotate, 'Right', 'rotate-page-right', lambda: self.rotate_page(True))
        units = Gio.Menu()
        view.append_submenu('Units', units)
        command(units, 'Millimeters (mm)', 'units-mm', lambda: self.set_unit('mm'))
        command(units, 'Inches (in)', 'units-in', lambda: self.set_unit('in'))
        # Qt's View menu: a Show submenu, then Page Focus and the snapping toggles.
        show = Gio.Menu()
        view.append_submenu('Show', show)
        for menu, label, name, field, shortcut in (
                (show, 'Rulers', 'rulers', self.show_rulers, None),
                (show, 'Paper Grid', 'grid', self.show_grid, "<Control>apostrophe"),
                (show, 'Guides', 'guides', self.show_guides, '<Control>semicolon'),
                (show, 'Cutting Mat', 'mat', self.show_mat, None),
                (show, 'Mat Grid', 'mat-grid', self.show_mat_grid, None),
                (show, 'Cut Border', 'cut-border', self.show_cut_border, '<Control><Shift>l'),
                (show, 'Print Border', 'print-border', self.print_border, '<Control><Shift>p'),
                (show, 'Crosshairs', 'crosshairs', self.crosshairs, None),
                (view, 'Snap to Grid', 'snap', self.snap, '<Control><Shift>apostrophe'),
                (view, 'Smart Snapping', 'smart-snap', self.smart_snap, None)):
            command(menu, label, name, lambda toggle=field: toggle.set_active(not toggle.get_active()), shortcut,
                    field=field)
        command(view, 'Page Focus', 'page-focus', self.toggle_page_focus)
        command(view, 'Grid Settings…', 'grid-options', lambda: self.open_panel('grid'), '<Control>F4')

        window = Gio.Menu()
        command(window, 'Show or Hide Panels', 'panels-toggle', self.toggle_panels, 'F9')
        # Silhouette Studio's keys: Ctrl+Alt+D shows Design, Ctrl+F2 (or Ctrl+L) Send.
        places = Gio.Menu()
        command(places, 'Design', 'show-design', self.leave_send, '<Control><Alt>d')
        command(places, 'Send', 'send', lambda: self.open_send(), '<Control>F2|<Control>l')
        window.append_section(None, places)
        tabs = Gio.Menu()
        command(tabs, 'Next Design', 'next-design', lambda: self.step_tab(1), '<Control>Tab|<Control>Page_Down')
        command(tabs, 'Previous Design', 'previous-design', lambda: self.step_tab(-1),
                '<Control><Shift>Tab|<Control><Shift>ISO_Left_Tab|<Control>Page_Up')
        window.append_section(None, tabs)
        # The window adds Send's commands to these.
        self.file_menu, self.edit_menu, self.view_menu, self.window_menu = files, edit, view, window
        self.help_menu = help_menu = Gio.Menu()
        help_items = [
            ('Setup Guide', 'setup-guide', 'show_setup_guide', 'F1'),
            (GLOSSARY_TITLE, 'glossary', 'show_glossary', None),
            ('Troubleshoot a Cut…', 'troubleshoot-cut', 'troubleshoot_cut', None),
            ('Save Debug Log…', 'save-debug-log', 'save_debug_log', None),
        ]
        if linux_usb.is_linux():
            help_items.append(('USB Access…', 'usb-access', 'setup_usb_access', None))
        for label, name, method, shortcut in help_items:
            if callable(getattr(self.parent, method, None)):
                command(help_menu, label, name, lambda method=method: getattr(self.parent, method)(), shortcut)
        self.refresh_recent_menu()
        menus = Gio.Menu()
        for title, menu in (('_File', files), ('_Edit', edit), ('_Object', objects), ('T_ype', type_menu),
                            ('_Select', select), ('Effec_t', effect)):
            menus.append_submenu(title, menu)
        # Send's Cutter menu, in the Craft apps' Machine place: its actions live
        # on the window, and each puts the Send tab on view before it runs.
        cutter = getattr(self.parent, 'cutter_menu_model', None)
        if isinstance(cutter, Gio.MenuModel):
            menus.append_submenu('_Cutter', cutter)
        for title, menu in (('_View', view), ('_Window', window)):
            menus.append_submenu(title, menu)
        if help_menu.get_n_items():
            menus.append_submenu('_Help', help_menu)
        return Gtk.PopoverMenuBar.new_from_model(menus)

    def palette_commands(self):
        from .command_palette import PaletteCommand

        cmds = [
            PaletteCommand('Open Properties', 'Panel', lambda: self.open_panel('properties'), '', 'cut fill line'),
            PaletteCommand('Open Page Setup', 'Panel', self.open_page_setup, '', 'media mat registration marks'),
            PaletteCommand('Open Transform', 'Panel', lambda: self.open_panel('transform'), '', 'scale rotate shear move'),
            PaletteCommand('Open Offset', 'Panel', lambda: self.open_panel('offset'), '', 'outline inset contour'),
            PaletteCommand('Open Warp', 'Panel', lambda: self.open_panel('warp'), '', 'arc arch bulge wave bend text'),
            PaletteCommand('Open Rhinestones', 'Panel', lambda: self.open_panel('rhinestone'), '', 'stones gems hotfix template'),
            PaletteCommand('Open Emboss', 'Panel', lambda: self.open_panel('emboss'), '', 'deboss score press mirror'),
            PaletteCommand('Open Replicate', 'Panel', lambda: self.open_panel('replicate'), '', 'grid copy mirror fill'),
            PaletteCommand('Open Path Operations', 'Panel', lambda: self.open_panel('modify'), '', 'weld subtract boolean'),
            PaletteCommand('Open Trace', 'Panel', lambda: self.open_panel('trace'), '', 'image sticker vectorize'),
            PaletteCommand('Open Nest', 'Panel', lambda: self.open_panel('nesting'), '', 'pack layout arrange'),
            PaletteCommand('Open Grid and Guides', 'Panel', lambda: self.open_panel('grid'), '', 'snap rulers'),
            PaletteCommand('Review in Send', 'Workspace', self.open_send, 'Ctrl+F2', 'cut send'),
            PaletteCommand('New Design', 'File', lambda: self.new_project(None), 'Ctrl+N', 'blank'),
            PaletteCommand('Open…', 'File', self.open_file, 'Ctrl+O', 'load project'),
            PaletteCommand('Save', 'File', lambda: self.save(None), 'Ctrl+S', 'write'),
            PaletteCommand('Import…', 'File', lambda: self.import_vector(None), 'Ctrl+Shift+O', 'svg dxf pdf studio3'),
            PaletteCommand('Library…', 'File', self.open_library, '', 'saved shapes'),
            PaletteCommand('Export Print & Cut…', 'File', self.export_stickers, '', 'pdf zip sticker'),
            PaletteCommand('Tile Design…', 'File', self.open_tiles, '', 'split oversized large sheets poster banner'),
            PaletteCommand('Export Studio3 File…', 'File', self.export_studio3, '', 'silhouette'),
            PaletteCommand('Place Image…', 'Image', self.place_sticker, '', 'png jpg photo'),
            PaletteCommand('Trace and Bleed…', 'Image', self.trace_sticker, '', 'sticker outline'),
            PaletteCommand('Add or Edit Text…', 'Object', self.text_dialog, '', 'type font'),
            PaletteCommand('Group', 'Object', self.group_selected, 'Ctrl+G', ''),
            PaletteCommand('Ungroup', 'Object', lambda: self.group_selected(release=True), 'Ctrl+Shift+G', ''),
            PaletteCommand('Duplicate', 'Edit', lambda: self.duplicate_shape(None), 'Ctrl+D', 'copy'),
            PaletteCommand('Convert to Path', 'Path', lambda: self.convert_selection(False), '', 'outline'),
            PaletteCommand('Simplify', 'Path', lambda: self.convert_selection(True), 'Ctrl+J', 'reduce points'),
            PaletteCommand('Fit to Page', 'View', self.canvas.fit_page, 'Ctrl+0', 'zoom'),
            PaletteCommand('Fit to Mat', 'View', self.canvas.fit_mat, 'Ctrl+Alt+0', 'zoom'),
            PaletteCommand('Fit to Selection', 'View', self.canvas.fit_selection, 'Ctrl+Shift+0', 'zoom'),
            PaletteCommand('Page Focus', 'View', self.toggle_page_focus, '', 'mat'),
            PaletteCommand('Show or Hide Panels', 'View', self.toggle_panels, 'F9', 'fullscreen'),
            PaletteCommand('Switch Units to Millimeters (mm)', 'View', lambda: self.set_unit('mm'), '', 'metric'),
            PaletteCommand('Switch Units to Inches (in)', 'View', lambda: self.set_unit('in'), '', 'imperial'),
        ]
        for op in (*editor_model.PATH_OPERATIONS, 'Detach Lines'):
            cmds.append(PaletteCommand(op, 'Path', lambda name=op: self.modify_shapes(name), '', 'boolean modify'))
        for shape_name in design_tools.BASIC_SHAPES:
            cmds.append(PaletteCommand(
                f'Add {shape_name}', 'Shape',
                lambda n=shape_name: self.commit(
                    self.project.shapes + (design_tools.basic_shape(n, self.project.width, self.project.height),),
                    (len(self.project.shapes),),
                ),
                '', 'basic shape insert',
            ))
        return cmds

    def open_command_palette(self):
        from .gtk_controls import show_command_palette

        if getattr(self.parent, 'send_open', False):
            return self.parent.open_command_palette()
        self.command_palette_parts = show_command_palette(self.parent, self.palette_commands())
        return self.command_palette_parts

    def toggle_panels(self):
        show = not self.tool.get_visible()
        if not self.set_sidebar_visible(show, persist=False):
            return
        for panel in (self.tool, self.rail_divider, self.commands, self.panel_rail_divider, self.panel_rail):
            panel.set_visible(show)
        self.canvas.grab_focus()

    def show_message(self, text, *, level='info', kind=''):
        """Show `text` in full in the notice over the canvas. The one-line status bar
        repeats a one-line message and only counts notes (design_tools.status_line)."""
        if getattr(self, '_notice_timer_id', None) is not None:
            GLib.source_remove(self._notice_timer_id)
            self._notice_timer_id = None
        self.status.set_text(design_tools.status_line(text, kind=kind))
        self.notice_text.show_text(text)
        if level == 'warning':
            self.notice_bar.add_css_class('scc-notice-warning')
        else:
            self.notice_bar.remove_css_class('scc-notice-warning')
        self.notice_bar.set_visible(bool(text))
        if text and level != 'warning':
            def auto_hide():
                self._notice_timer_id = None
                if not self.notice_bar.has_css_class('scc-notice-warning'):
                    self.notice_bar.set_visible(False)
                return GLib.SOURCE_REMOVE

            self._notice_timer_id = GLib.timeout_add(4500, auto_hide)

    def clear_notice(self):
        if getattr(self, '_notice_timer_id', None) is not None:
            GLib.source_remove(self._notice_timer_id)
            self._notice_timer_id = None
        self.notice_bar.set_visible(False)
        self.notice_label.set_text('')
        self.refresh_status()

    def rotate_page(self, clockwise):
        try:
            project = editor_model.rotate_page(self.project, clockwise)
        except ValueError as error:
            self.show_message(str(error), level="warning")
            return
        self.history.commit(project)
        self.refresh_objects(self.selected_indices())

    def refuse_locked(self, indices=None):
        indices = self.selected_indices() if indices is None else tuple(indices)
        if editor_model.has_locked(self.project.shapes, indices, self.project.layers):
            self.show_message(editor_model.LOCKED_MESSAGE, level='warning')
            return True
        return False

    def transform_objects(self, operation):
        selected = self.selected_indices()
        if self.refuse_locked(selected):
            return
        try:
            if operation in ('left', 'right') and self.rotation_center is not None:
                shapes = editor_model.rotate_selection(
                    self.project.shapes, selected, -90 if operation == 'left' else 90, center=self.rotation_center)
            else:
                shapes = editor_model.transform_selection(self.project.shapes, selected, operation)
        except ValueError as error:
            self.show_message(str(error), level="warning")
            return
        self.commit(shapes, selected)

    def align_objects(self, option):
        indices = self.selected_indices()
        if self.refuse_locked(indices):
            return
        project = self.project
        page = ((project.width, project.height)
                if editor_model.align_target(project.shapes, indices, self.align_to) == 'Page' else None)
        try:
            self.commit(editor_model.align(project.shapes, indices, option, page=page), indices)
        except ValueError as error:
            self.show_message(str(error), level="warning")

    def center_on_page(self):
        indices = self.selected_indices()
        if not indices:
            self.show_message('Select an object to center on the page.')
            return
        if self.refuse_locked(indices):
            return
        project = self.project
        try:
            self.commit(editor_model.center_on_page(project.shapes, indices, project.width, project.height), indices)
        except ValueError as error:   # an object with no outline has no bounds to center
            self.show_message(str(error), level="warning")

    def select_color(self, field):
        self.set_selection(editor_model.matching_color(self.project.shapes, self.selected_indices(), field,
                                                             editor_model.hidden_layers(self.project)))

    def convert_selection(self, simplify=False):
        selected = self.selected_indices()
        if self.refuse_locked(selected):
            return
        try:
            shapes = tuple(editor_model.convert_path(shape, simplify) if index in selected else shape
                           for index, shape in enumerate(self.project.shapes))
        except ValueError as error:
            self.show_message(str(error), level="warning")
        else:
            self.commit(shapes, selected)

    def offset_selection(self):
        self.open_panel('offset')

    def modify_shapes(self, operation):
        if self.refuse_locked():
            return
        if operation == 'Detach Lines':
            try:
                shapes, selected = editor_model.detach_lines(self.project.shapes, self.selected_indices())
            except ValueError as error:
                self.show_message(str(error), level="warning")
            else:
                self.commit(shapes, selected)
            return
        try:
            shapes, selected = editor_model.modify_selection(self.project.shapes, self.selected_indices(), operation)
        except ValueError as error:
            self.show_message(str(error), level="warning")
        else:
            self.commit(shapes, selected)

    def text_dialog(self, at=None):
        selection = self.selected_indices()
        shape = self.project.shapes[selection[0]] if len(selection) == 1 else None
        spec = shape.text if shape else None
        try:
            families, family, notice = design_text.font_choices(spec)
        except ValueError as error:
            self.show_message(str(error), level="warning")
            return
        dialog = Adw.Dialog(title='Edit Text' if spec else 'Add Text', content_width=420)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        view.add_top_bar(header)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        view.set_content(form)
        dialog.set_child(view)

        value = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        value.update_property([Gtk.AccessibleProperty.LABEL], ['Text'])
        value.get_buffer().set_text(spec.value if spec else '')
        entry = Gtk.ScrolledWindow(min_content_height=90)
        entry.set_child(value)
        form.append(entry)
        fonts = Gtk.DropDown.new_from_strings(families)
        fonts.set_enable_search(True)
        initial = (self.type_families[self.type_font.get_selected()]
                   if not spec and self.active_tool == 'Type' and self.type_families else family)
        fonts.set_selected(families.index(initial) if initial in families else families.index(family))
        fonts.update_property([Gtk.AccessibleProperty.LABEL], ['Font'])
        form.append(fonts)
        initial_pt = round(spec.size_mm * POINTS_PER_MM, 1) if spec else self.type_size.get_value()
        size = self.spin(form, 'Size (pt)', 3, 283, initial_pt, step=1, digits=1)
        # Studio's Text Style options, as Qt's Text Style panel has them.
        styles = Gtk.Box(spacing=12)
        bold = Gtk.CheckButton(label='Bold', active=bool(spec and spec.bold))
        italic = Gtk.CheckButton(label='Italic', active=bool(spec and spec.italic))
        underline = Gtk.CheckButton(label='Underline', active=bool(spec and spec.underline))
        align = Gtk.DropDown.new_from_strings(['Left', 'Center', 'Right'])
        align.update_property([Gtk.AccessibleProperty.LABEL], ['Alignment'])
        align.set_selected(editor_model.TEXT_ALIGNMENTS.index(spec.align) if spec
                           else self.type_align.get_selected())
        for widget in (bold, italic, underline, align):
            styles.append(widget)
        form.append(styles)
        char_spacing = self.spin(form, 'Character spacing (%)', 10, 500, spec.char_spacing if spec else 100,
                                 step=5, digits=0)
        line_spacing = self.spin(form, 'Line spacing (%)', 10, 500, spec.line_spacing if spec else 100,
                                 step=5, digits=0)
        wrap = self.spin(form, 'Box width (mm, 0 for no wrap)', 0, 1000, spec.wrap_mm if spec else 0,
                         step=5, digits=1)
        status = Gtk.Label(label=notice, xalign=0, wrap=True)
        fonts.connect('notify::selected', lambda *_: status.set_text(''))
        form.append(status)
        protect_settings_wheel(form)

        buffer = value.get_buffer()

        def wanted():
            return editor_model.TextSpec(
                buffer.get_text(*buffer.get_bounds(), False), family=families[fonts.get_selected()],
                size_mm=round(size.get_value() / POINTS_PER_MM, 3),
                bold=bold.get_active(), italic=italic.get_active(), underline=underline.get_active(),
                align=editor_model.TEXT_ALIGNMENTS[align.get_selected()],
                char_spacing=char_spacing.get_value(), line_spacing=line_spacing.get_value(),
                wrap_mm=wrap.get_value(), path=spec.path if spec else (),
                path_offset=spec.path_offset if spec else 0.0, path_start=spec.path_start if spec else 0.0)

        # Letters selected in the text take a change of font, size, bold, italic or underline on their own.
        styles_of = gtk_text_runs.LetterStyles(
            buffer, spec or wanted(), wanted, dict(family=(fonts, families), size_mm=(size, POINTS_PER_MM), bold=bold,
                                                   italic=italic, underline=underline))

        def apply(_button):
            updated = styles_of.finished()
            try:
                shapes, selected = design_text.edit(self.project, updated, selection[0] if spec else None)
                if at is not None and not spec:
                    placed = replace(shapes[-1], x=at[0], y=at[1])
                    shapes = shapes[:-1] + (placed,)
            except ValueError as error:
                status.set_text(str(error))
            else:
                self.commit(shapes, selected)
                dialog.close()

        button = Gtk.Button(label='Apply' if spec else 'Add', css_classes=['suggested-action'])
        button.connect('clicked', apply)
        header.pack_end(button)
        self.text_dialog_parts = dict(dialog=dialog, value=value, bold=bold, italic=italic, underline=underline,
                                      align=align, char_spacing=char_spacing, line_spacing=line_spacing, wrap=wrap,
                                      apply=button)
        dialog.present(self.parent)
        value.grab_focus()

    def place_sticker(self):
        self.file_dialog('Place Sticker Image', self.place_image_path,
                         filters=sticker_assets.file_patterns())

    def import_pixscan(self):
        """A photo of a PixScan mat, straightened to true size, as in Qt and Studio."""
        def opened(path):
            shape, report = pixscan.import_photo(path)
            self.commit((*self.project.shapes, shape), (len(self.project.shapes),))
            self.show_message(report)

        self.file_dialog('Import PixScan Photo', opened, filters=pixscan.PHOTO_PATTERNS)

    def place_image_path(self, path):
        project = self.project
        shape = sticker_trace.place(path, project.width, project.height)
        self.commit((*project.shapes, shape), (len(project.shapes),))
        self.status.set_text('Select Trace and Bleed to create the cut outline.')

    def trace_sticker(self):
        selection = self.selected_indices()
        if len(selection) != 1:
            return
        shape = self.project.shapes[selection[0]]
        settings = shape.sticker
        if settings is None:
            return
        dialog = Adw.Dialog(title='Trace and Bleed', content_width=410)
        view = Adw.ToolbarView()
        dialog.set_child(view)
        header = Adw.HeaderBar()
        view.add_top_bar(header)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        view.set_content(form)
        sources = Gtk.DropDown.new_from_strings(sticker_assets.SOURCES)
        sources.set_selected(sticker_assets.SOURCES.index(settings.trace_source))
        sources.update_property([Gtk.AccessibleProperty.LABEL], ['Trace from'])
        source_row = Gtk.Box(spacing=6)
        source_row.append(Gtk.Label(label='Trace from', xalign=0, hexpand=True))
        source_row.append(sources)
        form.append(source_row)
        threshold = self.spin(form, 'Threshold', 1, 254, settings.threshold, step=1, digits=0)
        holes = Gtk.CheckButton(label='Include interior holes', active=settings.keep_holes)
        form.append(holes)
        bleed = self.spin(form, 'Print bleed (mm)', 0, 5, settings.bleed_mm, step=0.25)
        status = Gtk.Label(xalign=0, wrap=True)
        form.append(status)
        protect_settings_wheel(form)

        def apply(_button):
            try:
                traced = sticker_trace.trace(shape, source=sticker_assets.SOURCES[sources.get_selected()],
                                             threshold=threshold.get_value_as_int(), keep_holes=holes.get_active(),
                                             bleed_mm=bleed.get_value())
            except ValueError as error:
                status.set_text(str(error))
            else:
                self.change_properties(contours=traced.contours, sticker=traced.sticker)
                dialog.close()

        button = Gtk.Button(label='Trace', css_classes=['suggested-action'])
        button.connect('clicked', apply)
        header.pack_end(button)
        dialog.present(self.parent)

    def trace_next_sticker(self, *_args):
        _, index, _ = sticker_print.export_readiness(self.project)
        if index is not None:
            self.set_selection((index,))
            self.trace_sticker()

    def export_studio3(self):
        """The design as a Silhouette Studio .studio3 document (studio3_export says what it leaves out)."""
        from . import studio3_export
        try:
            data, notes = studio3_export.document(self.project)
        except studio3_export.ExportError as error:
            self.show_message(str(error), level='warning')
            return

        def chosen(path):
            path = Path(path)
            try:
                path = studio3_export.save(path, data)
            except (OSError, studio3_export.ExportError) as error:
                self.show_message(f'Could not save {path.name}. {error}', level='warning')
                return
            self.show_message(' '.join((f'Saved {path.name}.', *notes)))

        stem = self.project_path.stem if self.project_path else self.source_stem()
        self.file_dialog('Export Studio3 File', chosen, filters=('*.studio3',), save_name=f'{stem}.studio3')

    def export_stickers(self):
        if self.exporting_stickers:
            return

        _, _, requirement = sticker_print.export_readiness(self.project)
        if requirement:
            self.show_message(requirement, level='warning')
            return

        def chosen(path):
            try:
                target = sticker_print.destination(path)
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return
            project, cutter = self.project, self.cutter.name

            def message(result, opened):
                return (f'Saved {result.name} and opened it in Send. Print at 100% scale before cutting.' if opened
                        else f'Saved {result.name}. Open it in Send → Printed Sheet.')

            self.run_print_export(project, lambda: sticker_print.export(target, project, cutter=cutter), message)

        self.file_dialog('Export Print & Cut', chosen, save_name='stickers.zip')

    def run_print_export(self, project, write, message):
        """Write a Print & Cut file in the background, open it in Send, and show message(path, opened)."""
        document = self.document   # another design may be open by the time the file is written
        self.exporting_stickers = True
        self.refresh_status()

        def done(result):
            self.exporting_stickers = False
            self.refresh_status()
            opener = getattr(self.parent, 'open_exported_bundle', None)
            return message(result, callable(opener) and opener(result, project, document))

        def failed():
            self.exporting_stickers = False
            self.refresh_status()

        self._save_in_background('Exporting Print & Cut…', write, done, failed)

    def _save_in_background(self, busy, write, done, failed=lambda: None):
        """Run write() off the main loop, then show done(result), or the error after failed()."""
        self.show_message(busy)

        def finish(result, error):
            if error:
                failed()
                self.show_message(error, level='warning')
            else:
                self.show_message(done(result))
            return GLib.SOURCE_REMOVE

        def work():
            result, error = None, 'Export failed.'
            try:
                result, error = write(), None
            except (OSError, ValueError) as reason:
                error = str(reason) or error
            except Exception as reason:
                error = f'Export failed: {reason}'
            finally:
                GLib.idle_add(finish, result, error)

        threading.Thread(target=work, daemon=True).start()

    def open_tiles(self):
        """Split the design across several sheets, with a preview."""
        from .gtk_design_tiles import TileDialog
        dialog = self.tile_dialog = TileDialog(self.parent, self.project, lambda plan: self.export_tiles(plan, dialog),
                                               unit=self.unit, options=self.tile_options)
        dialog.present()
        return dialog

    def export_tiles(self, plan, dialog):
        """Ask where the sheets go, then save them. Canceling returns to the Tile Design window."""
        from . import design_tiles
        if self.exporting_stickers:
            return
        stem = design_tiles.file_stem(self.project_path.name if self.project_path else self.source_name)
        cutter, count = self.cutter.name, len(plan.sheets)

        def refused(error):
            alert = Gtk.AlertDialog(message='Could not export', detail=str(error))
            alert.show(dialog)

        def bundle_chosen(path):
            try:
                target = sticker_print.destination(path)
            except ValueError as error:
                refused(error)
                return
            self.tile_options = plan.options
            dialog.close()
            self.run_print_export(plan.project, lambda: design_tiles.export_print_and_cut(target, plan, cutter=cutter),
                                  lambda result, opened: design_tiles.exported_message(result.name, count, opened))

        def folder_chosen(folder):
            self.tile_options = plan.options
            dialog.close()
            self._save_in_background('Saving cut files…',
                                     lambda: design_tiles.export_cut_files(folder, stem, plan, cutter=cutter),
                                     lambda result: design_tiles.cut_files_message(result, count))

        if plan.marks is not None:
            self.file_dialog('Export Print & Cut', bundle_chosen, save_name=f'{stem}-tiles.zip', parent=dialog)
        else:
            self.folder_dialog('Save Cut Files', folder_chosen, parent=dialog)

    def replicate_panel(self, inspector):
        """Studio's Replicate, as in Qt: one method at a time, chosen at the top. The tab
        names the panel, so it has no heading of its own."""
        methods ={'preset': 'Preset', 'grid': 'Grid', 'direction': 'In a direction', 'path': 'Along a path'}
        self.replicate_methods = tuple(methods)
        method_row = Gtk.Box(spacing=6)
        method_row.append(Gtk.Label(label='Method', xalign=0, hexpand=True))
        self.replicate_method = Gtk.DropDown.new_from_strings(list(methods.values()))
        self.replicate_method.update_property([Gtk.AccessibleProperty.LABEL], ['Method'])
        method_row.append(self.replicate_method)
        inspector.append(method_row)
        bodies = {key: Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8) for key in methods}
        for body in bodies.values():
            inspector.append(body)

        # Studio's presets, from the list Qt uses too, in one picker rather
        # than a wall of buttons.
        body = bodies['preset']
        self.replicate_gap = self.spin(body, 'Spacing (mm)', 0, 1000, 1)
        labels = [name for name, *_ in transforms.REPLICATE_PRESETS] + ['Fill Page']
        self.replicate_preset = Gtk.DropDown.new_from_strings(labels)
        self.replicate_preset.update_property([Gtk.AccessibleProperty.LABEL], ['Preset'])
        body.append(self.replicate_preset)
        self.preset_button = self.button(body, 'Apply Preset', lambda *_: self.apply_replicate_preset())

        body = bodies['grid']
        self.columns = self.spin(body, 'Columns', 1, 32, 2, step=1, digits=0)
        self.rows = self.spin(body, 'Rows', 1, 32, 2, step=1, digits=0)
        self.column_gap = self.spin(body, 'Column Spacing (mm)', 0, 1000, 2)
        self.row_gap = self.spin(body, 'Row Spacing (mm)', 0, 1000, 2)
        self.replicate_button = self.button(body, 'Replicate Selection', self.replicate_selection)

        body = bodies['direction']
        self.copies = self.spin(body, 'Copies', 1, 100, 3, step=1, digits=0)
        self.copy_gap = self.spin(body, 'Distance (mm)', 0, 1000, 2)
        self.copy_angle = self.spin(body, 'Direction (°)', -360, 360, 0, step=15, digits=1)
        self.copy_angle.set_tooltip_text('0° to the right, 90° downward.')
        self.direction_button = self.button(body, 'Replicate in Direction',
                                            lambda *_: self.apply_replicate('direction'))

        body = bodies['path']
        self.path_copies = self.spin(body, 'Copies', 1, 200, 6, step=1, digits=0)
        self.path_rotate = Gtk.CheckButton(label='Turn to follow the path', active=True)
        body.append(self.path_rotate)
        self.path_button = self.button(body, 'Place on Path', lambda *_: self.place_on_path())
        self.path_button.set_tooltip_text('Select object and target path (front-most object is the path).')
        self.replicate_bodies = bodies

        def show_method(*_args):
            chosen = self.replicate_methods[self.replicate_method.get_selected()]
            for key, part in bodies.items():
                part.set_visible(key == chosen)

        self.replicate_method.connect('notify::selected', show_method)
        show_method()
        self.replicate_preview = self.preview_check(inspector, (
            self.replicate_method, self.replicate_gap, self.replicate_preset, self.columns, self.rows,
            self.column_gap, self.row_gap, self.copies, self.copy_gap, self.copy_angle, self.path_copies,
            self.path_rotate))

    def preview_check(self, parent, fields):
        """The window's "Show preview" box; any change to `fields` redraws the
        dashed preview of the result."""
        check = Gtk.CheckButton(label=design_tools.PREVIEW_LABEL, active=True)
        parent.append(check)
        for field in (*fields, check):
            signal = ('toggled' if isinstance(field, Gtk.CheckButton) else
                      'notify::selected' if isinstance(field, Gtk.DropDown) else 'value-changed')
            field.connect(signal, lambda *_: self.canvas.queue_draw())
        return check

    def operation_call(self, key):
        """The operation a window applies with its current settings, as
        (function, args, kwargs) taking (shapes, selection) first. Apply and
        the canvas preview both run it, so the preview shows the result."""
        if key == 'offset':
            fields = getattr(self, 'offset_fields', None)
            if fields is None:
                return None
            amount, corners = fields
            return editor_model.offset_copies, (amount.get_value(), ('corner', 'round')[corners.get_selected()]), {}
        if key == 'warp':
            return warp.warp_selection, (list(warp.STYLES)[self.warp_style.get_selected()],
                                         self.warp_amount.get_value()), {}
        if key == 'rhinestone':
            return gtk_rhinestone.call(self)
        if key == 'emboss':
            return gtk_emboss.call(self)
        if key == 'nesting':
            return transforms.nest_selection, (
                list(transforms.NEST_AREAS)[self.nest_area.get_selected()],
                transforms.cut_area(self.project, self.cutter)), {
                'padding': self.nest_padding.get_value(),
                'rotations': list(transforms.NEST_ROTATIONS)[self.nest_rotations.get_selected()],
                'interlock': self.nest_interlock.get_active(),
                'page': (self.project.width, self.project.height), 'layers': self.project.layers}
        if key == 'replicate':
            return self.replicate_call(self.replicate_methods[self.replicate_method.get_selected()])
        return None

    def replicate_call(self, method):
        if method == 'preset':
            label = self.replicate_preset.get_model().get_string(self.replicate_preset.get_selected())
            if label == 'Fill Page':
                return transforms.fill_page, (transforms.cut_area(self.project, self.cutter),
                                              self.replicate_gap.get_value()), {}
            return transforms.replicate_preset, (label, self.replicate_gap.get_value()), {}
        if method == 'grid':
            return editor_model.replicate, (self.columns.get_value_as_int(), self.rows.get_value_as_int(),
                                            self.column_gap.get_value(), self.row_gap.get_value()), {}
        if method == 'direction':
            return transforms.replicate_direction, (self.copies.get_value_as_int(), self.copy_gap.get_value(),
                                                    self.copy_angle.get_value()), {}
        selection = self.selected_indices()
        if len(selection) < 2:
            return None
        return transforms.along_path, (max(selection), self.path_copies.get_value_as_int()), {
            'rotate': self.path_rotate.get_active()}

    def preview_state(self):
        """What the docked Offset, Warp, Rhinestones, Emboss, Replicate or Nest panel would run now, or None."""
        key = self.dock_tabs.current_key()
        if key not in ('offset', 'warp', 'replicate', 'nesting', 'rhinestone', 'emboss') or key not in self.shown_panels():
            return None
        check = {'offset': self.offset_preview, 'warp': self.warp_preview, 'replicate': self.replicate_preview,
                 'nesting': self.nest_preview, 'rhinestone': self.stone_preview,
                 'emboss': self.emboss_preview}[key]
        selection = tuple(self.selected_indices())
        if not (check and check.get_active() and selection):
            return None
        call = self.operation_call(key)
        return None if call is None else (key, call, selection)

    def hold_preview(self):
        """Called before Apply: once it changes the design, show no preview
        until a setting or the selection changes."""
        self._preview_armed = self.project.shapes

    def preview(self):
        """The shapes the active Offset, Warp, Rhinestones, Emboss, Replicate or Nest tab would add or
        move, drawn dashed on the canvas. Never part of the project."""
        state = self.preview_state()
        if state is None:
            return ()
        shapes = self.project.shapes
        armed = getattr(self, '_preview_armed', None)
        if armed is not None:
            self._preview_armed = None
            if armed is not shapes:
                self._preview_hold = (shapes, state)
        hold = getattr(self, '_preview_hold', None)
        if hold and hold[0] is shapes and hold[1] == state:
            return ()
        key, call, selection = state
        cached = getattr(self, '_preview_cache', None)
        if cached and cached[0] is shapes and cached[1] == state:
            return cached[2]
        function, args, kwargs = call
        try:
            made = editor_model.preview_shapes(
                shapes, editor_model.operation_shapes(function(shapes, selection, *args, **kwargs)))
        except ValueError:
            made = ()
        self._preview_cache = (shapes, state, made)
        return made

    def text_to_path_dialog(self):
        """Studio's Text to Path: the selected text set on the selected line."""
        if self.refuse_locked():
            return
        dialog = Adw.AlertDialog(heading='Text to Path',
                                 body='Positive moves text above path; negative moves below.')
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        offset = self.spin(options, 'Offset (mm)', -100, 100, 0, step=0.5)
        start = self.spin(options, 'Start (mm)', 0, 10000, 0, step=1, digits=1)
        protect_settings_wheel(options)
        dialog.set_extra_child(options)
        dialog.add_response('cancel', 'Cancel')
        dialog.add_response('apply', 'Set on Path')
        dialog.set_close_response('cancel')
        dialog.set_default_response('apply')
        dialog.set_response_appearance('apply', Adw.ResponseAppearance.SUGGESTED)

        def apply(*_):
            try:
                shapes, selected = design_text.set_on_path(self.project.shapes, self.selected_indices(),
                                                           offset.get_value(), start.get_value())
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return
            self.commit(shapes, selected)
            self.show_message(design_text.PATH_NOTICE)

        dialog.connect('response::apply', apply)
        self.text_path_dialog = dialog
        dialog.present(self.parent)

    def release_text_path(self):
        if self.refuse_locked():
            return
        try:
            shapes, selected = design_text.release_path(self.project.shapes, self.selected_indices())
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        self.commit(shapes, selected)

    def effects_panel(self, inspector):
        """Studio's Image Effects, as in Qt: changes to how a placed image looks
        and prints, kept as settings so the original is never altered."""
        # Until an image is selected the panel is this one line.
        self.effects_hint = Gtk.Label(label=design_tools.EFFECTS_HINT, xalign=0, wrap=True,
                                      css_classes=['dim-label', 'caption'])
        inspector.append(self.effects_hint)
        self.effects_body = body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False)
        inspector.append(body)
        body.append(Gtk.Label(label=design_tools.EFFECTS_NOTE, xalign=0, wrap=True,
                              css_classes=['dim-label', 'caption']))
        self.effect_fields = {}
        for field, label, low, high in design_tools.IMAGE_EFFECTS:
            spin = self.spin(body, label, low, high, 0, step=5, digits=0)
            spin.connect('value-changed', lambda _spin, field=field: self.change_effect(field))
            self.effect_fields[field] = spin
        self.effects_reset = self.button(body, 'Reset Effects', lambda *_: self.reset_effects())
        self.image_trace_button = self.button(body, 'Trace…', lambda *_: self.open_panel('trace'))
        self.image_bleed_button = self.button(body, 'Trace and Bleed…', lambda *_: self.trace_sticker())

    def change_effect(self, field):
        image = self.traced_image()
        if self.refreshing_effects or image is None:
            return
        index = self.selected_indices()[0]
        sticker = replace(image.sticker, **{field: int(self.effect_fields[field].get_value())})
        if sticker != image.sticker:
            shapes = list(self.project.shapes)
            shapes[index] = replace(image, sticker=sticker)
            self.commit(shapes, (index,))

    def reset_effects(self):
        image = self.traced_image()
        if image is not None:
            index = self.selected_indices()[0]
            shapes = list(self.project.shapes)
            shapes[index] = replace(image, sticker=replace(image.sticker, brightness=0, contrast=0,
                                                           saturation=0, hue=0))
            self.commit(shapes, (index,))

    def nesting_panel(self, inspector):
        """Studio's Nesting, as in Qt: pack the selection into the cut area
        or into a selected border shape."""
        self.nest_area = Gtk.DropDown.new_from_strings(list(transforms.NEST_AREAS.values()))
        self.nest_area.update_property([Gtk.AccessibleProperty.LABEL], ['Nest in'])
        self.nest_area.set_tooltip_text('Nests into front-most selected shape.')
        inspector.append(self.nest_area)
        self.nest_rotations = Gtk.DropDown.new_from_strings(list(transforms.NEST_ROTATIONS.values()))
        self.nest_rotations.update_property([Gtk.AccessibleProperty.LABEL], ['Rotations'])
        self.nest_rotations.set_selected(list(transforms.NEST_ROTATIONS).index(4))
        inspector.append(self.nest_rotations)
        self.nest_padding = self.spin(inspector, 'Padding (mm)', 0, 50, 1, step=0.5)
        self.nest_interlock = Gtk.CheckButton(label=transforms.INTERLOCK_LABEL, tooltip_text=transforms.INTERLOCK_TIP)
        inspector.append(self.nest_interlock)
        self.nest_button = self.button(inspector, 'Nest', lambda *_: self.nest_selection())
        self.nest_preview = self.preview_check(inspector, (self.nest_area, self.nest_rotations, self.nest_padding,
                                                            self.nest_interlock))

    def nest_selection(self):
        function, args, kwargs = self.operation_call('nesting')
        try:
            out, placed, left = function(self.project.shapes, self.selected_indices(), *args, **kwargs)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        self.hold_preview()
        self.commit(out, placed)
        self.show_message(transforms.nest_report(placed, left))

    def trace_panel(self, inspector):
        """Studio's Trace panel, as in Qt: what to trace, how, and a yellow
        preview of what the trace will outline."""
        # Until an image is selected the panel is this one line.
        self.trace_hint = Gtk.Label(label=design_tools.TRACE_HINT, xalign=0, wrap=True,
                                    css_classes=['dim-label', 'caption'])
        inspector.append(self.trace_hint)
        self.trace_body = inspector = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False)
        self.trace_hint.get_parent().append(inspector)
        # Stacked: side by side, the two labels need 300 px of a 260 px panel.
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.trace_area_button = Gtk.Button(label='Select Trace Area')
        self.trace_area_button.connect('clicked', lambda *_: self.begin_trace_area())
        self.trace_area_clear = Gtk.Button(label='Whole Image')
        self.trace_area_clear.connect('clicked', lambda *_: self.clear_trace_area())
        area.append(self.trace_area_button)
        area.append(self.trace_area_clear)
        inspector.append(area)
        self.trace_threshold = self.spin(inspector, 'Threshold', 1, 254, 128, step=1, digits=0)
        self.trace_high_pass = Gtk.CheckButton(label='High pass filter')
        inspector.append(self.trace_high_pass)
        self.trace_smoothing = self.spin(inspector, 'Scale (smoothing)', 0, 10, 0, step=0.5, digits=1)
        self.trace_preview = Gtk.CheckButton(label='Show trace preview', active=True)
        inspector.append(self.trace_preview)
        for widget, signal in ((self.trace_threshold, 'value-changed'), (self.trace_smoothing, 'value-changed'),
                               (self.trace_high_pass, 'toggled'), (self.trace_preview, 'toggled')):
            widget.connect(signal, lambda *_: self.canvas.queue_draw())
        self.trace_styles = {}
        for style in sticker_trace.TRACE_STYLES:
            button = Gtk.Button(label=style)
            button.connect('clicked', lambda *_, style=style: self.trace_image(style))
            inspector.append(button)
            self.trace_styles[style] = button
        self.trace_bleed_button = self.button(inspector, 'Trace and Bleed…', lambda *_: self.trace_sticker())
        self.trace_bleed_button.set_tooltip_text("Print & Cut stickers: trace the image's own cut line "
                                                 "with a print bleed.")
        self.trace_controls = (self.trace_area_button, self.trace_area_clear, self.trace_threshold,
                               self.trace_high_pass, self.trace_smoothing, self.trace_preview,
                               *self.trace_styles.values(), self.trace_bleed_button)

    def traced_image(self):
        selection = self.selected_indices()
        shape = self.project.shapes[selection[0]] if len(selection) == 1 else None
        return shape if shape is not None and shape.sticker else None

    def trace_settings(self):
        return dict(area=self.trace_area, threshold=int(self.trace_threshold.get_value()),
                    high_pass=self.trace_high_pass.get_active(), smoothing=self.trace_smoothing.get_value())

    def trace_image(self, style):
        selection = self.selected_indices()
        if self.traced_image() is None:
            self.show_message('Select one placed image to trace.', level='warning')
            return
        try:
            shapes, made = sticker_trace.apply_trace(self.project.shapes, selection[0], style=style,
                                                     **self.trace_settings())
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        self.trace_area = None
        self.commit(shapes, made)
        self.show_message(f"{style}: {len(made)} cut line {'object' if len(made) == 1 else 'objects'} created.")

    def begin_trace_area(self):
        if self.traced_image() is None:
            self.show_message('Select one placed image, then drag over the part to trace.', level='warning')
            return
        self.tracing_area = True
        self.canvas.set_cursor_from_name('crosshair')
        self.show_message('Drag over the part of the image to trace.')

    def clear_trace_area(self):
        self.trace_area = None
        self.canvas.queue_draw()

    def apply_replicate_preset(self):
        self.apply_replicate('preset')

    def apply_replicate(self, method):
        function, args, kwargs = self.replicate_call(method)
        self.hold_preview()
        self.apply_transform(function, *args, **kwargs)

    def place_on_path(self):
        selection = self.selected_indices()
        if len(selection) < 2:
            self.show_message('Select the object to place and the path to place it on.', level='warning')
            return
        self.apply_replicate('path')

    def style_panel(self, inspector):
        self.colors = {}
        self.color_pickers = {}
        self.color_edits = set()
        for field, label in (('stroke', 'Line Color'), ('fill', 'Fill Color')):
            inspector.append(Gtk.Label(label=label, xalign=0))
            entry = Gtk.Entry(placeholder_text='#rrggbb or blank')
            entry.connect('activate', self.apply_colors)
            entry.connect('changed', self.change_color, field)
            focus = Gtk.EventControllerFocus()
            focus.connect('leave', lambda _ctrl: self.apply_colors() if self.color_edits else None)
            entry.add_controller(focus)
            row = Gtk.Box(spacing=4)
            entry.set_hexpand(True)
            row.append(entry)
            picker = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
            picker.set_tooltip_text(f'Pick {label.lower()}.')
            picker.connect('notify::rgba', lambda widget, *_args, channel=field: self.pick_color(widget, channel))
            row.append(picker)
            clear_btn = Gtk.Button(icon_name='edit-clear-symbolic', css_classes=['flat'],
                                   tooltip_text=f'Clear {label.lower()}')
            clear_btn.update_property([Gtk.AccessibleProperty.LABEL], [f'Clear {label.lower()}'])
            clear_btn.connect('clicked', lambda _b, channel=field: self.change_properties(**{channel: ''}))
            row.append(clear_btn)
            inspector.append(row)
            self.colors[field] = entry
            self.color_pickers[field] = picker
            self.color_clears = getattr(self, 'color_clears', {})
            self.color_clears[field] = clear_btn
        # Studio's fills: a color, a gradient from the fill color, or a tiled pattern.
        self.fill_kinds = ('color', 'gradient', 'pattern')
        kind_row = Gtk.Box(spacing=6)
        kind_row.append(Gtk.Label(label='Fill type', xalign=0, hexpand=True))
        self.fill_kind = Gtk.DropDown.new_from_strings(['Color', 'Gradient', 'Pattern'])
        self.fill_kind.update_property([Gtk.AccessibleProperty.LABEL], ['Fill type'])
        self.fill_kind.set_tooltip_text('Printed on Print & Cut sheets.')
        self.fill_kind.connect('notify::selected', lambda *_: self.change_fill_kind())
        kind_row.append(self.fill_kind)
        inspector.append(kind_row)
        self.gradient_row = Gtk.Box(spacing=6)
        self.gradient_row.append(Gtk.Label(label='End color', xalign=0, hexpand=True))
        self.gradient_end = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
        white = Gdk.RGBA()
        white.parse('#ffffff')
        self.gradient_end.set_rgba(white)
        self.gradient_end.connect('notify::rgba', lambda *_: self.change_gradient())
        self.gradient_row.append(self.gradient_end)
        inspector.append(self.gradient_row)
        self.gradient_angle = self.spin(inspector, 'Angle (°)', -360, 360, 0, step=15, digits=0)
        self.gradient_angle.connect('value-changed', lambda *_: self.change_gradient())
        self.pattern_button = self.button(inspector, 'Choose Pattern Image…', lambda *_: self.choose_pattern())
        self.pattern_width = self.spin(inspector, 'Tile width (mm)', 1, 500, 20, step=1, digits=1)
        self.pattern_width.connect('value-changed', lambda *_: self.change_pattern_width())
        # One tick box; its settings appear only while it is on.
        self.sketch_check = Gtk.CheckButton(label='Sketch fill', margin_top=6)
        self.sketch_check.set_tooltip_text(DESIGN_HELP['sketch_fill'])
        self.sketch_check.connect('toggled', lambda *_: self.change_sketch())
        inspector.append(self.sketch_check)
        self.sketch_pattern_row = Gtk.Box(spacing=6)
        self.sketch_pattern_row.append(Gtk.Label(label='Pattern', xalign=0, hexpand=True))
        self.sketch_pattern = Gtk.DropDown.new_from_strings(list(sketch.PATTERNS.values()))
        self.sketch_pattern.update_property([Gtk.AccessibleProperty.LABEL], ['Sketch fill pattern'])
        self.sketch_pattern.connect('notify::selected', lambda *_: self.change_sketch())
        self.sketch_pattern_row.append(self.sketch_pattern)
        inspector.append(self.sketch_pattern_row)
        self.sketch_spacing = self.spin(inspector, 'Line spacing (mm)', *sketch.SPACING_MM, sketch.DEFAULT[0], step=0.5)
        self.sketch_angle = self.spin(inspector, 'Line angle (°)', -360, 360, sketch.DEFAULT[1], step=15, digits=0)
        self.stipple_density = self.spin(inspector, 'Dots per cm²', *stipple.DENSITY, stipple.DEFAULT[1], step=5, digits=0)
        self.stipple_size = self.spin(inspector, 'Dot size (mm)', *stipple.SIZE_MM, stipple.DEFAULT[2])
        for spin in (self.sketch_spacing, self.sketch_angle, self.stipple_density, self.stipple_size):
            spin.connect('value-changed', lambda *_: self.change_sketch())
        self.sketch_outline = Gtk.CheckButton(label='Include outline', active=True)
        self.sketch_outline.set_tooltip_text(DESIGN_HELP['sketch_outline'])
        self.sketch_outline.connect('toggled', lambda *_: self.change_sketch())
        inspector.append(self.sketch_outline)
        self.edge_check = Gtk.CheckButton(label='Sketch edge', margin_top=6)
        self.edge_check.set_tooltip_text(DESIGN_HELP['sketch_edge'])
        self.edge_check.connect('toggled', lambda *_: self.change_edge())
        inspector.append(self.edge_check)
        self.edge_pattern_row = Gtk.Box(spacing=6)
        self.edge_pattern_row.append(Gtk.Label(label='Edge pattern', xalign=0, hexpand=True))
        self.edge_pattern = Gtk.DropDown.new_from_strings(list(sketch_edge.PATTERNS.values()))
        self.edge_pattern.update_property([Gtk.AccessibleProperty.LABEL], ['Sketch edge pattern'])
        self.edge_pattern.connect('notify::selected', lambda *_: self.change_edge())
        self.edge_pattern_row.append(self.edge_pattern)
        inspector.append(self.edge_pattern_row)
        self.edge_strokes = self.spin(inspector, 'Strokes', *sketch_edge.STROKES, sketch_edge.DEFAULT[1], step=1, digits=0)
        self.edge_wander = self.spin(inspector, 'Wander (mm)', *sketch_edge.WANDER_MM, sketch_edge.DEFAULT[2])
        self.edge_spacing = self.spin(inspector, 'Dot spacing (mm)', *sketch_edge.SPACING_MM, sketch_edge.DOT_DEFAULT[1], step=0.5)
        self.edge_size = self.spin(inspector, 'Dot size (mm)', *stipple.SIZE_MM, sketch_edge.DOT_DEFAULT[2])
        for spin in (self.edge_strokes, self.edge_wander, self.edge_spacing, self.edge_size):
            spin.connect('value-changed', lambda *_: self.change_edge())
        self.heading(inspector, 'Line Style')
        self.line_style = Gtk.DropDown.new_from_strings(list(editor_model.LINE_STYLES.values()))
        self.line_style.set_tooltip_text('Cuts as separate dashes.')
        self.line_style.connect('notify::selected', self.change_line_style)
        inspector.append(self.line_style)
        self.line_width = self.spin(inspector, 'Line Width (mm)', 0, 5, 0)
        self.line_width.set_tooltip_text('0 for hairline.')
        self.line_width.connect('value-changed', self.change_field, 'line_width_mm')
        self.line_corner = self.line_choice(inspector, 'Corners', editor_model.LINE_CORNERS, 'line_corner')
        self.line_cap = self.line_choice(inspector, 'Ends', editor_model.LINE_CAPS, 'line_cap')
        self.print_line = Gtk.CheckButton(label='Print line')
        self.print_line.set_tooltip_text(DESIGN_HELP['print_line'])
        self.print_line.connect('toggled', self.change_print_line)
        inspector.append(self.print_line)
        self.heading(inspector, 'Object Action')
        self.action = Gtk.DropDown.new_from_strings([ACTION_LABELS[a] for a in ACTIONS])
        self.action.connect('notify::selected', self.change_action)
        inspector.append(self.action)
        self.prop_radius = self.spin(inspector, 'Corner radius (mm)', 0, 1000, 0, digits=3)
        self.prop_radius.connect('value-changed', self.change_field, 'radius')
        self.prop_radius.get_parent().set_visible(False)
        self.heading(inspector, 'Layer')
        self.object_layers = ()
        self.object_layer_names = Gtk.StringList.new([])
        self.object_layer = Gtk.DropDown(model=self.object_layer_names)
        self.object_layer.set_tooltip_text(DESIGN_HELP['object_layer'])
        self.object_layer.update_property([Gtk.AccessibleProperty.LABEL], ['Layer'])
        self.object_layer.connect('notify::selected', self.change_object_layer)
        inspector.append(self.object_layer)
        inspector.end_section()
        # One tick box; its settings appear only while it is on.
        self.shadow_check = Gtk.CheckButton(label='Shadow', margin_top=6)
        self.shadow_check.set_tooltip_text("Single-color offset shadow printed under fills and images (not cut).")
        self.shadow_check.connect('toggled', lambda *_: self.change_shadow())
        inspector.append(self.shadow_check)
        self.shadow_x = self.spin(inspector, 'X offset (mm)', -50, 50, 1.5, step=0.5)
        self.shadow_y = self.spin(inspector, 'Y offset (mm)', -50, 50, 1.5, step=0.5)
        color_row = self.shadow_color_row = Gtk.Box(spacing=6)
        color_row.append(Gtk.Label(label='Shadow color', xalign=0, hexpand=True))
        self.shadow_color = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
        black = Gdk.RGBA()
        black.parse('#000000')
        self.shadow_color.set_rgba(black)
        self.shadow_color.connect('notify::rgba', lambda *_: self.change_shadow())
        color_row.append(self.shadow_color)
        inspector.append(color_row)
        self.shadow_opacity = self.spin(inspector, 'Opacity (%)', 1, 100, 50, step=5, digits=0)
        for spin in (self.shadow_x, self.shadow_y, self.shadow_opacity):
            spin.connect('value-changed', lambda *_: self.change_shadow())

    @staticmethod
    def rgba_hex(button):
        rgba = button.get_rgba()
        return '#{:02x}{:02x}{:02x}'.format(*(round(channel * 255) for channel in (rgba.red, rgba.green, rgba.blue)))

    def change_fill_kind(self):
        if self.loading:
            return
        kind = self.fill_kinds[self.fill_kind.get_selected()]
        shapes = [self.project.shapes[i] for i in self.selected_indices()]
        if kind == 'color':
            self.change_properties(gradient=(), pattern=())
        elif kind == 'gradient':
            start = next((shape.fill for shape in shapes if shape.fill), '#000000')
            self.change_properties(fill=start, gradient=(self.rgba_hex(self.gradient_end),
                                                         int(self.gradient_angle.get_value())), pattern=())
        else:
            self.choose_pattern()
            self.select_shape()   # until an image is chosen, the fill is what it was

    def change_gradient(self):
        if self.loading or self.fill_kinds[self.fill_kind.get_selected()] != 'gradient':
            return
        self.change_properties(gradient=(self.rgba_hex(self.gradient_end), int(self.gradient_angle.get_value())))

    def choose_pattern(self):
        if not self.selected_indices():
            return

        def chosen(path):
            sticker, _ = sticker_assets.load(path)
            self.change_properties(pattern=(sticker.png, round(self.pattern_width.get_value(), 1)), gradient=())

        self.file_dialog('Choose Pattern Image', chosen, filters=sticker_assets.file_patterns())

    def change_pattern_width(self):
        if self.loading:
            return
        indices = self.selected_indices()
        if not indices or self.refuse_locked(indices):
            return
        width = round(self.pattern_width.get_value(), 1)
        self.commit(tuple(replace(shape, pattern=(shape.pattern[0], width)) if i in indices and shape.pattern
                          else shape for i, shape in enumerate(self.project.shapes)), indices)

    def change_sketch(self):
        if self.loading:
            return
        indices = self.selected_indices()
        if not indices or self.refuse_locked(indices):
            self.select_shape()
            return
        value = sketch.make(tuple(sketch.PATTERNS)[self.sketch_pattern.get_selected()],
                            self.sketch_spacing.get_value(), self.sketch_angle.get_value(),
                            self.stipple_density.get_value(), self.stipple_size.get_value(),
                            self.sketch_outline.get_active()) if self.sketch_check.get_active() else ()
        try:
            shapes = editor_model.set_sketch(self.project.shapes, indices, value)
        except ValueError as error:
            self.select_shape()
            self.show_message(str(error), level='warning')
            return
        if shapes != self.project.shapes:
            self.commit(shapes, indices)

    def change_edge(self):
        if self.loading:
            return
        indices = self.selected_indices()
        if not indices or self.refuse_locked(indices):
            self.select_shape()
            return
        value = sketch_edge.make(tuple(sketch_edge.PATTERNS)[self.edge_pattern.get_selected()], self.edge_strokes.get_value(),
                           self.edge_wander.get_value(), self.edge_spacing.get_value(),
                           self.edge_size.get_value()) if self.edge_check.get_active() else ()
        try:
            shapes = editor_model.set_edge(self.project.shapes, indices, value)
        except ValueError as error:
            self.select_shape()
            self.show_message(str(error), level='warning')
            return
        if shapes != self.project.shapes:
            self.commit(shapes, indices)

    def change_shadow(self):
        if self.loading:
            return
        if not self.shadow_check.get_active():
            self.change_properties(shadow=())
            return
        rgba = self.shadow_color.get_rgba()
        color = '#{:02x}{:02x}{:02x}'.format(*(round(channel * 255) for channel in (rgba.red, rgba.green, rgba.blue)))
        self.change_properties(shadow=(round(self.shadow_x.get_value(), 2), round(self.shadow_y.get_value(), 2),
                                       color, int(self.shadow_opacity.get_value())))

    def pick_color(self, picker, field):
        color = picker.get_rgba()
        if color is not None:
            components = (color.red, color.green, color.blue)
            self.change_properties(**{field: "#" + "".join(f"{round(value * 255):02x}" for value in components)})

    def change_line_style(self, picker, *_args):
        index = picker.get_selected()
        choices = tuple(editor_model.LINE_STYLES)
        if index < len(choices):
            self.change_properties(line_style=choices[index])

    def line_choice(self, inspector, label, choices, field):
        def changed(picker, *_args):
            if picker.get_selected() < len(choices):
                self.change_properties(**{field: tuple(choices)[picker.get_selected()]})

        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
        picker = Gtk.DropDown.new_from_strings(list(choices.values()))
        picker.update_property([Gtk.AccessibleProperty.LABEL], [label])
        picker.set_tooltip_text(DESIGN_HELP[field])
        picker.connect('notify::selected', changed)
        row.append(picker)
        inspector.append(row)
        return picker

    def change_print_line(self, check):
        indices = self.selected_indices()
        if self.loading or not indices:
            return
        if self.refuse_locked(indices):
            self.select_shape()
            return
        self.commit(editor_model.set_print_line(self.project.shapes, indices, check.get_active()), indices)

    @staticmethod
    def button(parent, label, handler, start=False):
        widget = Gtk.Button(label=label)
        widget.connect('clicked', handler)
        if isinstance(parent, Adw.HeaderBar):
            (parent.pack_start if start else parent.pack_end)(widget)
        else:
            parent.append(widget)
        return widget

    @property
    def document(self):
        return self.designs.active

    @property
    def project(self):
        return self.draft or self.history.current

    @property
    def dirty(self):
        return self.project != self.saved

    @property
    def marks(self):
        p = self.project
        return p.registration.on_page(p.width, p.height) if p.registration else None

    @property
    def mat_size(self):
        p = self.project
        if p.mat in graphtec.MATS:
            return graphtec.MATS[p.mat][1:]
        if p.mat == 'auto' and p.registration is not None:
            commands = graphtec.registration_mat_commands(self.cutter, p.width, p.height)
            if commands:
                return next((w, h) for code, w, h in graphtec.MATS.values() if code == commands[0])
        return None

    @property
    def cut_border(self):
        p = self.project
        width, height = self.mat_size or (p.width, p.height)
        x, y = 0, 0
        right = min(p.width, width, self.cutter.width_mm)
        bottom = min(p.height, height, self.cutter.length_mm)
        if (marks := self.marks) is not None:
            x, y = marks.origin_mm
            right = min(right, x + marks.reg_width_mm)
            bottom = min(bottom, y + marks.reg_length_mm)
        return geometry.Rect(x, y, right - x, bottom - y) if right > x and bottom > y else None

    def selected_indices(self):
        chosen = set()
        for row in self.objects.get_selected_rows():
            entry = getattr(row, '_object_entry', None)
            if not entry:
                chosen.add(row.get_index())
            elif entry[0] == 'layer':   # a layer row targets the layer; it selects no objects
                continue
            elif entry[0] == 'group':
                chosen.update(entry[2])
            else:
                chosen.add(entry[1])
        return tuple(sorted(chosen))

    def set_selection(self, indices):
        chosen = set(indices)
        previous, self.loading = self.loading, True
        self.objects.unselect_all()
        row = self.objects.get_first_child()
        while row is not None:
            entry = getattr(row, '_object_entry', None)
            if entry:
                if entry[0] == 'shape' and entry[1] in chosen:
                    self.objects.select_row(row)
                elif entry[0] == 'group' and entry[1] in self.collapsed_groups and set(entry[2]) <= chosen:
                    self.objects.select_row(row)
            row = row.get_next_sibling()
        self.loading = previous
        self.select_shape()

    def open_object_context(self, _gesture, _count, x, y):
        row = self.objects.get_row_at_y(int(y))
        if row is not None and not row.is_selected():
            entry = getattr(row, '_object_entry', None)
            if entry and entry[0] == 'layer':
                self.set_current_layer(entry[1])
            elif entry:
                self.set_selection(entry[2] if entry[0] == 'group' else (entry[1],))
            else:
                self.set_selection((row.get_index(),))
        anchor = Gdk.Rectangle()
        anchor.x, anchor.y, anchor.width, anchor.height = int(x), int(y), 1, 1
        menu = Gtk.PopoverMenu.new_from_model(self.object_context_items)
        menu.set_parent(self.objects)
        menu.set_pointing_to(anchor)
        menu.connect('closed', lambda widget: widget.unparent())
        menu.popup()

    def drop_objects(self, row, source_index, y):
        list_row = row.get_parent()
        entry = getattr(list_row, '_object_entry', None)
        after = y >= row.get_height() / 2
        if entry and entry[0] == 'group':
            target = (entry[2][-1] + 1) if after else entry[2][0]
        elif entry and entry[0] == 'shape':
            target = entry[1] + int(after)
        else:
            target = list_row.get_index() + int(after)
        if not 0 <= source_index < len(self.project.shapes):
            return False
        selected = self.selected_indices()
        if source_index not in selected:
            selected = (source_index,)
        if self.refuse_locked(selected):
            return False
        # Dropped among another layer's objects, they join that layer there, as in Illustrator.
        anchor = entry[2][0] if entry and entry[0] == 'group' else entry[1] if entry and entry[0] == 'shape' else None
        layer = (editor_model.layer_of(self.project, self.project.shapes[anchor]) if anchor is not None
                 else self.current_layer)
        self.drop_into_layer(selected, layer, target)
        return True

    def set_object_visibility(self, targets, visible, toggle=None):
        if self.loading:
            return
        targets = {targets} if isinstance(targets, int) else set(targets)
        shapes = self.project.shapes
        was_focused = toggle is not None and self.parent.get_focus() is toggle
        updated = tuple(replace(shape, visible=visible) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit(updated, self.selected_indices())
        if was_focused and len(targets) == 1:
            index = next(iter(targets))
            row = self.objects.get_first_child()
            while row is not None:
                entry = getattr(row, '_object_entry', None)
                if entry and entry[0] == 'shape' and entry[1] == index:
                    row.get_child().get_first_child().get_next_sibling().grab_focus()   # past the color stripe
                    break
                row = row.get_next_sibling()

    def toggle_group_collapsed(self, group_id):
        selection = self.selected_indices()
        if group_id in self.collapsed_groups:
            self.collapsed_groups.remove(group_id)
        else:
            self.collapsed_groups.add(group_id)
        self.refresh_objects(selection)

    def toggle_selected_group(self):
        groups = sorted({self.project.shapes[i].group for i in self.selected_indices()
                         if self.project.shapes[i].group is not None})
        if not groups:
            return
        if all(g in self.collapsed_groups for g in groups):
            self.collapsed_groups.difference_update(groups)
        else:
            self.collapsed_groups.update(groups)
        self.refresh_objects(self.selected_indices())

    def rename_object(self, name=None):
        indices = self.selected_indices()
        if len(indices) != 1:
            return
        index = indices[0]
        shape = self.project.shapes[index]

        def apply_name(raw):
            try:
                cleaned = editor_model.clean_object_name(raw)
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return
            shapes = self.project.shapes
            self.commit(shapes[:index] + (replace(shape, name=cleaned),) + shapes[index + 1:], (index,))

        if name is not None:
            apply_name(name)
            return
        alert = Adw.AlertDialog(heading='Rename Object', body='Leave blank to use the automatic name.')
        entry = Gtk.Entry(text=shape.name or editor_model.object_name(shape))
        entry.update_property([Gtk.AccessibleProperty.LABEL], ['Object name'])
        alert.set_extra_child(entry)
        alert.add_response('cancel', 'Cancel')
        alert.add_response('rename', 'Rename')
        alert.set_close_response('cancel')
        alert.set_default_response('rename')
        alert.connect('response', lambda _d, response: apply_name(entry.get_text()) if response == 'rename' else None)
        alert.present(self.parent)
        entry.grab_focus()

    def toggle_selected_visibility(self):
        indices = self.selected_indices()
        if not indices:
            return
        shapes = self.project.shapes
        hide = any(shapes[i].visible for i in indices)
        targets = set(indices)
        updated = tuple(replace(shape, visible=not hide) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit(updated, indices)

    def toggle_lock(self):
        indices = self.selected_indices()
        if not indices:
            return
        self.commit(editor_model.toggle_locked(self.project.shapes, indices), indices)

    def set_object_locked(self, target, locked):
        if self.loading:
            return
        targets = {target} if isinstance(target, int) else set(target)
        shapes = self.project.shapes
        updated = tuple(replace(shape, locked=locked) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit(updated, self.selected_indices())

    def edit_inline_name(self, label, index, row, own):
        """The row reads name · layer · tool; only the name is edited."""
        if label.get_editing():
            label.set_text(own)
            label.select_region(0, -1)
        elif label.get_text() in (row, own):   # canceled, or left as it was
            label.set_text(row)
        else:
            self.commit_inline_name(index, label.get_text())

    def commit_inline_name(self, index, text):
        if self.loading or index >= len(self.project.shapes):
            return
        shape = self.project.shapes[index]
        default_display = editor_model.object_display_name(self.project.shapes, index, unit=self.unit)
        if not shape.name and text.strip() == default_display:
            return
        try:
            cleaned = editor_model.clean_object_name(text)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            self.refresh_objects(self.selected_indices())
            return
        shapes = self.project.shapes
        self.commit(shapes[:index] + (replace(shape, name=cleaned),) + shapes[index + 1:], (index,))

    def refresh_objects(self, selection=()):
        self.drop_drag()   # an edit made during a drag, as by a shortcut: its draft and indices are out of date
        self.loading = True
        self.refresh_page()
        self.loading = True
        project = self.project
        shapes = project.shapes
        display_names = editor_model.object_display_names(shapes, unit=self.unit)
        active_groups = {shape.group for shape in shapes if shape.group is not None}
        self.collapsed_groups &= active_groups
        layers = editor_model.layer_list(project)
        self.collapsed_layers &= {layer.name for layer in layers}
        if self.current_layer not in {layer.name for layer in layers}:   # new objects always have a layer
            self.current_layer = layers[0].name
        self.layer_marks = {}
        while (row := self.objects.get_row_at_index(0)) is not None:
            self.objects.remove(row)
        for entry in editor_model.layer_rows(project, self.collapsed_layers, self.collapsed_groups):
            if entry[0] == 'layer':
                layer = next(layer for layer in layers if layer.name == entry[1])
                color = editor_model.layer_color(layer)
                self.objects.append(self.layer_row(layer, entry))
                continue
            if entry[0] == 'group':
                _, gid, members, depth = entry
                collapsed = gid in self.collapsed_groups
                all_locked = all(shapes[m].locked for m in members)
                any_visible = any(shapes[m].visible for m in members)
                count = '1 object' if len(members) == 1 else f'{len(members)} objects'
                label = f'Group {gid} ({count})'
                box = Gtk.Box(spacing=4, margin_top=2, margin_bottom=2, margin_start=4, margin_end=6,
                              tooltip_text=label + (' · Locked' if all_locked else ''))
                box.append(color_stripe(color))
                expander = Gtk.Button(child=tool_image(COMMAND_ICONS['expand' if collapsed else 'collapse'], 14),
                                      css_classes=['flat', 'scc-object-visibility'],
                                      tooltip_text='Expand group' if collapsed else 'Collapse group')
                expander.update_property([Gtk.AccessibleProperty.LABEL],
                                         [f"{'Expand' if collapsed else 'Collapse'} Group {gid}"])
                expander.connect('clicked', lambda _b, group_id=gid: self.toggle_group_collapsed(group_id))
                visible = Gtk.ToggleButton(child=tool_image(COMMAND_ICONS['visibility' if any_visible else 'visibility_off'], 14),
                                           active=any_visible, css_classes=['flat', 'scc-object-visibility'])
                visible.update_property([Gtk.AccessibleProperty.LABEL], [f'Visibility of Group {gid}'])
                visible.connect('toggled', lambda button, group_members=members:
                                self.set_object_visibility(group_members, button.get_active()))
                box.append(visible)
                lock_btn = design_icon_button(COMMAND_ICONS['lock' if all_locked else 'unlock'],
                                              toggle=True, size=24, icon_size=14)
                lock_btn.set_active(all_locked)
                lock_btn.add_css_class('scc-object-lock')
                if all_locked:
                    lock_btn.add_css_class('locked')
                lock_btn.set_tooltip_text('Unlock group' if all_locked else 'Lock group')
                lock_btn.connect('toggled', lambda button, group_members=members:
                                 self.set_object_locked(group_members, button.get_active()))
                box.append(lock_btn)
                box.append(disclosure_slot(depth, expander))
                box.append(tool_image(COMMAND_ICONS['group'], 16))
                box.append(Gtk.Label(label=label, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
                list_row = Gtk.ListBoxRow(child=box)
                list_row._object_entry = ('group', gid, members)
                self.objects.append(list_row)
                continue
            _, i, indent = entry
            obj = shapes[i]
            tooltip = obj.action if obj.group is None else f'{obj.action} · Group {obj.group}'
            tool = (f' · {obj.layer.strip()}' if obj.layer.strip() else '') + (f' · Tool {obj.holder}' if obj.holder else '')
            display = display_names[i]
            name = f'{display}{tool}'
            # The layer's eye and lock sit over the object's own, which stay as set.
            layer_note = ((' · Layer hidden' if obj.visible and not editor_model.shown(self.project, obj) else '') +
                          (' · Layer locked' if not obj.locked and editor_model.locked(self.project, obj) else ''))
            box = Gtk.Box(spacing=4, margin_top=2, margin_bottom=2, margin_start=4, margin_end=6,
                          tooltip_text=f'{name}\n{tooltip}' + (' · Locked' if obj.locked else '') + layer_note)
            box.append(color_stripe(color))
            visible = Gtk.ToggleButton(child=tool_image(COMMAND_ICONS['visibility' if obj.visible else 'visibility_off'], 14),
                                       active=obj.visible, css_classes=['flat', 'scc-object-visibility'])
            visible.update_property([Gtk.AccessibleProperty.LABEL], [f'Visibility of {name}'])
            visible.set_tooltip_text('Hide object' if obj.visible else 'Show object')
            visible.connect('toggled', lambda button, index=i: self.set_object_visibility(index, button.get_active(), button))
            box.append(visible)
            lock_btn = design_icon_button(COMMAND_ICONS['lock' if obj.locked else 'unlock'],
                                          toggle=True, size=24, icon_size=14)
            lock_btn.set_active(obj.locked)
            lock_btn.add_css_class('scc-object-lock')
            if obj.locked:
                lock_btn.add_css_class('locked')
            lock_btn.set_tooltip_text('Unlock object' if obj.locked else 'Lock object')
            lock_btn.update_property([Gtk.AccessibleProperty.LABEL], [f'Lock {name}'])
            lock_btn.connect('toggled', lambda button, index=i: self.set_object_locked(index, button.get_active()))
            box.append(lock_btn)
            box.append(disclosure_slot(indent))
            box.append(tool_image(OBJECT_ICONS.get(obj.kind, COMMAND_ICONS['path']), 16))
            name_label = Gtk.EditableLabel(text=name, hexpand=True)
            name_label.update_property([Gtk.AccessibleProperty.LABEL], [name + layer_note])
            if layer_note:
                name_label.add_css_class('dim-label')
            name_label.connect('notify::editing', lambda lbl, _p, index=i, row=name, own=display:
                               self.edit_inline_name(lbl, index, row, own))
            box.append(name_label)
            source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            source.connect('prepare', lambda _src, _x, _y, index=i:
                           Gdk.ContentProvider.new_for_value(index))
            box.add_controller(source)
            target = Gtk.DropTarget.new(GObject.TYPE_INT, Gdk.DragAction.MOVE)
            target.connect('drop', lambda controller, value, _x, y:
                           bool(controller.get_current_drop().get_drag())
                           and self.drop_objects(controller.get_widget(), value, y))
            box.add_controller(target)
            list_row = Gtk.ListBoxRow(child=box)
            list_row._object_entry = ('shape', i)
            self.objects.append(list_row)
        self.loading = False
        self.set_selection(selection)
        self.load_layer_options()
        if self.on_changed is not None:
            self.on_changed()

    def layer_row(self, layer, entry):
        """A layer's row in the panel: disclosure, eye, lock, name, what it cuts
        with and the current-layer mark. Objects dropped on it join it; a layer
        dropped on it takes its place; a double-click opens Layer Options."""
        name = layer.name
        collapsed = name in self.collapsed_layers
        box = Gtk.Box(spacing=4, margin_top=2, margin_bottom=2, margin_start=4, margin_end=6,
                      tooltip_text=f'{name} · {editor_model.layer_summary(layer)}\n'
                                   'Double-click for Layer Options. Drop objects to move to layer.')
        expander = Gtk.Button(child=tool_image(COMMAND_ICONS['expand' if collapsed else 'collapse'], 14),
                              css_classes=['flat', 'scc-object-visibility'],
                              tooltip_text='Expand layer' if collapsed else 'Collapse layer')
        expander.update_property([Gtk.AccessibleProperty.LABEL], [f"{'Expand' if collapsed else 'Collapse'} layer {name}"])
        expander.connect('clicked', lambda *_: (self.collapsed_layers.symmetric_difference_update({name}),
                                                self.refresh_objects(self.selected_indices())))
        box.append(color_stripe(editor_model.layer_color(layer)))
        visible = Gtk.ToggleButton(child=tool_image(COMMAND_ICONS['visibility' if layer.visible else 'visibility_off'], 14),
                                   active=layer.visible, css_classes=['flat', 'scc-object-visibility'],
                                   tooltip_text='Hide layer' if layer.visible else 'Show layer')
        visible.update_property([Gtk.AccessibleProperty.LABEL], [f'Visibility of layer {name}'])
        visible.connect('toggled', lambda button: self.change_layers(
            lambda p: editor_model.update_layer(p, name, visible=button.get_active())))
        box.append(visible)
        lock = design_icon_button(COMMAND_ICONS['lock' if layer.locked else 'unlock'], toggle=True, size=24, icon_size=14)
        lock.set_active(layer.locked)
        lock.add_css_class('scc-object-lock')
        if layer.locked:
            lock.add_css_class('locked')
        lock.set_tooltip_text('Unlock layer' if layer.locked else 'Lock layer')
        lock.update_property([Gtk.AccessibleProperty.LABEL], [f'Lock layer {name}'])
        lock.connect('toggled', lambda button: self.change_layers(
            lambda p: editor_model.update_layer(p, name, locked=button.get_active())))
        box.append(lock)
        box.append(disclosure_slot(0, expander))
        box.append(tool_image(COMMAND_ICONS['layer'], 16))
        box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                             css_classes=['heading']))
        summary = editor_model.layer_summary(layer)
        box.append(Gtk.Label(label='' if summary == 'current settings' else summary,
                             xalign=1, ellipsize=Pango.EllipsizeMode.END,
                             css_classes=['dim-label', 'caption']))
        # Illustrator marks the current layer, the one new objects go on, at the row's right.
        mark = Gtk.Label(label='◂', css_classes=['accent'], opacity=1 if name == self.current_layer else 0,
                         tooltip_text='Current layer')
        self.layer_marks[name] = mark
        box.append(mark)
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect('prepare', lambda *_: Gdk.ContentProvider.new_for_value(name))
        box.add_controller(source)
        target = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.MOVE)
        target.set_gtypes([GObject.TYPE_INT, GObject.TYPE_STRING])
        target.connect('drop', lambda action, value, *_: bool(action.get_current_drop().get_drag())
                       and self.drop_on_layer(name, value))
        box.add_controller(target)
        double = Gtk.GestureClick()
        double.connect('pressed', lambda _g, presses, *_: presses == 2 and self.open_layer_options(name))
        box.add_controller(double)
        row = Gtk.ListBoxRow(child=box)
        row._object_entry = entry
        return row

    def refresh_page(self):
        previous, self.loading = self.loading, True
        p = self.project
        named = geometry.match_sheet((p.width, p.height))
        name = 'Custom' if self.custom_page or not named else named[0]
        self.page.set_selected(self.page_sizes.index(name))
        self.orientation.set_selected(0 if p.width <= p.height else 1)
        for input_, value in ((self.page_width, p.width), (self.page_height, p.height)):
            input_.set_sensitive(name == 'Custom')
            input_.get_parent().set_visible(name == 'Custom')
            input_.set_value(value)
        self.mat.set_selected(list(graphtec.MAT_OPTIONS).index(p.mat))
        reg = p.registration or self.last_registration
        self.register.set_active(p.registration is not None)
        for widget in (self.mark_pattern, self.mark_inset, self.mark_length, self.mark_thickness,
                       self.separate_insets, *self.side_insets):
            widget.set_sensitive(self.register.get_active())
        self.mark_pattern.set_selected(regmarks.PATTERNS.index(reg.pattern))
        self.mark_inset.set_value(reg.inset_mm)
        self.separate_insets.set_active(reg.insets_mm is not None)
        self.mark_inset.get_parent().set_visible(reg.insets_mm is None)
        for spin, value in zip(self.side_insets, reg.insets_mm or (reg.inset_mm,) * 4):
            spin.set_value(value)
            spin.get_parent().set_visible(reg.insets_mm is not None)
        self.mark_length.set_value(reg.length_mm)
        self.mark_thickness.set_value(reg.thickness_mm)
        self.mark_shape.sync(reg)
        self.loading = previous

    def refresh_status(self):
        p = self.project
        action = editor_model.send_action(p.shapes)
        count, problem = 0, ''
        try:
            count = len(p.artwork(action).paths) if action else 0
        except ValueError as error:   # paths Cut Edge cannot weld; Send refuses them with the same reason
            problem = str(error)
        self.status.set_text(problem or editor_model.document_summary(p, count, len(self.selected_indices()), unit=self.unit))
        name = self.document.name
        self.document_title.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.document_title.set_text(name)
        self.document_title.set_tooltip_text(f'{name} (unsaved changes)' if self.dirty else name)
        badge = editor_model.save_state_label(self.project_path, self.dirty)
        self.save_state.set_text(badge)
        self.save_state.set_visible(self.dirty and bool(badge))
        if self.dirty:
            self.save_state.add_css_class('warning')
        else:
            self.save_state.remove_css_class('warning')
        if action and self.notice_bar.get_visible() and self.notice_bar.has_css_class('scc-notice-warning'):
            self.notice_bar.set_visible(False)
        self.refresh_tabs()
        self.save_button.set_sensitive(self.dirty or self.project_path is None)
        self.undo_button.set_sensitive(bool(self.history.past))
        self.redo_button.set_sensitive(bool(self.history.future))
        self.menu_actions.lookup_action('undo').set_enabled(bool(self.history.past))
        self.menu_actions.lookup_action('redo').set_enabled(bool(self.history.future))
        stickers, next_trace, requirement = sticker_print.export_readiness(p)
        images = any(shape.sticker for shape in stickers)
        self.review.set_visible(bool(stickers))
        if hasattr(self, 'cut_button'):
            self.cut_button.set_visible(not stickers and bool(p.shapes))
        ready = not requirement and not self.exporting_stickers
        self.review.set_sensitive(ready)
        self.review.set_tooltip_text(requirement or None)
        self.menu_actions.lookup_action('export-stickers').set_enabled(ready)
        self.trace_next.set_visible(next_trace is not None)
        show_requirement = bool(images and requirement)
        self.export_requirement.set_visible(show_requirement)
        self.export_requirement.set_text(requirement)
        self.refresh_tool_hint()
        self.canvas.queue_draw()

    def refresh_tool_hint(self):
        tool = TOOLS[self.tool.get_selected()]
        indices = self.selected_indices()
        shapes = self.project.shapes
        obj = shapes[indices[0]] if len(indices) == 1 else None
        hint = contextual_hint(
            tool,
            shape_count=len(shapes),
            selected_count=len(indices),
            is_sticker=bool(obj and obj.sticker),
            is_text=bool(obj and obj.text),
            needs_trace=bool(obj and obj.sticker and not obj.contours),
            node_selected=obj is not None and self.active_node(obj) is not None,
        )
        self.tool_hint.set_label(hint)
        point_edit = self.active_tool == 'Point Edit'
        self._update_footer_compact()
        self.point_options.set_visible(point_edit)
        self.point_menu.set_visible(point_edit)
        chosen = point_edit and obj is not None and self.active_node(obj) is not None
        for index, action in enumerate(path_edit.POINT_ACTIONS):
            enabled = (point_edit and obj is not None and path_edit.editable(obj)
                       if action == 'Simplify' else chosen)
            self.menu_actions.lookup_action(f'point-action-{index}').set_enabled(enabled)
            if hasattr(self, 'point_inline_buttons') and action in self.point_inline_buttons:
                self.point_inline_buttons[action].set_sensitive(enabled)
        self.status.set_tooltip_text(hint)
        self.tool_hint.set_tooltip_text(f'{tool.tooltip}\n{hint}' if hint != tool.hint else tool.tooltip)

    def _update_footer_compact(self, *_args):
        if not hasattr(self, 'tool_hint') or not hasattr(self, 'status'):
            return
        width = (self.parent.get_width() if self.parent is not None else 0) or self.view.get_width()
        point_edit = self.active_tool == 'Point Edit'
        narrow = 0 < width < 1040
        compact = narrow and not point_edit
        self.zoom_slider.set_visible(not narrow)
        self.zoom_readout.get_parent().center_button.set_visible(not narrow)
        self.tool_hint.set_visible(not compact)
        self.status.set_xalign(0 if compact else 1)

    def selection_presentation(self, picker, *_args):
        focused = self.parent.get_focus()
        if focused and focused.is_ancestor(picker):
            target = picker.get_visible_child()
            if target is not None:
                target.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def select_shape(self, *_args):
        if self.loading:
            return
        indices = self.selected_indices()
        layer_rows = [row._object_entry[1] for row in self.objects.get_selected_rows()
                      if getattr(row, '_object_entry', ('',))[0] == 'layer']
        if layer_rows:
            self.set_current_layer(layer_rows[0])
        elif indices and indices != getattr(self, '_layer_selection', ()):
            # A newly selected object makes its layer the current one, as in Illustrator.
            self.set_current_layer(editor_model.layer_of(self.project, self.project.shapes[indices[0]]))
        reselected = indices != getattr(self, '_layer_selection', ())
        self._layer_selection = indices
        shapes = self.project.shapes
        obj = shapes[indices[0]] if len(indices) == 1 else None
        can_trace = bool(obj and obj.sticker)
        self.trace_button.set_sensitive(can_trace)
        texts = [i for i in indices if shapes[i].text]
        self.menu_actions.lookup_action('text-to-path').set_enabled(len(indices) == 2 and len(texts) == 1)
        self.menu_actions.lookup_action('release-path').set_enabled(bool(obj and obj.text and obj.text.path))
        image = len(indices) == 1 and can_trace
        show_text = bool(obj and obj.text) or self.active_tool == 'Type'
        self.set_panel_context((['line', 'align'] if indices else []) + (['text'] if show_text else [])
                               + (['effects'] if image else []))
        for widget in self.trace_controls:
            widget.set_sensitive(image)
        self.refreshing_effects = True
        for field, spin in self.effect_fields.items():
            spin.set_sensitive(image)
            spin.set_value(getattr(obj.sticker, field) if image else 0)
        self.refreshing_effects = False
        self.effects_reset.set_sensitive(bool(image and any(obj.sticker.effects)))
        for hint, body in ((self.trace_hint, self.trace_body), (self.effects_hint, self.effects_body)):
            hint.set_visible(not image)
            body.set_visible(image)
        if not image or reselected:   # an area belongs to the image it was drawn on
            self.trace_area = None
        self.menu_actions.lookup_action('trace-sticker').set_enabled(can_trace)
        self.menu_actions.lookup_action('save-selection').set_enabled(bool(indices))
        self.loading = True
        box = editor_model.bounds(shapes[i] for i in indices) if len(indices) > 1 else None
        point = dict(zip('xy', editor_model.reference_point(shapes, indices, self.reference))) if indices else {}
        bounds_fields = {**point, 'width': box.w, 'height': box.h} if box else {}
        for field, spin in self.fields.items():
            enabled = obj is not None and (field != 'radius' or obj.kind == 'Rounded rectangle')
            spin.set_sensitive(enabled or field in bounds_fields)
            if field in bounds_fields:
                if field in ('width', 'height'):
                    spin.set_range(self._to_unit(0.1), self._to_unit(1000))
                else:
                    spin.set_range(self._to_unit(-1000), self._to_unit(1000))
                spin.set_value(self._to_unit(bounds_fields[field]))
            elif obj is not None:
                if field in ('width', 'height'):
                    low = -1000 if obj.kind == 'Line' else 0 if obj.kind == 'Path' else 0.1
                    spin.set_range(self._to_unit(low), self._to_unit(1000))
                elif field == 'radius':
                    spin.set_range(0, self._to_unit(1000))
                elif field != 'rotation':
                    spin.set_range(self._to_unit(-1000), self._to_unit(1000))
                raw_val = point[field] if field in point else getattr(obj, field)
                spin.set_value(raw_val if field == 'rotation' else self._to_unit(raw_val))
            self.shown_fields[field] = spin.get_value()
        self.lock_aspect.set_sensitive(obj is not None and min(obj.width, obj.height) > 0)
        if hasattr(self, 'context_lock_aspect'):
            self.context_lock_aspect.set_sensitive(self.lock_aspect.get_sensitive())
        is_rounded = obj is not None and obj.kind == 'Rounded rectangle'
        if hasattr(self, 'prop_radius'):
            self.prop_radius.get_parent().set_visible(is_rounded)
            self.prop_radius.set_sensitive(is_rounded)
            if is_rounded:
                self.prop_radius.set_range(0, self._to_unit(1000))
                self.prop_radius.set_value(self._to_unit(obj.radius))
        if hasattr(self, 'text_font'):
            text_spec = text_runs.shown(obj.text) if obj and obj.text else None
            if text_spec is not None:
                if text_spec.family in self.text_panel_families:
                    self.text_font.set_selected(self.text_panel_families.index(text_spec.family))
                self.text_bold.set_active(bool(text_spec.bold))
                self.text_italic.set_active(bool(text_spec.italic))
                self.text_underline.set_active(bool(text_spec.underline))
                self.text_align.set_selected(editor_model.TEXT_ALIGNMENTS.index(text_spec.align))
                self.text_size.set_value(round(text_spec.size_mm * POINTS_PER_MM, 1))
                self.text_char_spacing.set_value(text_spec.char_spacing)
                self.text_line_spacing.set_value(text_spec.line_spacing)
                self.text_wrap.set_value(text_spec.wrap_mm)
        for field, toggle in self.flips.items():
            toggle.set_sensitive(obj is not None)
            if obj is not None:
                toggle.set_active(getattr(obj, field))
        for field, entry in self.colors.items():
            values = {getattr(shapes[index], field) for index in indices}
            entry.set_sensitive(bool(indices))
            entry.set_placeholder_text('Mixed' if len(values) > 1 else '#rrggbb or blank')
            entry.set_text(values.pop() if len(values) == 1 else '')
            picker = self.color_pickers[field]
            picker.set_sensitive(bool(indices))
            if hasattr(self, 'color_clears') and field in self.color_clears:
                self.color_clears[field].set_sensitive(bool(indices))
            rgba = Gdk.RGBA()
            if rgba.parse(entry.get_text() or '#313945'):
                picker.set_rgba(rgba)
        self.color_edits.clear()
        for name, choices in (('line_style', editor_model.LINE_STYLES), ('line_corner', editor_model.LINE_CORNERS),
                              ('line_cap', editor_model.LINE_CAPS)):
            picker, values = getattr(self, name), {getattr(shapes[index], name) for index in indices}
            picker.set_sensitive(bool(indices))
            show_choice(picker, tuple(choices), values)
        self.print_line.set_sensitive(bool(indices))
        self.print_line.set_active(bool(indices) and all(shapes[index].print_line for index in indices))
        self.line_width.set_sensitive(bool(indices))
        self.line_width.set_value(obj.line_width_mm if obj else 0)
        kind = 'pattern' if obj and obj.pattern else 'gradient' if obj and obj.gradient else 'color'
        self.fill_kind.set_selected(self.fill_kinds.index(kind))
        self.fill_kind.set_sensitive(bool(indices))
        if obj and obj.gradient:
            end = Gdk.RGBA()
            end.parse(obj.gradient[0])
            self.gradient_end.set_rgba(end)
            self.gradient_angle.set_value(obj.gradient[1])
        if obj and obj.pattern:
            self.pattern_width.set_value(obj.pattern[1])
        self.gradient_row.set_visible(kind == 'gradient')
        self.gradient_angle.get_parent().set_visible(kind == 'gradient')
        self.pattern_button.set_visible(kind == 'pattern')
        self.pattern_width.get_parent().set_visible(kind == 'pattern')
        sketched = editor_model.selected_sketch(shapes, indices)
        self.sketch_check.set_active(bool(sketched))
        self.sketch_check.set_sensitive(any(editor_model.sketchable(shapes[i]) for i in indices))
        kind = sketch.pattern(sketched or sketch.DEFAULT)
        spacing, angle, density, size = sketch.settings(sketched or sketch.DEFAULT)
        self.sketch_spacing.set_value(spacing)
        self.sketch_angle.set_value(angle)
        self.stipple_density.set_value(density)
        self.stipple_size.set_value(size)
        self.sketch_pattern.set_selected(tuple(sketch.PATTERNS).index(kind))
        self.sketch_outline.set_active(not sketched or sketched[3])
        self.sketch_pattern_row.set_visible(bool(sketched))
        self.sketch_outline.set_visible(bool(sketched) and not any(shapes[i].edge for i in indices))
        for spin, used in zip((self.sketch_spacing, self.sketch_angle, self.stipple_density, self.stipple_size),
                              sketch.fields(kind)):
            spin.get_parent().set_visible(bool(sketched) and used)
        edge = editor_model.selected_edge(shapes, indices)
        self.edge_check.set_active(bool(edge))
        self.edge_check.set_sensitive(any(editor_model.edgeable(shapes[i]) for i in indices))
        kind = (edge or sketch_edge.DEFAULT)[0]
        self.edge_pattern.set_selected(tuple(sketch_edge.PATTERNS).index(kind))
        self.edge_pattern_row.set_visible(bool(edge))
        for spin, value, used in zip((self.edge_strokes, self.edge_wander, self.edge_spacing, self.edge_size),
                                     sketch_edge.settings(edge or sketch_edge.DEFAULT), sketch_edge.fields(kind)):
            spin.set_value(value)
            spin.get_parent().set_visible(bool(edge) and used)
        shadow = obj.shadow if obj else ()
        self.shadow_check.set_active(bool(shadow))
        x, y, color, opacity = shadow or editor_model.SHADOW_DEFAULT
        self.shadow_x.set_value(x)
        self.shadow_y.set_value(y)
        rgba = Gdk.RGBA()
        rgba.parse(color)
        self.shadow_color.set_rgba(rgba)
        self.shadow_opacity.set_value(opacity)
        self.shadow_check.set_sensitive(bool(indices))
        for row in (self.shadow_x.get_parent(), self.shadow_y.get_parent(), self.shadow_color_row,
                    self.shadow_opacity.get_parent()):
            row.set_visible(bool(shadow))
        self.action.set_sensitive(bool(indices))
        show_choice(self.action, ACTIONS, {shapes[index].action for index in indices})
        layers = editor_model.layer_list(self.project)
        self.object_layers = tuple(layer.name for layer in layers)
        self.object_layer_names.splice(0, self.object_layer_names.get_n_items(), list(self.object_layers))
        on = {editor_model.layer_of(self.project, shapes[index], layers) for index in indices}
        show_choice(self.object_layer, self.object_layers, on)
        self.object_layer.set_sensitive(bool(indices))
        self.rename_button.set_sensitive(len(indices) == 1)
        self.lock_button.set_sensitive(bool(indices))
        all_locked = bool(indices) and all(shapes[i].locked for i in indices)
        self.lock_button.set_label('Unlock' if all_locked else 'Lock')
        selected_groups = sorted({shapes[i].group for i in indices if shapes[i].group is not None})
        self.toggle_group_button.set_visible(bool(selected_groups))
        self.toggle_group_button.set_sensitive(bool(selected_groups))
        if selected_groups:
            collapsed = all(g in self.collapsed_groups for g in selected_groups)
            self.toggle_group_button.set_label('Expand Group' if collapsed else 'Collapse Group')
        self.origin_grid.set_sensitive(bool(indices))
        if self.rotation_center is not None and not indices:
            self.rotation_center = None
            if self.center_check.get_active():
                self.center_check.set_active(False)
        self.menu_actions.lookup_action('rename-object').set_enabled(len(indices) == 1)
        self.menu_actions.lookup_action('toggle-lock').set_enabled(bool(indices))
        for btn in (self.duplicate, self.remove, self.duplicate_ribbon_button, self.delete_ribbon_button):
            btn.set_sensitive(bool(indices))
        for name in ('cut', 'copy', 'duplicate', 'delete', 'front', 'back', 'convert', 'detach-lines'):
            self.menu_actions.lookup_action(name).set_enabled(bool(indices))
        for name in ('paste', 'paste-front'):
            self.menu_actions.lookup_action(name).set_enabled(bool(self.clipboard))
        self.replicate_button.set_sensitive(bool(indices))
        for widget in (self.preset_button, self.direction_button, self.nest_button, self.warp_button):
            widget.set_sensitive(bool(indices))
        gtk_rhinestone.refresh(self)
        gtk_emboss.refresh(self)
        self.path_button.set_sensitive(len(indices) >= 2)
        can_group = (len(indices) >= 2 and
                     (shapes[indices[0]].group is None or len({shapes[i].group for i in indices}) > 1))
        self.group_button.set_sensitive(can_group)
        self.menu_actions.lookup_action('group').set_enabled(can_group)
        can_ungroup = any(shapes[i].group is not None for i in indices)
        self.ungroup_button.set_sensitive(can_ungroup)
        self.menu_actions.lookup_action('ungroup').set_enabled(can_ungroup)
        units = len(editor_model.selected_units(shapes, indices))
        any_grouped = any(shapes[i].group is not None for i in indices)
        show_selection_bar = units >= 1 or any_grouped or can_trace or bool(obj and obj.text) or len(indices) >= 2
        self.path_tools.set_visible(len(indices) >= 2)
        self.selection_separator.set_visible(show_selection_bar)
        self.selection_tools.set_visible(show_selection_bar)
        self.group_ribbon_button.set_visible(units > 1)
        self.ungroup_ribbon_button.set_visible(any_grouped)
        self.align_button.set_visible(units >= 1)
        self.selection_squeezer.set_visible(units >= 1 or any_grouped)
        self.compact_selection.remove_all()
        if units > 1:
            self.compact_selection.append('Group', 'design.group')
        if any_grouped:
            self.compact_selection.append('Ungroup', 'design.ungroup')
        if units >= 1:
            align = Gio.Menu()
            for index, label in enumerate(ALIGNMENTS):
                align.append(label, f'design.align-{index}')
            on_page = Gio.Menu()
            on_page.append(editor_model.CENTER_ON_PAGE, 'design.center-on-page')
            align.append_section(None, on_page)
            align_to = Gio.Menu()
            for choice in editor_model.ALIGN_TO:
                align_to.append(f'Align to {choice}', f'design.align-to-{choice.lower()}')
            align.append_section(None, align_to)
            self.compact_selection.append_submenu('Align', align)
        self.trace_button.set_visible(can_trace)
        self.edit_text_ribbon_button.set_visible(bool(obj and obj.text))
        for command in (*self.transform_buttons.values(), *self.advanced_transform['buttons'].values()):
            command.set_sensitive(bool(indices))
        self.refresh_alignment()
        self.menu_actions.lookup_action('center-on-page').set_enabled(bool(indices))
        self.ribbon_center_on_page.set_sensitive(bool(indices))
        can_forward = bool(indices) and indices[-1] + 1 < len(shapes)
        can_backward = bool(indices) and indices[0] > 0
        self.forward.set_sensitive(can_forward)
        self.backward.set_sensitive(can_backward)
        self.menu_actions.lookup_action('forward').set_enabled(can_forward)
        self.menu_actions.lookup_action('backward').set_enabled(can_backward)
        self.loading = False
        self.refresh_measurement()
        self.refresh_context_fields()
        self.refresh_context_type()
        self.refresh_status()

    def commit(self, shapes, selection):
        project, refusal = editor_model.with_shapes(self.history.current, shapes,
                                                    getattr(self, 'current_layer', None))
        self.history.commit(project)
        self.refresh_objects(selection)
        if refusal:
            self.show_message(f'Could not assign new objects to a layer: {refusal}', level='warning')

    def change_history(self, callback):
        indices = self.selected_indices()
        self.cancel_drag()
        callback()
        self.refresh_objects(indices)

    def change_properties(self, **values):
        indices = self.selected_indices()
        if self.loading or not indices:
            return
        if self.refuse_locked(indices):
            self.select_shape()
            return
        shapes = tuple(replace(shape, **values) if i in indices else shape
                       for i, shape in enumerate(self.project.shapes))
        if "holder" in values:
            self.commit(shapes, indices)
            return
        self.history.commit(replace(self.history.current, shapes=shapes))
        self.select_shape()

    def change_field(self, spin, field):
        raw = spin.get_value()
        # GTK re-emits value-changed after select_shape updates the spin inside this handler;
        # skip values already displayed so edits do not repeat or warn twice.
        if self.loading or raw == self.shown_fields.get(field):
            return
        value = raw if field == 'rotation' else self._from_unit(raw)
        values = {field: value}
        indices = self.selected_indices()
        if indices and self.refuse_locked(indices):
            self.select_shape()
            return
        if len(indices) > 1:
            if field in ('x', 'y', 'width', 'height'):
                try:
                    shapes = editor_model.edit_selection_bounds(self.project.shapes, indices, field, value,
                                                                self.reference)
                except ValueError as error:
                    self.show_message(str(error), level='warning')
                    self.select_shape()
                else:
                    self.commit(shapes, indices)
            return
        if len(indices) == 1 and field in ('width', 'height') and self.lock_aspect.get_active():
            shape = self.project.shapes[indices[0]]
            if min(shape.width, shape.height) > 0 and value > 0:
                other = 'height' if field == 'width' else 'width'
                ratio = getattr(shape, other) / getattr(shape, field)
                minimum = max(self._from_unit(spin.get_adjustment().get_lower()),
                              self._from_unit(self.fields[other].get_adjustment().get_lower()) / ratio)
                value = max(minimum, min(value, 1000 / ratio))
                values = {field: value, other: value * ratio}
        if len(indices) == 1 and field in ('x', 'y', 'width', 'height', 'rotation'):
            before = self.project.shapes
            after = (editor_model.place_reference(before, indices, self.reference, **{field: value})
                     if field in ('x', 'y') else editor_model.keep_reference(
                         before, tuple(replace(shape, **values) if i in indices else shape
                                       for i, shape in enumerate(before)), indices, self.reference))
            moved = after[indices[0]]
            values = {**values, 'x': moved.x, 'y': moved.y}
        self.change_properties(**values)

    def refresh_alignment(self):
        """Update Align and Space sensitivity and Align To indicators for the selection."""
        shapes, indices = self.project.shapes, self.selected_indices()
        units = len(editor_model.selected_units(shapes, indices))
        target = editor_model.align_target(shapes, indices, self.align_to)
        for option, command in self.alignment_buttons.items():
            space = option.startswith('Space ')
            sensitive = units >= editor_model.alignment_needs(option, target)
            need = editor_model.alignment_needs(option, self.align_to if space else 'Page')
            tip = (f"{option}\nSelect {('an object', 'two objects', 'three objects')[need - 1]} to "
                   f"{'space' if space else 'align'}." if not sensitive else option)
            command.set_sensitive(sensitive)
            command.set_tooltip_text(tip)
            self.menu_actions.lookup_action(f'align-{ALIGNMENTS.index(option)}').set_enabled(sensitive)
            ribbon_align = self.ribbon_align_buttons[option]
            ribbon_align.set_sensitive(sensitive)
            ribbon_align.set_tooltip_text(tip)
        with self.align_to_choice.handler_block(self._align_to_handler):
            self.align_to_choice.set_selected(editor_model.ALIGN_TO.index(target))
        for choice in editor_model.ALIGN_TO:
            self.menu_actions.lookup_action(f'align-to-{choice.lower()}').set_state(
                GLib.Variant.new_boolean(choice == target))
            item, handler = self.ribbon_align_to[choice]
            with item.handler_block(handler):
                item.set_active(choice == target)

    def change_toggle(self, toggle, field):
        self.change_properties(**{field: toggle.get_active()})

    def change_action(self, picker, *_args):
        if picker.get_selected() < len(ACTIONS):
            self.change_properties(action=ACTIONS[picker.get_selected()])

    def change_object_layer(self, picker, *_args):
        """Properties → Layer: put the selection on a layer."""
        position = picker.get_selected()
        if self.loading or position >= len(self.object_layers):
            return
        name = self.object_layers[position]
        if (refusal := editor_model.layer_refusal(self.project, name)):
            self.select_shape()   # back to the layer it is on
            self.show_message(refusal, level='warning')
            return
        self.change_properties(layer=name)

    def change_color(self, _entry, field):
        if not self.loading:
            self.color_edits.add(field)

    def apply_colors(self, *_args):
        try:
            values = {field: editor_model.stroke_color(self.colors[field].get_text().strip())
                      for field in self.color_edits}
        except ValueError as error:
            self.show_message(str(error), level="warning")
            return
        if values:
            self.change_properties(**values)

    def set_media_size(self, width, height):
        self.history.commit(replace(self.history.current, width=width, height=height))
        self.refresh_page()
        self.fit(None)
        self.refresh_status()

    def change_page(self, *_args):
        if self.loading:
            return
        name = self.page_sizes[self.page.get_selected()]
        self.custom_page = name == 'Custom'
        if self.custom_page:
            self.refresh_page()
        else:
            self.set_media_size(*geometry.SHEETS[name].size(self.orientation.get_selected() == 0))

    _page_turn = None   # editor_model.PageTurn: what Page Setup remembers from when it was opened

    def open_page_setup(self):
        if 'page' not in self.shown_panels():   # opened, not raised again: what it remembers starts here
            self._page_turn = editor_model.PageTurn(self.project, self.history)
        self.open_panel('page')

    def change_orientation(self, *_args):
        if not self.loading:
            self.turn_page()

    def change_rotate_objects(self, *_args):
        if not self.loading and not self.turn_page():
            self.loading = True   # a refused turn: the box says what the objects are, not what was asked
            self.rotate_objects.set_active(not self.rotate_objects.get_active())
            self.loading = False

    def turn_page(self):
        if self._page_turn is None or self._page_turn.history is not self.history:   # not opened, or another document
            self._page_turn = editor_model.PageTurn(self.project, self.history)
        before = (self.project.width, self.project.height)
        try:
            project = self._page_turn.apply(self.project, self.orientation.get_selected() == 0,
                                            self.rotate_objects.get_active())
        except ValueError as error:
            self.show_message(str(error), level="warning")
            self.refresh_page()  # a refused turn leaves the page as it was: show that, not the choice
            return False
        if project != self.project:
            self.history.commit(project)
            self.refresh_objects(self.selected_indices())
            if (project.width, project.height) != before:
                self.fit(None)   # a new page shape needs a new fit; a turn on the same page keeps the view
        self._page_turn.record(self.project)
        self.refresh_page()
        return True

    def change_custom_page(self, *_args):
        if not self.loading and self.page_sizes[self.page.get_selected()] == 'Custom':
            self.set_media_size(self.page_width.get_value(), self.page_height.get_value())

    def change_mat(self, *_args):
        if not self.loading:
            selected = list(graphtec.MAT_OPTIONS)[self.mat.get_selected()]
            self.history.commit(replace(self.history.current, mat=selected))
            self.refresh_status()

    def change_registration(self, *_args):
        if self.loading:
            return
        setup = None
        if self.register.get_active():
            insets = (tuple(spin.get_value() for spin in self.side_insets)
                      if self.separate_insets.get_active() else None)
            setup = Registration(inset_mm=self.mark_inset.get_value(), length_mm=self.mark_length.get_value(),
                                 thickness_mm=self.mark_thickness.get_value(),
                                 pattern=regmarks.PATTERNS[self.mark_pattern.get_selected()], insets_mm=insets)
            setup = self.mark_shape.apply(setup)
            self.last_registration = setup
        self.history.commit(replace(self.history.current, registration=setup))
        self.refresh_page()
        self.refresh_status()

    def add_shape(self, _button):
        p = self.project
        shape = Shape(editor_model.shape_to_add(self.active_tool), x=(p.width - 40) / 2, y=(p.height - 30) / 2)
        self.commit(p.shapes + (shape,), (len(p.shapes),))
        if not self.dock.get_visible():
            self.toggle_panels()
        # The position fields show with the Select tool; type the new shape's place at once.
        self.tool.set_selected(next(i for i, tool in enumerate(TOOLS) if tool.name == 'Select'))
        self.refresh_context_fields()
        entry, _label = self.context_fields['x']
        entry.grab_focus()
        entry.select_region(0, -1)

    def group_selected(self, *, release=False):
        shapes, indices = self.project.shapes, self.selected_indices()
        if indices and not self.refuse_locked():
            selection = {member for i in indices for member in editor_model.group_members(shapes, i)}
            edited = editor_model.group_selection(shapes, indices, release=release)
            self.commit(edited, tuple(sorted(selection)))

    def duplicate_shape(self, _button):
        shapes, indices = self.project.shapes, self.selected_indices()
        if not indices:
            return
        try:
            result = editor_model.duplicate(shapes, indices)
            self.commit(result, range(len(shapes), len(result)))
        except ValueError as error:
            self.show_message(str(error), level="warning")

    def copy(self, *, cut=False):
        indices = self.selected_indices()
        if not indices:
            return
        if cut and self.refuse_locked(indices):
            return
        self.clipboard = open_designs.copy(self.document, self.project, indices)
        if cut:
            self.delete_shape(None)
        else:
            self.select_shape()

    def paste(self, *, in_front=False):
        if self.clipboard:
            count = len(self.project.shapes)
            try:
                project, layered = open_designs.paste(self.document, self.project, self.clipboard, offset=not in_front)
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return
            added = range(count, len(project.shapes))
            if layered:
                self.history.commit(project)
                self.refresh_objects(added)
            else:
                self.commit(project.shapes, added)

    def delete_shape(self, _button):
        shapes, indices = self.project.shapes, self.selected_indices()
        if self.refuse_locked(indices):
            return
        self.commit((shape for i, shape in enumerate(shapes) if i not in indices), ())

    def transfer_properties(self, source):
        selection = self.selected_indices()
        if source is None:
            self.show_message('Click shape to copy properties.')
            return
        if not selection:
            self.show_message('Select targets, then click source shape.')
            return
        if self.refuse_locked(selection):
            return
        shape = self.project.shapes[source]
        self.change_properties(action=shape.action, stroke=shape.stroke, fill=shape.fill,
                               holder=shape.holder, sketch=shape.sketch, edge=shape.edge,
                               **editor_model.line_look(shape))

    def knife_slice(self, start, end):
        shapes = self.project.shapes
        targets = set(self.selected_indices()) or set(range(len(shapes)))
        out, made = [], []
        try:
            for index, shape in enumerate(shapes):
                pieces = (editor_model.slice_shape(shape, start, end)
                          if index in targets and editor_model.shown(self.project, shape) and not editor_model.locked(self.project, shape) and shape.closed
                          and not shape.sticker and shape.kind != 'Line' else (shape,))
                if len(pieces) > 1:
                    made.extend(range(len(out), len(out) + len(pieces)))
                out.extend(pieces)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        if not made:
            self.show_message('Drag across a closed shape to split it.')
            self.canvas.queue_draw()
            return
        self.commit(out, made)

    def erase_stroke(self, stroke):
        shapes = self.project.shapes
        targets = self.selected_indices() or range(len(shapes))
        try:
            out, changed = editor_model.erase(shapes, targets, stroke, self._from_unit(self.eraser_size.get_value()) / 2,
                                               self.project.layers)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        if changed:
            self.commit(out, ())
        else:
            self.canvas.queue_draw()

    def arrange(self, where):
        if self.selected_indices() and not self.refuse_locked():
            self.commit(*editor_model.arrange(self.project.shapes, self.selected_indices(), where))

    def reorder(self, step):
        shapes, indices = list(self.project.shapes), self.selected_indices()
        if not indices or indices[0] + step < 0 or indices[-1] + step >= len(shapes) or self.refuse_locked():
            return
        for i in (reversed(indices) if step > 0 else indices):
            shapes[i], shapes[i+step] = shapes[i+step], shapes[i]
        self.commit(shapes, (i + step for i in indices))

    def replicate_selection(self, _button):
        original, indices = self.project.shapes, self.selected_indices()
        self.hold_preview()
        try:
            shapes = editor_model.replicate(original, indices, self.columns.get_value_as_int(),
                                            self.rows.get_value_as_int(),
                                            self.column_gap.get_value(), self.row_gap.get_value())
            self.commit(shapes, (*indices, *range(len(original), len(shapes))))
        except ValueError as error:
            self.show_message(str(error), level="warning")

    def fit(self, _button):
        self.canvas.pan = (0, 0)
        self.canvas.zoom = 1.0
        self.canvas.show_zoom()
        self.canvas.queue_draw()

    @property
    def active_tool(self):
        return self.tools[self.tool.get_selected()]

    def tool_changed(self):
        if not self._restoring_ui and self.sending():
            self.show_send(False)   # a tool is for the design, which Send's preview covers
        self.canvas.grab_focus()
        self.selected_node = None
        self.polygon.clear()
        gtk_rhinestone.stop(self)
        self.cancel_drag()
        self.measurement = None
        self.measure_options.set_visible(self.active_tool == 'Measure')
        self.refresh_measurement()
        tool = TOOLS[self.tool.get_selected()]
        self.refresh_cursor()
        self.eraser_options.set_visible(tool.name == 'Eraser')
        self.draw_options.set_visible(tool.name in DRAWING_TOOLS and tool.name != 'Type')
        self.sides_option.set_visible(tool.name == "Regular Polygon")
        self.close_polygon.set_visible(tool.name in CLICK_PATH_TOOLS)
        self.refresh_context_fields()
        self.refresh_context_type()
        self.radius_option.set_visible(tool.name == 'Rounded rectangle')
        self.refresh_tool_hint()
        if not self.loading:
            self.select_shape()

    def refresh_cursor(self):
        if self.space_pan:
            self.canvas.set_cursor_from_name('grab')
            return
        select_cursor = self.active_tool in ('Select', 'Point Edit') or self.active_tool in TRANSFORM_MODES
        self.canvas.set_cursor_from_name({'Hand': 'grab', 'Zoom': 'zoom-in', 'Type': 'text',
                                          'Eyedropper': 'pointer'}.get(
            self.active_tool, 'default' if select_cursor else 'crosshair'))

    def release_pan(self):
        if self.space_pan:
            self.space_pan = False
            self.refresh_cursor()

    def canvas_key_released(self, _controller, key, _code, _state):
        if key == Gdk.KEY_space:
            self.release_pan()

    def shape_at(self, x, y, scale):
        for index in reversed(range(len(self.project.shapes))):
            shape = self.project.shapes[index]
            if editor_model.shown(self.project, shape) and editor_model.hit(shape, (x, y), 5 / scale):
                return index
        return None

    def pick_polygon_point(self, gesture, presses, x, y):
        if self.space_pan or gtk_rhinestone.pressed(self, presses, x, y):
            return
        if self.active_tool == 'Select':
            if presses == 2:
                left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
                index = self.shape_at((x - left) / scale, (y - top) / scale, scale)
                if index is not None:
                    shape = self.project.shapes[index]
                    if shape.text:
                        self.cancel_drag()
                        self.set_selection((index,))
                        self.text_dialog()
                    elif path_edit.editable(shape):
                        self.cancel_drag()
                        self.set_selection((index,))
                        self.tool.set_selected(self.tools.index('Point Edit'))
            return
        if self.active_tool == 'Point Edit':
            if presses == 2:
                left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
                if self.shape_at((x - left) / scale, (y - top) / scale, scale) is None:
                    self.cancel_drag()
                    self.tool.set_selected(self.tools.index('Select'))
            return
        if self.active_tool not in ('Polygon', 'Curve'):
            return
        self.canvas.grab_focus()
        left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
        point = self.grid_point((x-left)/scale, (y-top)/scale)
        state = gesture.get_current_event_state() if gesture is not None else Gdk.ModifierType(0)
        if self.active_tool == 'Polygon' and self.polygon and (state & Gdk.ModifierType.SHIFT_MASK):
            point = constrain_angle(self.polygon[-1], point)
        if max(map(abs, point)) > editor_model.SHAPE_LIMIT:
            return
        curve = self.active_tool == "Curve"
        if presses >= 2:
            if len(self.polygon) >= 2:
                self.finish_polygon(closed=False)
            return
        if len(self.polygon) >= 3 and math.dist(point, self.polygon[0]) <= (6 if curve else 7) / scale:
            self.finish_polygon()
            return
        if not self.polygon or self.polygon[-1] != point:
            self.polygon.append(point)
        self.canvas.queue_draw()

    def finish_polygon(self, *, closed=True):
        if len(set(self.polygon)) < (3 if closed else 2):
            self.show_message("Place at least three points to close the outline." if closed
                              else "Place at least two points to draw a line.")
            return
        try:
            points = tuple(self.polygon)
            nodes = (path_edit.from_clicks(points, closed=closed) if self.active_tool == 'Curve'
                     else path_edit.Nodes(points, (), closed))
            shape = path_edit.to_shape(nodes, Shape("Path", action=self.selected_draw_action()))
        except ValueError as error:
            self.show_message(str(error), level="warning")
            return
        self.polygon.clear()
        self.commit(self.project.shapes + (shape,), (len(self.project.shapes),))

    def grid_point(self, x, y):
        if self.snap.get_active():
            spacing = self.grid_spacing.get_value()
            x, y = round(x / spacing) * spacing, round(y / spacing) * spacing
        return round(x, 4), round(y, 4)

    def drag_begin(self, gesture, x, y):
        self.canvas.grab_focus()
        raw_x, raw_y = x, y
        left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
        x, y = (x-left)/scale, (y-top)/scale
        mode = 'Hand' if self.space_pan else self.active_tool
        if self.tracing_area:
            self.drag = Drag('trace-area', x, y, scale)
            return
        if gtk_rhinestone.takes(self, raw_x, raw_y):       # pick_polygon_point places it
            return
        if self.begin_guide(raw_x, raw_y, x, y, scale, mode):
            return
        if mode == 'Measure':
            self.measurement = ((x, y), (x, y))
            self.drag = Drag('measure', x, y, scale)
            self.refresh_measurement()
            self.canvas.queue_draw()
            return
        if mode == 'Eyedropper':
            source = next((index for index in reversed(range(len(self.project.shapes)))
                           if editor_model.shown(self.project, self.project.shapes[index])
                           and editor_model.hit(self.project.shapes[index], (x, y), 5 / scale)), None)
            self.transfer_properties(source)
            return
        if mode == 'Knife':
            self.knife = None
            self.drag = Drag('knife', x, y, scale)
            return
        if mode == 'Eraser':
            self.eraser_stroke = [(x, y)]
            self.drag = Drag('erase', x, y, scale)
            return
        if mode == 'Hand':
            self.drag = Drag('pan', x, y, scale, start_pan=self.canvas.pan)
            return
        if mode == 'Zoom':
            state = gesture.get_current_event_state()
            factor = 0.8 if state & Gdk.ModifierType.ALT_MASK else 1.25
            self.canvas.zoom_by(factor, self.canvas.pointer)
            return
        if mode == 'Type':
            for index in reversed(range(len(self.project.shapes))):
                shape = self.project.shapes[index]
                if editor_model.shown(self.project, shape) and shape.text and editor_model.hit(shape, (x, y), 5 / scale):
                    self.set_selection((index,))
                    self.text_dialog()
                    return
            self.set_selection(())
            self.text_dialog(at=self.grid_point(x, y))
            return
        if mode in ('Polygon', 'Curve'):
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        if mode == 'Point Edit':
            self.begin_point_edit(x, y, scale)
            return
        if mode != 'Select' and mode not in TRANSFORM_MODES:
            if not (-editor_model.SHAPE_LIMIT <= x <= editor_model.SHAPE_LIMIT
                    and -editor_model.SHAPE_LIMIT <= y <= editor_model.SHAPE_LIMIT):
                return
            start = self.grid_point(x, y)
            self.drawing = True
            self.drag = Drag(mode, x, y, scale, points=[start])
            return

        extend = mode != 'Rotate' and bool(gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK)
        indices = self.selected_indices()
        if self.rotation_center and math.dist(self.rotation_center, (x, y)) <= 7 / scale:
            self.drag = Drag('center', x, y, scale, indices)
            self.canvas.set_cursor_from_name('grabbing')
            return
        handle = rotation_handle(self.project.shapes, indices, scale) if mode in ('Select', *TRANSFORM_MODES) else None
        scale_anchor = handle.opposite_corner((x, y)) if handle and mode in HANDLE_SCALE_MODES else None
        if handle and mode in HANDLE_ROTATE_MODES and handle.hit((x, y)):
            if self.refuse_locked(indices):
                return
            self.drag = Drag('rotate', x, y, scale, indices, rotation=handle)
            self.canvas.set_cursor_from_name('grabbing')
            return
        corner = radius_handle(self.project.shapes, indices) if mode in HANDLE_SCALE_MODES else None
        if corner and math.dist(corner, (x, y)) <= 6 / scale:
            if self.refuse_locked(indices):
                return
            self.drag = Drag('radius', x, y, scale, indices)
            self.canvas.set_cursor_from_name('grabbing')
            return
        wrap = text_box.wrap_handle(self.project.shapes, indices, scale) if mode in HANDLE_SCALE_MODES else None
        if wrap and math.dist(wrap.point, (x, y)) <= 8 / scale:
            if self.refuse_locked(indices):
                return
            self.drag = Drag('wrap', x, y, scale, indices)
            self.canvas.set_cursor_from_name('grabbing')
            return
        if scale_anchor is not None:
            if self.refuse_locked(indices):
                return
            self.drag = Drag('scale', x, y, scale, indices, scale_anchor=scale_anchor)
            self.canvas.set_cursor_from_name('grabbing')
            return
        side = handle.side_at((x, y)) if handle and mode in HANDLE_SCALE_MODES else None
        if side is not None:
            if self.refuse_locked(indices):
                return
            self.drag = Drag('stretch', x, y, scale, indices, scale_anchor=side)
            self.canvas.set_cursor_from_name('grabbing')
            return
        for index in reversed(range(len(self.project.shapes))):
            shape = self.project.shapes[index]
            if editor_model.shown(self.project, shape) and editor_model.hit(shape, (x, y), 5 / scale):
                members = set(editor_model.group_members(self.project.shapes, index))
                if extend:
                    chosen = set(indices)
                    self.set_selection(sorted(chosen - members if members <= chosen else chosen | members))
                elif not members <= set(indices):
                    self.set_selection(tuple(sorted(members)))
                selected = self.selected_indices()
                if editor_model.has_locked(self.project.shapes, selected, self.project.layers):
                    self.show_message(editor_model.LOCKED_MESSAGE, level='warning')
                    return
                if mode == 'Rotate':
                    rotation = rotation_handle(self.project.shapes, selected, scale)
                    if rotation:
                        self.drag = Drag('rotate', x, y, scale, selected, rotation=rotation)
                        self.canvas.set_cursor_from_name('grabbing')
                elif mode != 'Scale':
                    self.drag = Drag('move', x, y, scale, selected)
                return
        if not extend:
            self.set_selection(())
        self.drag = Drag('marquee', x, y, scale, indices if extend else ())

    def begin_point_edit(self, x, y, scale):
        position = (x, y)
        indices = self.selected_indices()
        if len(indices) == 1:
            index = indices[0]
            shape = self.project.shapes[index]
            if editor_model.locked(self.project, shape):
                self.show_message(editor_model.LOCKED_MESSAGE, level='warning')
                return
            if path_edit.editable(shape):
                outline = path_edit.nodes(shape)
                shown = path_edit.adjacent_points(outline, self.active_node(shape))
                distance, kind, point, side = path_edit.nearest_node(outline, position, handle_indices=shown)
                if distance <= 7 / scale:
                    self.selected_node = (shape, point)
                    self.drag = Drag('node', x, y, scale, indices, node=(outline, kind, point, side))
                    self.refresh_tool_hint()
                    self.canvas.queue_draw()
                    return
                try:
                    added, point = path_edit.insert_point(outline, position, 5 / scale)
                    edited = path_edit.to_shape(added, shape)
                except ValueError:
                    pass
                else:
                    shapes = self.project.shapes
                    self.draft = replace(self.project, shapes=shapes[:index] + (edited,) + shapes[index + 1:])
                    self.drag = Drag('node', x, y, scale, indices, node=(added, 'point', point, None))
                    self.canvas.queue_draw()
                    return
        self.selected_node = None
        for index in reversed(range(len(self.project.shapes))):
            shape = self.project.shapes[index]
            if editor_model.shown(self.project, shape) and path_edit.editable(shape) and editor_model.hit(shape, position, 5 / scale):
                self.set_selection((index,))
                break
        self.refresh_tool_hint()
        self.canvas.queue_draw()

    def selected_draw_action(self):
        if hasattr(self, 'new_action'):
            idx = self.new_action.get_selected()
            if 0 <= idx < len(ACTIONS):
                return ACTIONS[idx]
        return 'Cut'

    def draw_shape(self, drag, x, y, *, final=False, shift=False, alt=False):
        action = self.selected_draw_action()
        start = drag.points[0]
        end = self.grid_point(x, y)
        if drag.mode in ("Freehand", "Smooth Freehand"):
            if end != drag.points[-1]:
                drag.points.append(end)
            if len(drag.points) < 2:
                return None
            if drag.mode == "Smooth Freehand":
                made = path_edit.smooth_freehand(drag.points, drag.scale, final=final)
                return replace(made, action=action) if made else None
            points = tuple(drag.points)
            closed = final and len(points) > 3 and math.dist(points[0], points[-1]) <= 8 / drag.scale
            if closed:
                points = points[:-1]
            nodes = path_edit.Nodes(points, (), closed and len(set(points)) >= 3)
            return path_edit.to_shape(nodes, Shape("Path", action=action))
        if drag.mode == "Line":
            if shift:
                end = constrain_angle(start, end)
            return Shape("Line", *start, end[0] - start[0], end[1] - start[1], action=action) if end != start else None
        if drag.mode == "Arc":
            if min(abs(end[0] - start[0]), abs(end[1] - start[1])) < 0.1:
                return None
            return path_edit.to_shape(path_edit.arc(start, end), Shape("Path", action=action))
        if drag.mode == "Regular Polygon":
            made = path_edit.draw_regular_polygon(start, end, self.sides.get_value_as_int(), shift=shift, alt=alt)
            return replace(made, action=action) if made else None
        dx, dy = end[0] - start[0], end[1] - start[1]
        if shift:
            side = max(abs(dx), abs(dy))
            dx, dy = math.copysign(side, dx or 1), math.copysign(side, dy or 1)
        if alt:
            left, top, w, h = start[0] - abs(dx), start[1] - abs(dy), 2 * abs(dx), 2 * abs(dy)
        else:
            left, top, w, h = min(start[0], start[0] + dx), min(start[1], start[1] + dy), abs(dx), abs(dy)
        if min(w, h) < 0.1:
            return None
        radius = self._from_unit(self.shape_radius.get_value()) if drag.mode == 'Rounded rectangle' else 3
        return Shape(drag.mode, left, top, w, h, radius=radius, action=action)

    def begin_guide(self, raw_x, raw_y, x, y, scale, mode):
        """Studio's guides: press in a ruler and drag one out, or grab one on
        the page where no object is under the pointer."""
        band = self.canvas.RULER_BAND if self.show_rulers.get_active() else 0
        if band and (raw_y <= band) != (raw_x <= band):
            self.drag = Drag('guide', x, y, scale, points=[None, 'h' if raw_y <= band else 'v', raw_x, raw_y])
            return True
        if mode != 'Select' or not self.show_guides.get_active():
            return False
        index = design_tools.guide_at(self.project.guides, (x, y), 4 / scale)
        if index is None or any(editor_model.shown(self.project, shape) and editor_model.hit(shape, (x, y), 5 / scale)
                                for shape in self.project.shapes):
            return False
        self.drag = Drag('guide', x, y, scale, points=[index, self.project.guides[index][0], raw_x, raw_y])
        return True

    def drag_update(self, gesture, dx, dy, *, final=False):
        drag = self.drag
        if drag is not None and drag.mode == 'guide':
            orient = drag.points[1]
            self.guide_preview = (orient, drag.y + dy / drag.scale if orient == 'h' else drag.x + dx / drag.scale)
            self.canvas.queue_draw()
            return
        if drag is None or (self.draft is None and abs(dx) + abs(dy) < 2):
            return
        x, y = drag.x + dx / drag.scale, drag.y + dy / drag.scale
        base = self.history.current
        if drag.mode == 'measure':
            self.measurement = ((drag.x, drag.y), (x, y))
            self.refresh_measurement()
        elif drag.mode == 'center':
            self.rotation_center = self.grid_point(x, y)
        elif drag.mode == 'knife':
            state = gesture.get_current_event_state() if gesture is not None else Gdk.ModifierType(0)
            start, end = (drag.x, drag.y), (x, y)
            self.knife = (start, constrain_angle(start, end) if state & Gdk.ModifierType.SHIFT_MASK else end)
        elif drag.mode == 'erase':
            self.eraser_stroke.append((x, y))
        elif drag.mode == 'pan':
            self.canvas.pan = drag.start_pan[0] + dx, drag.start_pan[1] + dy
        elif drag.mode in ('marquee', 'trace-area'):
            self.marquee = geometry.Rect(min(drag.x, x), min(drag.y, y),
                                         abs(x - drag.x), abs(y - drag.y))
        elif drag.mode == 'node':
            index = drag.indices[0]
            outline, kind, point, side = drag.node
            anchor = outline.points[point] if kind == 'point' else outline.handles[point][side]
            target = self.grid_point(anchor[0] + dx / drag.scale, anchor[1] + dy / drag.scale)
            moved = (path_edit.move_point(outline, point, target) if kind == 'point'
                     else path_edit.move_handle(outline, point, side, target))
            if final and kind == 'point' and point in (0, len(outline.points) - 1):
                joined = path_edit.join_ends(moved, 6 / drag.scale)
                if joined is not None:
                    moved = joined
                    drag.node = (outline, kind, 0, side)
            try:
                edited = path_edit.to_shape(moved, base.shapes[index])
            except ValueError as error:
                self.draft = None
                if final:
                    self.show_message(str(error), level='warning')
            else:
                self.draft = replace(base, shapes=base.shapes[:index] + (edited,) + base.shapes[index + 1:])
        elif drag.mode == 'rotate':
            state = gesture.get_current_event_state() if gesture is not None else Gdk.ModifierType(0)
            snap = bool(state & Gdk.ModifierType.SHIFT_MASK)
            center = self.rotation_center or drag.rotation.center
            if self.rotation_center is not None:
                angle = design_tools.turn_angle(center, (drag.x, drag.y), (x, y), snap=snap)
            else:
                angle = drag.rotation.angle((drag.x, drag.y), (x, y), snap=snap)
            if angle is not None:
                try:
                    rotated = editor_model.rotate_selection(base.shapes, drag.indices, angle, center=center)
                except ValueError:
                    self.draft, drag.angle = None, 0
                else:
                    self.draft, drag.angle = replace(base, shapes=rotated), angle
        elif drag.mode == 'stretch':
            anchor, axis = drag.scale_anchor
            try:
                stretched = path_edit.stretch_selection(base.shapes, drag.indices, anchor, axis,
                                                        stretch_factor((drag.x, drag.y), (x, y), anchor, axis))
            except ValueError:
                self.draft = None
            else:
                self.draft = replace(base, shapes=stretched)
        elif drag.mode == 'radius':
            index = drag.indices[0]
            shapes = list(base.shapes)
            shapes[index] = replace(shapes[index], radius=radius_at(shapes[index], (x, y)))
            self.draft = replace(base, shapes=tuple(shapes))
        elif drag.mode == 'wrap':
            index = drag.indices[0]
            try:
                wrapped = text_box.dragged(base.shapes[index], (drag.x, drag.y), (x, y))
            except ValueError:
                self.draft = None
            else:
                self.draft = replace(base, shapes=(*base.shapes[:index], wrapped, *base.shapes[index + 1:]))
        elif drag.mode == 'scale':
            factor = scale_from_corner((drag.x, drag.y), (x, y), drag.scale_anchor)
            try:
                scaled = editor_model.scale_selection(base.shapes, drag.indices, drag.scale_anchor, factor)
            except ValueError:
                self.draft = None
            else:
                self.draft = replace(base, shapes=scaled)
        elif drag.mode == 'move':
            if drag.indices:
                anchor = base.shapes[drag.indices[0]]
                ax = anchor.x + dx / drag.scale
                ay = anchor.y + dy / drag.scale
                ax, ay = self.grid_point(ax, ay)
                mx, my = ax - anchor.x, ay - anchor.y
                if self.smart_snap.get_active():
                    mx, my = editor_model.snap_move(base.shapes, drag.indices, mx, my, base.width, base.height, 6 / drag.scale,
                                                          hidden=editor_model.hidden_layers(base))
                shapes = editor_model.move(base.shapes, drag.indices, mx, my)
                self.draft = replace(base, shapes=shapes)
        else:
            limit = editor_model.SHAPE_LIMIT
            try:
                state = gesture.get_current_event_state() if gesture is not None else Gdk.ModifierType(0)
                shape = self.draw_shape(drag, x, y, final=final,
                                        shift=bool(state & Gdk.ModifierType.SHIFT_MASK),
                                        alt=bool(state & Gdk.ModifierType.ALT_MASK))
            except ValueError:
                shape = None
            valid = shape is not None and max(abs(shape.x), abs(shape.y), abs(shape.width),
                                              abs(shape.height)) <= limit
            self.draft = replace(base, shapes=base.shapes + (shape,)) if valid else None
        self.canvas.queue_draw()

    def drag_end(self, gesture, dx, dy):
        if self.drag is None:
            return
        if self.drag.mode == 'guide':
            drag, self.drag, self.guide_preview = self.drag, None, None
            index, orient, raw_x, raw_y = drag.points
            band = self.canvas.RULER_BAND if self.show_rulers.get_active() else 0
            on_ruler = band and ((raw_y + dy) <= band if orient == 'h' else (raw_x + dx) <= band)
            position = -1.0 if on_ruler else (drag.y + dy / drag.scale if orient == 'h' else drag.x + dx / drag.scale)
            project = self.project
            guides = design_tools.place_guide(project.guides, index, orient, position, project.width, project.height)
            if guides != project.guides:
                self.show_guides.set_active(True)
                self.history.commit(replace(project, guides=guides))
                self.refresh_objects(self.selected_indices())
            self.canvas.queue_draw()
            return
        if dx or dy or self.drag.mode in ('rotate', 'scale', 'Freehand', 'Smooth Freehand', 'knife', 'erase'):
            self.drag_update(gesture, dx, dy, final=True)
        if self.drag.mode == 'knife':
            line = self.knife
            self.cancel_drag()
            if line:
                self.knife_slice(*line)
            return
        if self.drag.mode == 'erase':
            stroke = list(self.eraser_stroke)
            self.cancel_drag()
            self.erase_stroke(stroke)
            return
        if self.drag.mode == 'center':
            self.cancel_drag()
            self.canvas.queue_draw()
            return
        if self.drag.mode == 'trace-area':
            box = self.marquee
            shape = self.traced_image()
            self.cancel_drag()
            self.tracing_area = False
            self.canvas.set_cursor_from_name('default')
            if shape is None or box is None or not box.w or not box.h:
                self.show_message('Select one placed image, then drag over the part to trace.', level='warning')
            else:
                self.trace_area = sticker_trace.area_from_box(shape, (box.x, box.y, box.x + box.w, box.y + box.h))
                self.refresh_status()
            self.canvas.queue_draw()
            return
        indices = self.selected_indices()
        if self.marquee is not None:
            region = self.marquee
            selected = set(self.drag.indices)
            for i, shape in enumerate(self.project.shapes):
                # Skip hidden or locked objects and layers so a marquee drag does not lock selection edits.
                if (editor_model.shown(self.project, shape) and not editor_model.locked(self.project, shape)
                        and editor_model.touched(shape, region.x, region.y, region.x2, region.y2)):
                    selected.update(editor_model.group_members(self.project.shapes, i))
            indices = tuple(sorted(selected))
        if self.draft is not None:
            if self.drawing:
                indices = (len(self.draft.shapes) - 1,)
            if self.drag.node:
                index = self.drag.indices[0]
                self.selected_node = (self.draft.shapes[index], self.drag.node[2])
            self.history.commit(self.draft)
            self.cancel_drag()
            self.refresh_objects(indices)
        else:
            self.cancel_drag()
            self.set_selection(indices)

    def drop_drag(self):
        """Forget the drag in progress and its draft."""
        if self.drag and self.drag.mode in ('rotate', 'scale', 'stretch', 'radius', 'wrap', 'center'):
            self.refresh_cursor()
        self.drag = self.draft = self.marquee = self.knife = None
        self.eraser_stroke = []
        self.drawing = False

    def cancel_drag(self, *_args):
        self.drop_drag()
        self.select_shape()

    def active_node(self, shape):
        if self.selected_node and self.selected_node[0] is shape:
            return self.selected_node[1]
        return None

    def build_canvas_context_menu(self):
        menu = Gio.Menu()
        clipboard_section = Gio.Menu()
        for label, action in (
                ('Cut', 'cut'),
                ('Copy', 'copy'),
                ('Paste', 'paste'),
                ('Paste in Front', 'paste-front'),
                ('Duplicate', 'duplicate'),
                ('Delete', 'delete'),
        ):
            clipboard_section.append(label, f'design.{action}')
        menu.append_section(None, clipboard_section)

        object_section = Gio.Menu()
        object_section.append('Group', 'design.group')
        object_section.append('Ungroup', 'design.ungroup')
        arrange = Gio.Menu()
        for label, action in (
                ('Bring to Front', 'front'),
                ('Bring Forward', 'forward'),
                ('Send Backward', 'backward'),
                ('Send to Back', 'back'),
        ):
            arrange.append(label, f'design.{action}')
        object_section.append_submenu('Arrange', arrange)
        object_section.append('Lock / Unlock', 'design.toggle-lock')
        object_section.append('Convert to Path', 'design.convert')
        object_section.append('Detach Lines', 'design.detach-lines')
        indices = self.selected_indices()
        if len(indices) == 1 and self.project.shapes[indices[0]].text:
            object_section.append('Edit Text…', 'design.text')
        menu.append_section(None, object_section)
        return menu

    def open_canvas_context(self, x, y):
        left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
        hit_index = self.shape_at((x - left) / scale, (y - top) / scale, scale)
        if hit_index is not None and hit_index not in self.selected_indices():
            self.set_selection(tuple(sorted(editor_model.group_members(self.project.shapes, hit_index))))
        previous = getattr(self, '_canvas_context_menu', None)
        if previous is not None and previous.get_parent() is self.canvas:
            previous.popdown()
        anchor = Gdk.Rectangle()
        anchor.x, anchor.y, anchor.width, anchor.height = int(x), int(y), 1, 1
        menu = Gtk.PopoverMenu.new_from_model(self.build_canvas_context_menu())
        menu.set_parent(self.canvas)
        menu.set_pointing_to(anchor)
        menu.set_has_arrow(False)
        menu.connect('closed', lambda widget: widget.unparent())
        self._canvas_context_menu = menu
        menu.popup()
        return menu

    def point_context(self, _gesture, _count, x, y):
        if self.active_tool == 'Point Edit':
            indices = self.selected_indices()
            if len(indices) == 1:
                shape = self.project.shapes[indices[0]]
                if path_edit.editable(shape):
                    left, top, scale = self.canvas.viewport(self.canvas.get_width(), self.canvas.get_height())
                    point = ((x - left) / scale, (y - top) / scale)
                    outline = path_edit.nodes(shape)
                    distance, _, index, _ = path_edit.nearest_node(outline, point, handle_indices=())
                    if distance <= 7 / scale:
                        self.selected_node = (shape, index)
                        self.refresh_tool_hint()
                        self.canvas.queue_draw()
                        anchor = Gdk.Rectangle()
                        anchor.x, anchor.y, anchor.width, anchor.height = int(x), int(y), 1, 1
                        menu = Gtk.PopoverMenu.new_from_model(self.point_menu_items)
                        menu.set_parent(self.canvas)
                        menu.set_pointing_to(anchor)
                        menu.connect('closed', lambda widget: widget.unparent())
                        menu.popup()
                        return
        self.open_canvas_context(x, y)

    def point_action(self, action):
        if self.active_tool != 'Point Edit' or self.drag is not None:
            return
        indices = self.selected_indices()
        if len(indices) != 1 or self.refuse_locked(indices):
            return
        index = indices[0]
        shapes = self.project.shapes
        shape = shapes[index]
        if not path_edit.editable(shape):
            return
        if action == 'Simplify':
            self.convert_selection(True)
            return
        point = self.active_node(shape)
        if point is None:
            return
        try:
            pieces, chosen = path_edit.edit_point(shape, path_edit.nodes(shape), point, action)
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return
        self.selected_node = (pieces[0], chosen)
        self.commit(shapes[:index] + pieces + shapes[index + 1:], indices)

    def point_key(self, indices, key, arrows):
        cycle = key in (Gdk.KEY_bracketleft, Gdk.KEY_bracketright)
        delete = key in (Gdk.KEY_Delete, Gdk.KEY_BackSpace)
        if len(indices) != 1 or not (cycle or delete or key in arrows):
            return False
        index = indices[0]
        shapes = self.project.shapes
        shape = shapes[index]
        if not path_edit.editable(shape):
            return False
        outline = path_edit.nodes(shape)
        current = self.active_node(shape)
        if cycle:
            direction = 1 if key == Gdk.KEY_bracketright else -1
            current = path_edit.step_point(current, len(outline.points), direction)
            self.selected_node = (shape, current)
        elif current is None:
            return not delete
        else:
            if self.refuse_locked((index,)):
                return True
            try:
                if delete:
                    edited = path_edit.to_shape(path_edit.delete_point(outline, current), shape)
                    current = path_edit.after_delete(outline, current)
                else:
                    dx, dy = arrows[key]
                    step = self.grid_spacing.get_value() if self.snap.get_active() else 1
                    edited = path_edit.nudge_point(shape, outline, current, dx * step, dy * step)
            except ValueError as error:
                self.show_message(str(error), level='warning')
                return True
            self.selected_node = (edited, current)
            self.commit(shapes[:index] + (edited,) + shapes[index + 1:], indices)
            outline = path_edit.nodes(edited)
        self.canvas.reveal_point(outline.points[current])
        self.refresh_tool_hint()
        self.canvas.queue_draw()
        return True

    def canvas_key(self, _controller, key, _code, state):
        if key == Gdk.KEY_space and not (state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)):
            if self.drag is None:
                self.space_pan = True
                self.refresh_cursor()
            return True
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        indices = self.selected_indices()
        arrows = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
                  Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1)}
        if key == Gdk.KEY_Escape and gtk_rhinestone.stop(self):
            return True
        if key == Gdk.KEY_Escape:
            in_progress = bool(self.drag is not None or self.polygon)
            self.cancel_drag()
            self.polygon.clear()
            if self.measurement is not None:
                self.measurement = None
                self.refresh_measurement()
                self.canvas.queue_draw()
            elif in_progress:
                self.canvas.queue_draw()
            else:
                self.set_selection(())
                self.tool.set_selected(0)
        elif self.drag is not None and self.drag.mode in ('rotate', 'scale', 'node'):
            return True
        elif self.active_tool == 'Point Edit' and not (state & (
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK
        )) and self.point_key(indices, key, arrows):
            return True
        elif self.active_tool in ('Polygon', 'Curve') and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.finish_polygon(closed=False)
        elif not (state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)) and Gdk.keyval_to_upper(key) == Gdk.KEY_O:
            self.set_rotation_center(self.rotation_center is None)
        elif not (state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)) and (
                tool_index := TOOL_KEYS.get(Gdk.keyval_to_upper(key))) is not None:
            self.tool.set_selected(tool_index)
        elif ctrl and not state & (Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK) and key in (
                Gdk.KEY_x, Gdk.KEY_c, Gdk.KEY_v, Gdk.KEY_f):
            # Silhouette's keys: Ctrl+F pastes in front.
            if key in (Gdk.KEY_x, Gdk.KEY_c):
                self.copy(cut=key == Gdk.KEY_x)
            else:
                self.paste(in_front=key == Gdk.KEY_f)
        elif ctrl and state & Gdk.ModifierType.SHIFT_MASK and key in (Gdk.KEY_v, Gdk.KEY_V):
            self.paste(in_front=True)
        elif ctrl and key in (Gdk.KEY_a, Gdk.KEY_A):
            if state & Gdk.ModifierType.SHIFT_MASK:
                self.set_selection(())
            else:
                self.set_selection(i for i, shape in enumerate(self.project.shapes)
                                   if editor_model.selectable(self.project, shape))
        elif ctrl and key in (Gdk.KEY_bracketright, Gdk.KEY_braceright):
            self.arrange('front') if state & Gdk.ModifierType.SHIFT_MASK else self.reorder(1)
        elif ctrl and key in (Gdk.KEY_bracketleft, Gdk.KEY_braceleft):
            self.arrange('back') if state & Gdk.ModifierType.SHIFT_MASK else self.reorder(-1)
        elif ctrl and key in (Gdk.KEY_g, Gdk.KEY_G):
            self.group_selected(release=bool(state & Gdk.ModifierType.SHIFT_MASK))
        elif ctrl and key == Gdk.KEY_d:
            self.duplicate_shape(None)
        elif ctrl and key in (Gdk.KEY_z, Gdk.KEY_Z):
            # Shift tells Redo from Undo, not the keyval's case: Caps Lock turns z into Z.
            self.change_history(self.history.redo if state & Gdk.ModifierType.SHIFT_MASK else self.history.undo)
        elif ctrl and key in (Gdk.KEY_y, Gdk.KEY_Y):   # Ctrl+Y as a second key for Redo
            self.change_history(self.history.redo)
        elif key == Gdk.KEY_F2 and len(indices) == 1:
            self.rename_object()
        elif key in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) and indices:
            self.delete_shape(None)
        elif key in arrows and indices:
            if self.refuse_locked(indices):
                return True
            distance = self.grid_spacing.get_value() if self.snap.get_active() else 1
            dx, dy = arrows[key]
            self.commit(editor_model.move(self.project.shapes, indices, dx * distance, dy * distance), indices)
        else:
            return False
        return True

    def objects_key(self, _controller, key, _code, state):
        """Allow standard object editing shortcuts when focus is in the Layers list."""
        focus = self.parent.get_focus() if hasattr(self.parent, 'get_focus') else None
        if isinstance(focus, (Gtk.Editable, Gtk.TextView)):
            return False
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        indices = self.selected_indices()
        if ctrl and not (state & Gdk.ModifierType.ALT_MASK):
            if key in (Gdk.KEY_x, Gdk.KEY_c):
                self.copy(cut=key == Gdk.KEY_x)
            elif key in (Gdk.KEY_v, Gdk.KEY_V, Gdk.KEY_f):
                self.paste(in_front=shift or key == Gdk.KEY_f)
            elif key in (Gdk.KEY_a, Gdk.KEY_A):
                if shift:
                    self.set_selection(())
                else:
                    self.set_selection(i for i, shape in enumerate(self.project.shapes)
                                       if editor_model.selectable(self.project, shape))
            elif key in (Gdk.KEY_g, Gdk.KEY_G):
                self.group_selected(release=shift)
            elif key in (Gdk.KEY_d, Gdk.KEY_D):
                self.duplicate_shape(None)
            elif key in (Gdk.KEY_z, Gdk.KEY_Z):
                self.change_history(self.history.redo if shift else self.history.undo)
            elif key in (Gdk.KEY_y, Gdk.KEY_Y):
                self.change_history(self.history.redo)
            elif key in (Gdk.KEY_bracketright, Gdk.KEY_braceright):
                self.arrange('front') if shift else self.reorder(1)
            elif key in (Gdk.KEY_bracketleft, Gdk.KEY_braceleft):
                self.arrange('back') if shift else self.reorder(-1)
            else:
                return False
            return True
        if key in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) and indices:
            self.delete_shape(None)
            return True
        if key == Gdk.KEY_F2 and len(indices) == 1:
            self.rename_object()
            return True
        return False

    def confirm_discard(self, continuation, canceled=None, saving=None):
        if not self.dirty:
            continuation()
            return
        alert = Adw.AlertDialog(heading=f'Save changes to {self.document.name}?')
        alert.add_response('cancel', 'Cancel')
        alert.add_response('discard', 'Discard')
        alert.add_response('save', 'Save')
        alert.set_response_appearance('discard', Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)
        alert.set_default_response('save')
        alert.set_close_response('cancel')

        def respond(_dialog, response):
            if response == 'save':
                if saving is not None:
                    # Nothing tells us when a save is canceled in its file chooser, so whatever
                    # asked must not wait on it, nor stay usable beside the chooser.
                    saving()
                self.save(None, continuation=continuation)
            elif response == 'discard':
                continuation()
            elif canceled is not None:
                canceled()

        alert.connect('response', respond)
        alert.present(self.parent)

    def back_to(self, document):
        """Before a file dialog's answer is used: the design it was opened from, which some desktops let the
        person leave while the dialog is up. False if that design has been closed."""
        if document not in self.designs:
            self.show_message('That design was closed.', level='warning')
            return False
        self.show_design(document)
        return True

    def folder_dialog(self, title, callback, *, parent=None):
        document = self.document
        dialog = Gtk.FileDialog(title=title, initial_folder=Gio.File.new_for_path(str(config.save_folder())))

        def finish(d, result):
            try:
                folder = d.select_folder_finish(result).get_path()
            except GLib.Error:
                return
            if folder is None:
                self.show_message('Choose a local folder.', level='warning')
                return
            config.remember_save_folder(Path(folder) / 'sheet')
            if self.back_to(document):
                callback(Path(folder))

        dialog.select_folder(parent or self.parent, None, finish)

    def file_dialog(self, title, callback, *, filters=(), save_name=None, parent=None):
        document = self.document
        dialog = Gtk.FileDialog(title=title)
        if filters:
            file_filter = Gtk.FileFilter()
            for pattern in filters:
                file_filter.add_pattern(pattern)
            store = Gio.ListStore.new(Gtk.FileFilter)
            store.append(file_filter)
            dialog.set_filters(store)
        if save_name:
            dialog.set_initial_name(save_name)
            # Designs start in Cutline's folder; sheets and exports in the last
            # folder saved to, else Downloads.
            is_design = save_name.endswith('.scc-template')
            folder = config.design_folder() if is_design else config.save_folder()
            dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))

        def finish(d, result):
            try:
                file = (d.save_finish(result) if save_name else d.open_finish(result))
                filename = file.get_path()
                if filename is None:
                    raise ValueError('Choose a local file.')
                if save_name and not is_design:
                    config.remember_save_folder(filename)
                if self.back_to(document):
                    callback(Path(filename))
            except GLib.Error:
                return
            except (OSError, ValueError) as error:
                self.show_message(str(error), level='warning')

        (dialog.save if save_name else dialog.open)(parent or self.parent, None, finish)

    def load_vector(self, path, opened, page=None):
        try:
            drawing = importer.load(path, page=page)
            opened(drawing)
        except importer.InkscapePageRequired as error:
            choose_inkscape_page(self.parent, path, error.count,
                                 lambda page: self.load_vector(path, opened, page), error.kind)
        except (OSError, ValueError) as error:
            self.show_message(str(error), level='warning')

    def open_file(self, _button=None):
        """File › Open…: a design to edit. While Send is on view it is Send's Open…, which also
        takes a cut file for Send and a printed sheet."""
        if self.sending() and self.open_for_send is not None:
            self.open_for_send()
        else:
            self.open_project(None)

    def open_project(self, _button):
        self.file_dialog('Open Design', self.open_path, filters=('*.scc-template', '*.2mf', '*.2MF', '*.svg', '*.SVG',
                         '*.dxf', '*.DXF', '*.gsd', '*.GSD', '*.studio3', '*.STUDIO3', '*.pdf', '*.PDF', '*.ai', '*.AI', '*.eps', '*.EPS',
                         '*.stencilcraft', '*.STENCILCRAFT', *sources.EMBROIDERY_PATTERNS))

    def open_path(self, path):
        if (opened := self.designs.holding(path)) is not None:
            self.show_design(opened)
            self.show_message(open_designs.already_open(path.name))
            return
        native_project = path.suffix.lower() == '.scc-template'
        package, package_note = None, ''
        if path.suffix.lower() == '.2mf':
            package = twomf.read(path)
            names = twomf.install_all(package, self.cutter.name, path.stem)
            package_note = twomf.cutter_note(package, self.cutter.name)

        def show(project, details=''):
            self.open_document(project, path if native_project else None, path.name)
            gtk_stencilcraft.opened(self, path)
            self.remember_design(path)
            notice = ' '.join(filter(None, (design_text.unavailable_fonts(project) or details, package_note)))
            if notice:
                self.show_message(notice, kind='' if native_project else 'import')

        def vector(drawing):
            shapes, details = editor_model.editable_import(drawing)
            size = drawing.page_size_mm or (self.project.width, self.project.height)
            if not all(1 <= mm <= editor_model.SHAPE_LIMIT for mm in size):
                raise ValueError('Design supports page dimensions from 1 to 1,000 mm.')
            registration, mark_note = editor_model.document_registration(drawing)
            show(editor_model.Project(*size, shapes, registration, mat=self.project.mat),
                 ' '.join(filter(None, (details, mark_note))))

        if package is not None and package.project is not None:
            show(twomf.project_for(package, names))
        elif native_project:
            show(load_project(path, legacy_registration=self.project.registration))
        elif path.suffix.lower() == '.stencilcraft':
            show(*editor_model.open_design(path))
        else:
            self.load_vector(path, vector)

    def files_dropped(self, _target, files, _x, _y):
        paths = [Path(name) for name in (file.get_path() for file in files.get_files()) if name]
        if not paths:
            return False
        # Return before a dialog (a page choice, Save Design?) can open.
        GLib.idle_add(lambda: self.open_dropped(paths) and False)
        return True

    def open_dropped(self, paths):
        """Files dropped on the canvas, opened by the command for each kind."""
        drop = design_tools.sort_drop(paths)
        if drop.refusal:
            self.show_message(drop.refusal, level='warning')
            return
        commands = ([(self.open_path, drop.project)] if drop.project is not None else []) + \
            [(self.import_art_path, path) for path in drop.artwork] + \
            [(self.place_image_path, path) for path in drop.images]
        for command, path in commands:
            try:
                command(path)
            except (OSError, ValueError) as error:
                self.show_message(f'Could not open {path.name}. {error}', level='warning')
        if drop.notice:
            self.show_message(drop.notice, level='warning')

    def open_library(self):
        """Studio's Library: the user's own designs, kept offline."""
        from .gtk_library import LibraryDialog

        self.library_dialog = LibraryDialog(self)
        self.library_dialog.present()

    def refresh_recent_menu(self):
        menu = self.recent_menu
        menu.remove_all()
        recent = config.recent_designs()
        designs = Gio.Menu()
        for path in recent:
            item = Gio.MenuItem.new(path.name, None)
            item.set_action_and_target_value('design.open-recent', GLib.Variant.new_string(str(path)))
            designs.append_item(item)
        menu.append_section(None, designs)
        menu.append_item(menu_item('Clear Recent', 'design.clear-recent'))
        self.menu_actions.lookup_action('clear-recent').set_enabled(bool(recent))

    def remember_design(self, path):
        try:
            config.remember_design(path)
        except OSError:   # Open Recent only: the design itself is already open or saved
            pass
        self.refresh_recent_menu()

    def open_recent(self, path):
        try:
            self.open_path(path)
        except (OSError, ValueError) as error:
            self.show_message(f'Could not open {path.name}. {error}', level='warning')

    def clear_recent(self):
        try:
            config.clear_recent_designs()
        except OSError as error:
            self.show_message(f'Could not clear recent designs. {error}', level='warning')
        self.refresh_recent_menu()

    def save_selection(self):
        """Studio's Save Selection: the selected objects as a new design file;
        the open design keeps its own name and unsaved state."""
        try:
            project = editor_model.selection_project(self.project, self.selected_indices())
        except ValueError as error:
            self.show_message(str(error), level='warning')
            return

        def write(path):
            if path.suffix.lower() != '.scc-template':
                path = path.with_name(path.name + '.scc-template')
            try:
                save_project(path, project)
            except (OSError, ValueError) as error:
                self.show_message(f'Could not save {path.name}. {error}', level='warning')
                return
            self.remember_design(path)
            self.show_message(f"Saved {len(project.shapes)} {'object' if len(project.shapes) == 1 else 'objects'} to {path.name}.")

        self.file_dialog('Save Selection', write, save_name='selection.scc-template')

    def replace_document(self, project, path=None, source=None, *, keep_view=False):
        """Put a design in the open tab, in place of the one there. `keep_view`: the page is the one on
        view already (Send drew its job again), so the zoom and position stay where they are."""
        self._leave_design()
        view = {'zoom': self.document.view['zoom']} if keep_view else {}
        self.designs.replace(Document(project, path, source))
        self.document.view = view
        self._enter_design((0,) if project.shapes else ())

    def open_document(self, project, path=None, source=None):
        """Open a design in a tab of its own, or in the open tab if nobody has touched it."""
        self._leave_design()
        self.designs.add(Document(project, path, source))
        self._enter_design((0,) if project.shapes else ())

    def show_design(self, document):
        """Go to another open design; its undo history, selection, and view are as they were left."""
        if document is self.document:
            return
        self._leave_design()
        self.designs.active = document
        self._enter_design(document.view.get('selection', ()))
        if self.on_tab_chosen is not None:
            self.on_tab_chosen()

    def dialog_open(self):
        """Whether a question or form about the design on screen is up. Shortcuts still arrive behind one."""
        visible = getattr(self.parent, 'get_visible_dialog', None)
        return callable(visible) and visible() is not None

    def step_tab(self, step):
        if not self.dialog_open():
            self.show_design(self.designs.neighbor(step))

    def settle_edits(self):
        """Finish what is being typed or drawn, in the design it belongs to."""
        if self.layer_details.get_visible():
            self.edit_layer(name=self.layer_name.get_text())
            self.layer_details.set_visible(False)
        focus = self.parent.get_focus() if hasattr(self.parent, 'get_focus') else None
        # Not Send's controls, which are in this view too: Send draws an untouched design again as they change.
        if focus is not None and focus.is_ancestor(self.view) and not self.sending():
            spin = focus.get_ancestor(Gtk.SpinButton)
            if spin is not None:
                spin.update()
            label = focus if isinstance(focus, Gtk.EditableLabel) else focus.get_ancestor(Gtk.EditableLabel)
            if label is not None and label.get_editing():
                label.stop_editing(True)
            self.canvas.grab_focus()
        if len(set(self.polygon)) > 1:
            self.finish_polygon(closed=False)

    def _grid_controls(self):
        return ((self.grid_spacing.get_value, self.grid_spacing.set_value),
                (self.grid_divisions.get_value, self.grid_divisions.set_value),
                (self.grid_style.get_selected, self.grid_style.set_selected),
                (self.show_grid.get_active, self.show_grid.set_active),
                (self.snap.get_active, self.snap.set_active),
                (self.smart_snap.get_active, self.smart_snap.set_active))

    def _leave_design(self):
        self.settle_edits()
        self.drop_drag()
        self.polygon.clear()
        self.measurement = self.rotation_center = self.trace_area = self.selected_node = None
        self.refresh_measurement()
        self.notice_bar.set_visible(False)
        self.notice_label.set_text('')
        self.document.view = {'selection': self.selected_indices(), 'zoom': (self.canvas.zoom, self.canvas.pan),
                              'grid': tuple(read() for read, _write in self._grid_controls())}

    def _enter_design(self, selection):
        document = self.document
        for (read, write), value in zip(self._grid_controls(), document.view.get('grid', ())):
            if read() != value:
                write(value)
        # The selection is the one this design had, not a new one that would change its current layer.
        self._layer_selection = tuple(selection)
        if (zoom := document.view.get('zoom')) is None:
            self.fit(None)
        else:
            self.canvas.zoom, self.canvas.pan = zoom
            self.canvas.show_zoom()
        self.refresh_objects(selection)

    def tab_strip(self):
        """A tab for each open design, shown when there are two or more. The canvas is one widget, so the
        pages are empty and the view that holds them stays hidden."""
        self.tab_view = Adw.TabView(visible=False, shortcuts=Adw.TabViewShortcuts.NONE)
        self.design_tabs = Adw.TabBar(view=self.tab_view, autohide=True, expand_tabs=False,
                                      css_classes=['inline'])
        self.design_tabs.update_property([Gtk.AccessibleProperty.LABEL], ['Open designs'])
        self.tab_pages = {}   # document: its Adw.TabPage
        self.syncing_tabs = False
        self.tab_view.connect('notify::selected-page', self._tab_clicked)
        self.tab_view.connect('close-page', self._tab_close_clicked)
        self.tab_view.connect('page-reordered', self._tab_moved)
        self.tab_view.connect('create-window', lambda *_: None)
        strip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        strip.append(self.design_tabs)
        strip.append(self.tab_view)
        return strip

    def refresh_tabs(self):
        designs = self.designs
        previous, self.syncing_tabs = self.syncing_tabs, True
        try:
            for at, document in enumerate(designs):
                if document not in self.tab_pages:
                    self.tab_pages[document] = self.tab_view.insert(Gtk.Box(), at)
            self.tab_view.set_selected_page(self.tab_pages[designs.active])
            for document in [document for document in self.tab_pages if document not in designs]:
                self.tab_view.close_page(self.tab_pages.pop(document))
            for document, label, tip in zip(designs, designs.labels(), designs.tooltips()):
                page = self.tab_pages[document]
                if page.get_title() != label:
                    page.set_title(label)
                page.set_tooltip(GLib.markup_escape_text(tip))
        finally:
            self.syncing_tabs = previous
        for name in ('next-design', 'previous-design'):
            self.menu_actions.lookup_action(name).set_enabled(len(designs) > 1)

    def _tab_document(self, page):
        return next((document for document, own in self.tab_pages.items() if own == page), None)

    def _tab_clicked(self, view, _param):
        document = self._tab_document(view.get_selected_page())
        if not self.syncing_tabs and document is not None:
            self.show_design(document)

    def _tab_moved(self, _view, page, position):
        document = self._tab_document(page)
        if not self.syncing_tabs and document is not None:
            self.designs.move(self.designs.documents.index(document), position)

    def _tab_close_clicked(self, view, page):
        # The tab goes when its design does, which may be after a question.
        view.close_page_finish(page, self.syncing_tabs)
        if not self.syncing_tabs and (document := self._tab_document(page)) is not None:
            self.close_design(document)
        return True

    def close_shown_design(self):
        if not self.dialog_open():
            self.close_design()

    def close_design(self, document=None):
        """Close a tab, asking first if it has unsaved changes. Closing the last one leaves a blank design."""
        document, shown = document or self.document, self.document
        if document is shown:
            self.settle_edits()

        def close():
            if document not in self.designs:
                return
            if len(self.designs) == 1:
                project = self.project
                self.replace_document(editor_model.Project(project.width, project.height, (), project.registration,
                                                           project.mat))
                return
            if document is self.document:
                self._leave_design()
            self.designs.remove(document)
            if shown is not document and shown in self.designs:
                self.show_design(shown)
                self.refresh_tabs()
            else:
                self._enter_design(self.document.view.get('selection', ()))
                if self.on_tab_chosen is not None:
                    self.on_tab_chosen()

        if document.dirty:
            self.show_design(document)   # the question is about the design on screen
            self.confirm_discard(close)
        else:
            close()

    def confirm_close(self, continuation, answered=()):
        """Ask about every design with unsaved changes, one after another, then continue."""
        waiting = [document for document in self.designs.unsaved() if document not in answered]
        if not waiting:
            continuation()
            return
        self.show_design(waiting[0])
        self.confirm_discard(lambda: self.confirm_close(continuation, (*answered, waiting[0])))

    def new_project(self, _button):
        """File > New: the New Document dialog chooses the page."""
        return self.new_document()

    def new_document(self):
        """Show the New Document dialog; Create makes the page it describes."""
        from .gtk_new_document import NewDocumentDialog

        dialog = getattr(self, 'new_document_dialog', None)
        if dialog is None or not dialog.get_visible():
            dialog = NewDocumentDialog(self.parent, self.create_document, unit=self.unit, mat=self.project.mat)
            self.new_document_dialog = dialog
        dialog.present()
        return dialog

    def create_document(self, details):
        """A page from New Document, in a tab of its own, and kept in Recent."""
        dialog, self.new_document_dialog = getattr(self, 'new_document_dialog', None), None
        if dialog is not None:
            dialog.close()
        project = new_document.project_for(details)
        self.open_document(project, source=details.name or None)
        try:
            new_document.remember_page(details.name, project.width, project.height, project.mat,
                                       project.registration is not None, details.layout)
        except OSError as error:
            self.show_message(f'Could not save recent size. {error}', level='warning')

    def source_stem(self):
        """A file name for the unsaved design: its source file's, or the name typed in New Design, which
        may hold a period, a slash, or a Windows drive or path separator."""
        name = self.source_name or ''
        path = Path(name)
        if f'*{path.suffix.lower()}' in sources.OPEN_PATTERNS:
            name = path.stem
        return name.translate(str.maketrans('/\\:', '---')).strip('. ') or 'design'

    def save(self, _button, *, continuation=None):
        if self.project_path is None:
            self.save_as(None, continuation=continuation)
        else:
            self.write_design(self.project_path, continuation)

    def save_as(self, _button, *, continuation=None):
        name = self.project_path.name if self.project_path else f'{self.source_stem()}.scc-template'
        self.file_dialog('Save design project', lambda path: self.write_design(path, continuation),
                         save_name=name)

    def write_design(self, path, continuation):
        if path.suffix.lower() not in ('.scc-template', '.stencilcraft'):
            path = path.with_name(path.name + '.scc-template')
            if path.exists():
                self.show_message(f'Select {path.name} to overwrite it.', level='warning')
                return
        if self.designs.holding(path, besides=self.document) is not None:
            self.show_message(open_designs.path_in_use(path), level='warning')
            return
        try:
            notes = gtk_stencilcraft.save_design(self, path)
        except (OSError, ValueError) as error:
            self.show_message(f'Could not save {path.name}. {error}', level='warning')
            return
        self.project_path = path
        self.saved = self.project
        self.remember_design(path)
        self.refresh_status()
        self.show_message(' '.join([f'Saved {path.name}.', *(notes or ())]))
        if continuation:
            continuation()

    def import_vector(self, _button):
        """One Import… for artwork and images, routed by file type."""
        images = tuple(pattern for suffix in sticker_assets.SUFFIXES for pattern in (f'*{suffix}', f'*{suffix.upper()}'))
        self.file_dialog('Import', lambda path: self.open_dropped([path]),
                         filters=('*.svg', '*.dxf', '*.SVG', '*.DXF', '*.gsd', '*.GSD', '*.studio3', '*.STUDIO3', '*.pdf', '*.PDF',
                                  '*.ai', '*.AI', '*.eps', '*.EPS', '*.stencilcraft', '*.STENCILCRAFT', *sources.EMBROIDERY_PATTERNS, *images))

    def import_art_path(self, path):
        if gtk_stencilcraft.import_design(self, path):
            return

        def opened(drawing):
            shapes, details = editor_model.editable_import(drawing)
            shapes = editor_model.import_as_group(self.project.shapes, shapes)
            start = len(self.project.shapes)
            self.commit(self.project.shapes + shapes, range(start, start + len(shapes)))
            self.show_message(details, kind='import')

        self.load_vector(path, opened)
