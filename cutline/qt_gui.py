"""Qt Widgets frontend for the verified Silhouette desktop workflow."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, replace
import io
from pathlib import Path
import sys
from time import monotonic
import zipfile

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QStyle, QToolButton,
                               QVBoxLayout, QWidget)

from . import (actions, bluetooth, bundle, config, confirmation, corner_test, debug_log, editor_model, geometry, graphtec, importer, job,
               layout_presets, linux_usb, materials, matrix_copy, nest_job, preset_files, presets, regmarks, sheet, sources, starting_guide, template, testcut, toolpath,
               transport, twomf)
from . import calibration as machine_calibration
from .desktop_help import (BLADE_VALUE_TEXT, CALIBRATE, CONTROL_HELP, CUT_PROBLEMS, CUT_SETTINGS, DIAL_IN, MACHINE_CALIBRATION, QUIT_BUSY,
                           OPEN_SHEET, REGISTRATION_PROBLEM, TOOL_PATH_HELP, AFTER_CUTTING, GROUP_HELP,
                           GLOSSARY_TITLE, WEED_VISIBILITY_HELP, CONNECTION_HELP)
from .desktop_help import COLORBLIND_HELP, TEXT_SIZE_HELP, TEXT_SIZE_NAME
from .desktop_help import SCAN_OFFSET_HELP, SCAN_OFFSET_NAMES, SCAN_OFFSET_NOT_SAVED
from .desktop_help import START_SHIFT_HELP, START_SHIFT_NAMES, START_SHIFT_NOT_SAVED
from .design_tools import COMMAND_ICONS
from .holder_settings import HolderSettings, KerfState, for_holder
from . import kerf as kerf_mod, tooling
from .desktop_help import KERF_FROM_BLADE_TEXT, KERF_HELP, KERF_JOIN_LABELS, KERF_NAMES
from .qt_canvas import PREVIEW_MODES, Preview, ToolPathBar
from .qt_controls import (AdaptiveActions, Form, Page, add_hint, SectionColumn, SettingsWheel, StageRow, StatusLine, Tasks, ToastBanner,
                          align_form_labels, apply_theme, button, describe, design_divider, dialog_footer, footer_bar_widget,
                          set_choices, styled_label, themed_icon, workspace_layout, workspace_style)

APP_ID = "io.github.zoro11031.Cutline"
# Design's display units, by the labels its View › Units menu uses.
UNIT_CHOICES = (("mm", "Millimeters (mm)"), ("in", "Inches (in)"))
ARTWORK_FILTER = ("Cut templates (*.svg *.SVG *.dxf *.DXF *.gsd *.GSD *.studio3 *.STUDIO3 *.2mf *.2MF *.stencilcraft *.STENCILCRAFT "
                  f"{' '.join(sources.EMBROIDERY_PATTERNS)})")
from . import cutters
from . import open_designs
from . import send_sections

# Send's sections by window name, and the key their collapsed state is saved under.
SECTION_KEYS = {"Layout": send_sections.LAYOUT, "Sheet": send_sections.SHEET, "Send": send_sections.CUT}
DEVICES = {device.name: device.name.removeprefix("Silhouette ") for device in graphtec.DEVICES}

# Qt widgets use the same field names and units as the job builder.
BLADE_NUMBERS = (
    ("force", "Force", 1, 40, 1, 0), ("speed", "Speed", 1, 30, 1, 0),
    ("passes", "Passes", 1, graphtec.MAX_PASSES, 1, 0), ("depth", "Blade depth", -1, 10, 1, 0),
    ("holder", "Tool Holder", 1, 2, 1, 0), ("acceleration", "Acceleration", -1, 3, 1, 0),
    ("blade_diameter_mm", "Tool Offset (mm)", 0, 2.3, 0.05, 2),
    ("corner_start_mm", "Start Point Overcut (mm)", 0, 0.9, 0.1, 1),
    ("corner_end_mm", "End Point Overcut (mm)", 0, 0.9, 0.1, 1),
    ("overcut_mm", "Seam Overcut (mm)", 0, 1000, 0.1, 2),
)
BLADE_SWITCHES = (
    ("lift_head", "Line Segment Overcut"), ("sharpen_corners", "Point Overcut"), ("track_enhancing", "Track Enhancing"),
    ("interior_first", "Sort Interior Contours First"), ("delicate_media", "Delicate Media Path"),
    ("alternate_direction", "Alternate pass direction"), ("software_overcut", "Software Overcut"),
)
BLADE_CHOICES = (
    ("path_order", "Cut Order Sorting", toolpath.PATH_ORDERS),
    ("pass_order", "Pass order", toolpath.PASS_ORDERS),
)
# The Kerf field's lowest value, shown as "Blade's kerf": no override for this tool holder.
KERF_FROM_BLADE = -0.05
QUICK_NUMBERS = {"force", "speed", "passes", "depth"}
INSET_KEYS = tuple(f"mark_{side}_inset_mm" for side in regmarks.INSET_SIDES)
# In Cut Settings itself, with Line Segment Overcut and Track Enhancing, as in Studio's Modify Settings.
# Acceleration and the other overcuts sit in More Cut Options with the settings people rarely change.
EVERYDAY_NUMBERS = QUICK_NUMBERS


def choose_presets(parent, names):
    """A checklist of *names*, all checked; the checked names, or None when canceled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Export Presets")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Presets to export"))
    checklist = QListWidget()
    for name in names:
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
        checklist.addItem(item)
    layout.addWidget(checklist)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    export = buttons.addButton("Export", QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def checked():
        return [checklist.item(row).text() for row in range(checklist.count())
                if checklist.item(row).checkState() == Qt.CheckState.Checked]

    checklist.itemChanged.connect(lambda _item: export.setEnabled(bool(checked())))
    dialog.resize(360, 420)
    return checked() if dialog.exec() == QDialog.DialogCode.Accepted else None


def _show_row(form, field, visible):
    """Show or hide a form row by its field, which may sit inside a row widget (a check with a caption),
    together with the description under it."""
    form.setRowVisible(field if form.indexOf(field) >= 0 else field.parentWidget(), visible)
    if getattr(field, "hint", None) is not None:
        form.setRowVisible(field.hint, visible)


def _app_icon():
    icon = QIcon.fromTheme(APP_ID)
    if not icon.isNull():
        return icon
    root = Path(__file__).resolve().parent.parent
    for candidate in (root / "cutline.ico", root / "share/icons/cutline.ico", root / "share/icons/cutline.svg"):
        if candidate.is_file():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    return QIcon()


def _set_windows_app_id():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Cutline")
        self.resize(1210, 800)
        self.settings_wheel = SettingsWheel(self)
        self.setWindowIcon(_app_icon())
        self.tasks = Tasks(self)
        from . import windows_update
        self.can_update_windows = windows_update.installed()
        self.update_setup = self.update_dialog = None
        self.settings = config.load_settings()
        self.job = self.artwork = self.project_shapes = self.design = self.reviewed_design = self.design_origin = None
        self.exported_design = None  # (bundle path, design project) from Design's last Print & Cut export
        # The Design tabs that Send's job, Send's own artwork, and that export were taken from or seen with.
        self.reviewed_document = self.origin_document = self.exported_document = None
        self.pdf = self.bundle = self.sheet_token = self.report = None
        self.bundle_row_error = None
        self.matrix_copy = self.last_matrix_copy = None   # copies in this job, and the last ones applied
        self.copies_hid_marks = False   # applying them turned the mark scan off
        self.job_nest = self.last_job_nest = None         # Nest Job's options in this job, and the last ones applied
        self.bundle_checked = self.loading = False
        self.sending = self.checking_status = False
        self.pdf_check_state = sheet.RegistrationDecision.NONE
        self.checked_marks = None
        self.checked_scm_orientation = False
        self.detected_tools = ()
        self.tool_selection = tooling.ToolSelection()
        self.tools_connection = None
        self.corrected_tools = None
        self.bundle_locked = False
        self.active_job = None
        self.cut_control = None
        self.tuning = False
        self.last_send_tab = "Send"
        self.holder_state = HolderSettings()
        self.kerf_state = KerfState()
        self.kerf_state.join, self.kerf_state.limit = config.kerf_corners()
        self.blade_kerf_table = config.blade_kerf()      # each blade's kerf, edited in More Cut Options
        self.kerf_built = {}                             # the holders' kerf the last job was built with
        self.design_mark_shape = None                    # (square_mm, anchor) from Design Page Setup or .2mf
        self.guide = starting_guide.Guide(config.CONFIG_DIR / "material-test.json")
        self.group_rows = {}
        self.group_choices = {}
        self.group_overrides = {}
        self.group_missing = {}   # Send groups held off because their material is not saved here
        self.pages = {}
        self.controls = {}
        self.blade = {}
        self.restyling = False
        self.last_message = ""
        self._switching = 0          # above zero while this window is choosing the dock's tab itself
        self._adopting = False       # true while Design is being given Send's job as its document
        self._followed = None        # what the untouched design was last drawn from
        self.design_follows = True   # whether Send's job may draw the design again (not a blank page started from Send)
        self._sent_project = self._sent_document = None    # the design, and its tab, when Send was last put on view

        # One window: Design fills it, and Send is a tab of Design's dock. The style sheet is on
        # this holder, so what is built before the design exists takes it too.
        self.shell = QWidget()
        self.shell.setObjectName("workspace")
        self.setCentralWidget(self.shell)
        self.shell.setStyleSheet(workspace_style(self.palette()))
        self.shell_layout = workspace_layout(self.shell)

        # Send, top to bottom: the preview's controls, the settings in task order (what to cut,
        # the printed sheet, then the cutter and how to cut), what the checks found, and the
        # actions. The preview itself lies over Design's canvas.
        self.send_view = setup = QWidget()
        setup.setObjectName("sendPanel")
        setup.setAccessibleName("Send")
        content = workspace_layout(setup)
        self.tabs = SectionColumn()
        self.tabs.setAccessibleName("Cut settings")
        self.tabs.currentChanged.connect(self.change_page)

        self.preview = Preview()
        self.preview.on_spot_clicked = self.on_preview_spot_clicked
        self.preview.colorblind = bool(self.settings.get("colorblind_mode"))
        self.preview_bar = QFrame(setup)
        self.preview_bar.setObjectName("workspaceTools")
        preview_rows = QVBoxLayout(self.preview_bar)
        preview_rows.setContentsMargins(12, 6, 12, 6)
        preview_rows.setSpacing(6)
        preview_controls = QHBoxLayout()
        preview_controls.setSpacing(6)
        preview_rows.addLayout(preview_controls)
        # The dock can be 260 px wide: the title gives way to the buttons, with an ellipsis, not mid-letter.
        self.preview_title = StatusLine("heading")
        self.preview_title.setText("Sheet preview")
        preview_controls.addWidget(self.preview_title, 1)
        self.preview_mode = QComboBox()
        set_choices(self.preview_mode, PREVIEW_MODES, "Overlay")
        self.preview_mode.currentIndexChanged.connect(lambda: self.change_preview())
        self.preview_mode.setAccessibleName("Sheet preview mode")
        self.preview_mode.setToolTip("Cut paths, printed PDF, or overlay")
        self.preview_mode.hide()
        # As a slicer's preview: the cut as the cutter is told to make it, to play and scrub.
        self.toolpath_toggle = QPushButton("Tool Path")
        self.toolpath_toggle.setCheckable(True)
        self.toolpath_toggle.setMinimumHeight(28)
        self.toolpath_toggle.setProperty("role", "workspaceTool")
        self.toolpath_toggle.setToolTip(TOOL_PATH_HELP["view"])
        self.toolpath_toggle.toggled.connect(self.change_toolpath_view)
        preview_controls.addWidget(self.toolpath_toggle)
        preview_options = button("Options", lambda: None)
        preview_options.setAccessibleName("Preview Options")
        preview_options.setToolTip("Preview Options")
        preview_menu = QMenu(preview_options)
        preview_options.setMenu(preview_menu)
        self.colorblind = preview_menu.addAction("Colorblind mode")
        self.colorblind.setCheckable(True)
        self.colorblind.setChecked(self.preview.colorblind)
        self.colorblind.toggled.connect(self.change_palette)
        self.details_toggle = preview_menu.addAction("Job details")
        self.details_toggle.setCheckable(True)
        preview_controls.addWidget(preview_options)
        # Offered only over a printed sheet, on a row of its own.
        preview_rows.addWidget(self.preview_mode)
        self.toolpath_bar = ToolPathBar(self.preview)
        self.toolpath_bar.hide()
        preview_rows.addWidget(self.toolpath_bar)
        content.addWidget(self.preview_bar)
        content.addWidget(self.tabs, 1)

        self.bundle_notice_bar, bundle_notice_row = footer_bar_widget(setup, (12, 8, 12, 8))
        self.bundle_notice = styled_label(role="body")
        self.bundle_notice.setWordWrap(True)
        self.bundle_notice.setText("Cut paths locked to printed sheet. Review or clear in Printed Sheet.")
        bundle_notice_row.addWidget(self.bundle_notice, 1)
        bundle_notice_row.addWidget(button("Open Printed Sheet", lambda: self.tabs.setCurrentIndex(self.tab("Sheet")),
                                           role="secondary"))
        self.bundle_notice_bar.hide()
        content.addWidget(self.bundle_notice_bar)

        self.summary_bar, summary_row = footer_bar_widget(setup, (12, 8, 12, 8))
        summary_text = QVBoxLayout()
        summary_text.setSpacing(2)
        # The state as an icon beside the title, as GTK shows it.
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.summary_icon = QLabel()
        self.summary_title = styled_label()
        self.summary_title.setWordWrap(True)
        title_row.addWidget(self.summary_icon)
        title_row.addWidget(self.summary_title, 1)
        summary_text.addLayout(title_row)
        self.summary = styled_label(role="body")
        self.summary.setWordWrap(True)
        summary_text.addWidget(self.summary)
        summary_row.addLayout(summary_text, 1)
        content.addWidget(self.summary_bar)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setProperty("role", "diagnostics")
        self.details.setMaximumHeight(150)
        self.details.hide()
        self.details_toggle.toggled.connect(self.details.setVisible)
        content.addWidget(self.details)

        footer_bar = QFrame(setup)
        footer_bar.setObjectName("workspaceFooter")
        footer_rows = QVBoxLayout(footer_bar)
        footer_rows.setContentsMargins(12, 8, 12, 8)
        footer_rows.setSpacing(6)
        # Keep the cutter actions in place even when a long message arrives.
        self.toast = ToastBanner(self.preview)
        self.notice = self.toast.label
        self.footer_warning_icon = QLabel()
        self.footer_warning_icon.setPixmap(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(16, 16))
        self.footer_warning_icon.setFixedSize(16, 16)
        self.footer_warning_icon.hide()
        self.footer_status = styled_label(role="body")
        self.footer_status.setWordWrap(True)
        # The status wraps in the width the tab has, so it never widens the dock.
        self.footer_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.footer_status.setMinimumWidth(0)
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        status_row.addWidget(self.footer_warning_icon)
        status_row.addWidget(self.footer_status, 1)
        footer_rows.addLayout(status_row)
        self.review_button = button("Review Cut Job", self.follow_review, primary=True)
        self.send_button = button("Send to Cutter", self.confirm_send, primary=True, icon=COMMAND_ICONS["send"])
        self.back_to_send = button("Exit Material Test", self.close_material_guide, role="secondary")
        self.guide_send = button("Cut One Pass…", self.confirm_guide_pass, primary=True)
        self.pause_cut = button("Pause Cut", lambda: self.cut_control.toggle_pause(), role="secondary")
        self.cancel_cut = button("Cancel Cut", lambda: self.cut_control.cancel(), role="destructive")
        # At most two show at once; side by side, or stacked where the tab is too narrow.
        self.send_actions = AdaptiveActions((self.review_button, self.send_button, self.pause_cut, self.cancel_cut,
                                             self.back_to_send, self.guide_send))
        footer_rows.addWidget(self.send_actions)
        content.addWidget(footer_bar)

        with self.editing():
            self.layout_page()
            self.sheet_page()
            self.send_page()
            # Open on the material used last, when it still exists.
            last = self.settings.get("last_preset")
            if isinstance(last, str) and self.controls["preset"].findData(last) >= 0:
                self.select("preset", last)
            self.load_preset()
            self.load_materials()
        self.restore_collapsed_sections()
        self.build_send_commands()
        self.tabs.setCurrentIndex(self.tab("Send"))
        for field, description in CONTROL_HELP.items():
            describe(self.blade.get(field) or self.controls.get(field), description)
        self.update_enabled_fields()
        describe(self.weed_visibility, WEED_VISIBILITY_HELP)
        self.skip.setToolTip("Comma-separated 0-based slot numbers from top-left.")
        align_form_labels(self.tabs)
        self.rebuild()
        self.build_design()

    def set_summary_title(self, title):
        ok = title.startswith("Layout checked")
        name, fallback = (("emblem-default", QStyle.StandardPixmap.SP_DialogApplyButton) if ok else
                          ("dialog-warning", QStyle.StandardPixmap.SP_MessageBoxWarning))
        icon = themed_icon(self, name, fallback)
        size = self.summary_title.fontMetrics().height()
        self.summary_icon.setPixmap(icon.pixmap(size, size))
        self.summary_icon.setAccessibleName("Checked" if ok else "Needs attention")
        self.summary_title.setText(title)

    @contextmanager
    def editing(self):
        previous = self.loading
        self.loading = True
        try:
            yield
        finally:
            self.loading = previous

    def tab(self, name):
        return self.pages[name]

    def install_page(self, name, page, *, title=None):
        self.pages[name] = self.tabs.addTab(page.finish_section(), title or name, SECTION_KEYS[name])

    def restore_collapsed_sections(self):
        collapsed = send_sections.collapsed_from_settings(self.settings)
        for name, index in self.pages.items():
            self.tabs.set_expanded(index, SECTION_KEYS[name] not in collapsed)
        self.tabs.collapsedChanged.connect(lambda *_: self.save_settings(
            send_sections.SETTING, send_sections.to_setting(self.tabs.collapsed_keys())))

    def refresh_section_summaries(self):
        """The line each collapsed section shows."""
        grid = getattr(self.job, "grid", None) if self.job is not None else None
        layout = send_sections.layout_summary(
            self.source_kind, self.source_name,
            sheet_name=getattr(grid, "sheet_name", ""), portrait=getattr(grid, "portrait", None),
            cards=getattr(grid, "count", 0) if grid is not None else 0)
        print_file = getattr(self.pdf, "name", None) or (str(self.pdf) if self.pdf else None)
        printed = send_sections.sheet_summary(
            print_file, state=self.pdf_check_state, registration=self.controls["registration"].isChecked(),
            needs_cut_file=bool(self.bundle) and self.artwork is None and not self.bundle_row_error,
            file_error=bool(self.bundle) and bool(self.bundle_row_error))
        cutter = self.controls["cutter"].currentText() if self.detected.currentData() else ""
        grouped = self.artwork is not None and getattr(self, "rendered_group_mode", "simple") != "simple"
        cut = send_sections.cut_summary(cutter, material=self.choice("preset") or self.controls["preset"].currentText(),
                                        passes=self.blade["passes"].value(),
                                        groups=len(self.group_assignments()) if grouped else None,
                                        missing=len(self.group_missing) if grouped else 0)
        for name, (text, attention) in (("Layout", layout), ("Sheet", printed), ("Send", cut)):
            self.tabs.set_summary(self.tab(name), text, attention)
        self.refresh_setup_guide()

    def build_send_commands(self):
        """Send's menu commands, made before the first job is built: its checks enable and disable
        them. File › Open… is Send's own Open… while Send is on view (see build_design). Nothing
        that moves the cutter gets a key: sending stays a deliberate click."""
        def command(title, callback):
            action = QAction(title, self)
            action.triggered.connect(lambda _checked=False: callback())
            return action

        self.close_print_action = command("Close Print File", self.close_printed_sheet)
        self.paired_cut_action = command("Save Paired Cut File…", self.save_bundle_file)
        self.package_action = command("Save Design and Material as .2mf…", self.save_package)
        # The same two choices as Send's "What to cut", by the same names.
        self.edit_in_design_action = command("Edit in Design", self.edit_in_design)
        self.nest_job_action = command("Nest Job…", self.open_nest_job)
        self.matrix_copy_action = command("Matrix Copy…", self.open_matrix_copy)
        self.reset_layout_action = command("Use Card Layout", self.reset_artwork)
        self.export_templates_action = command("Export Cut Templates…", self.export_job)
        # The material library's commands: Delete Preset is beside the material's other actions.
        self.material_actions = (
            command("Import Materials…", self.choose_material_csv),
            command("Import Materials from Folder…", lambda: self.choose_material_csv(folder=True)),
            command("Restore Default Materials…", self.restore_materials),
            command("Export Presets…", self.export_presets),
            command("Import Presets…", self.import_presets))
        self.preferences_action = QAction("Preferences…", self)
        self.preferences_action.setShortcut(QKeySequence("Ctrl+K"))
        self.preferences_action.triggered.connect(lambda _checked=False: self.open_preferences())

    def build_design(self):
        """Design, which fills the window, with Send as a tab of its dock and Send's preview over
        its canvas. It opens on Send's first job, drawn as a design."""
        from .qt_design import Design

        plan = self.job
        device = plan.device if plan else graphtec.device_by_name(self.choice("cutter"))
        project = None
        if plan is not None:
            try:
                project = self.job_project(plan)
            except ValueError:
                pass
        if project is None:   # the saved layout no longer builds: a blank page of the default sheet
            width, height = geometry.SHEETS[config.DEFAULT_SHEET].size(False)
            project = editor_model.Project(width, height, (), None, self.choice("mat"))
        self.design = design = Design(project, device, self.open_send_workspace, self.review_design)
        design.palette_callback = self.open_command_palette
        design.second_holder_action.setEnabled(device.two_tools)
        design.on_exported = self.open_exported_bundle
        # One Open…: with Send on view, designs go to Design, cut files to Send, PDFs and ZIPs to the printed sheet.
        design.open_for_send = self.open_any
        design.keep_dock = lambda: self.cut_control is not None
        self.menu_bar = design.menu_bar
        self.build_menus()
        design.dock.set_send(self.send_view)
        design.cover_canvas(self.preview)
        self.preview.lie_over(design.canvas, backdrop=design.canvas.draw_sheet, rulers=self.paint_preview_rulers)
        design.dock.send_toggled.connect(self.choose_workspace)
        design.on_changed = self.design_edited
        design.on_tab_chosen = self.design_tab_chosen
        design.document.placeholder = self.own_layout()
        self.shell_layout.addWidget(design)
        self.forget_sent_design()
        self._followed = self.follow_key(plan)
        # Cutline opens on Send, as it always has: the sheet, and what cuts it.
        self.show_workspace(True)
        self.refresh_send()

    def paint_preview_rulers(self, painter):
        """Design's rulers, on the preview that covers them. Returns the width of their band."""
        canvas = self.design.canvas
        if not self.design.rulers.isChecked():
            return 0
        canvas.paint_rulers(painter, self.preview)
        return canvas.RULER_BAND

    def build_menus(self):
        """Send's commands in Design's menu bar, which is the window's."""
        design = self.design
        files = design.file_menu
        files.addSeparator()
        files.addActions((self.close_print_action, self.paired_cut_action, self.package_action))
        files.addSeparator()
        files.addActions((self.edit_in_design_action, self.nest_job_action, self.matrix_copy_action,
                          self.reset_layout_action))
        files.addSeparator()
        files.addAction(self.export_templates_action)
        files.addSeparator()
        files.addActions(self.material_actions)

        design.edit_menu.addSeparator()
        design.edit_menu.addAction(self.preferences_action)

        # Cutter goes where the Craft apps put Machine: before View.
        self.cutter_menu = QMenu("&Cutter", design.menu_bar)
        design.menu_bar.insertMenu(design.view_menu.menuAction(), self.cutter_menu)
        self.fill_cutter_menu(self.cutter_menu)

        def keyed(action, key):
            action.setShortcut(QKeySequence(key))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            design.addAction(action)

        design.view_menu.addSeparator()
        self.send_menu = sections = design.view_menu.addMenu("Send")
        for number, name in enumerate(self.pages, 1):
            keyed(sections.addAction(self.tabs.tabText(self.tab(name)),
                                     lambda name=name: self.open_send_section(name)), f"Ctrl+{number}")
        sections.addSeparator()
        sections.addAction("Cut Settings", self.open_cut_settings)
        sections.addAction("More Cut Options", self.open_send_advanced)
        sections.addSeparator()
        sections.addAction("Fit Preview", self.fit_preview)

        help_menu = design.menu_bar.addMenu("&Help")
        keyed(help_menu.addAction("Setup Guide", self.show_setup_guide), "F1")
        help_menu.addAction(GLOSSARY_TITLE, self.show_glossary)
        help_menu.addAction("Troubleshoot a Cut…", self.troubleshoot_cut)
        help_menu.addAction("Save Debug Log…", self.save_debug_log)
        help_menu.addAction("Save Cutter Commands…", self.dump_stream)
        if linux_usb.is_linux():
            help_menu.addAction("USB Access…", self.setup_usb_access)
        if self.can_update_windows:
            help_menu.addAction("Check for Updates…", self.check_for_updates)

    def palette_commands(self):
        from .command_palette import PaletteCommand

        cmds = [
            PaletteCommand("Switch to Design", "Workspace", self.open_design, "", "editor draw"),
            PaletteCommand("Open Layout", "Send", lambda: self.open_send_section("Layout"), "Ctrl+1", "sheet card"),
            PaletteCommand("Open Printed Sheet", "Send", lambda: self.open_send_section("Sheet"), "Ctrl+2", "pdf marks"),
            PaletteCommand("Open Cut Job", "Send", lambda: self.open_send_section("Send"), "Ctrl+3", "material force speed"),
            PaletteCommand("Open File…", "File", self.open_any, "Ctrl+O", "svg dxf pdf zip 2mf"),
            PaletteCommand("Open Print File…", "File", self.open_sheet, "", "pdf sheet"),
            PaletteCommand("Check PDF Marks", "Printed Sheet", self.measure_sheet, "", "registration align"),
            PaletteCommand("Nest Job…", "Send", self.open_nest_job, "", "pack layout media interlock material"),
            PaletteCommand("Matrix Copy…", "Send", self.open_matrix_copy, "", "repeat grid rows columns fill page"),
            PaletteCommand("Toggle Tool Path", "View", self.toolpath_toggle.click, "", "preview animation"),
            PaletteCommand("Dial In a Material…", "Cutter", self.open_material_guide, "", "test pass stock"),
            PaletteCommand("Calibrate Cutter…", "Cutter", self.open_machine_calibration, "", "offset distance"),
            PaletteCommand("Refresh Cutters", "Cutter", self.find_cutters, "", "usb bluetooth"),
            PaletteCommand("Check Cutter Status", "Cutter", self.check_device, "", "connection"),
            PaletteCommand("Setup Guide", "Help", self.show_setup_guide, "F1", "getting started"),
            PaletteCommand(GLOSSARY_TITLE, "Help", self.show_glossary, "", "terms settings"),
            PaletteCommand("Troubleshoot a Cut…", "Help", self.troubleshoot_cut, "", "problem fix"),
        ]
        # Use the same confirmation and enabled state as the visible cutter controls.
        for control in (self.scan_button, self.corner_button, self.send_button):
            if control.isVisibleTo(self.send_view):
                cmds.append(PaletteCommand(control.text(), "Cutter", control.click))
        preset_combo = self.controls["preset"]
        if preset_combo.isEnabled():
            for i in range(preset_combo.count()):
                name = preset_combo.itemData(i)
                if name:
                    cmds.append(PaletteCommand(
                        f"Material: {name}", "Material",
                        lambda n=name: self.choose_palette_material(n),
                        "", "preset stock",
                    ))
        return cmds

    def choose_palette_material(self, name):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        self.open_send_section("Send")
        self.select("preset", name)

    def open_command_palette(self):
        if self.design is not None and not self.send_open:
            return self.design.open_command_palette()
        from .qt_controls import CommandPaletteDialog

        dialog = CommandPaletteDialog(self, self.palette_commands())
        self.command_palette_dialog = dialog
        dialog.exec()
        return dialog

    def build_calibration_dialog(self):
        """Calibrate Cutter: Studio's offset and distance calibration, stored
        in the cutter, as three numbered steps in a window of its own."""

        self._machine_cal = None
        self._machine_cal_connection = None
        self._machine_readings_connection = None   # the cutter the distance fields were typed for
        # Parented to the styled workspace so its controls match the rest of Cutline.
        self.calibration_dialog = dialog = QDialog(self.shell)
        dialog.setWindowTitle("Calibrate Cutter")
        dialog.setMinimumWidth(460)
        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)

        def step(number, text, *buttons):
            row = QHBoxLayout()
            row.setSpacing(8)
            label = styled_label(f"{number}  {text}", "body")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            for widget in buttons:
                row.addWidget(widget)
            outer.addLayout(row)
            return label

        status = QHBoxLayout()
        self.machine_status = styled_label(MACHINE_CALIBRATION["status"], "body")
        self.machine_status.setWordWrap(True)
        status.addWidget(self.machine_status, 1)
        self.machine_read = button("Read", self.read_machine_calibration, role="secondary")
        # Back to no correction at all: offset and distance to zero (still asks for confirmation).
        self.machine_reset = button("Reset…", lambda *_: self.store_machine_calibration("reset"),
                                    role="secondary")
        self.machine_reset.setToolTip("Reset cutter offset and distance to zero")
        status.addWidget(self.machine_read)
        status.addWidget(self.machine_reset)
        outer.addLayout(status)
        self.machine_offset_box = QWidget()
        offset_box = QHBoxLayout(self.machine_offset_box)
        offset_box.setContentsMargins(0, 0, 0, 0)
        self.machine_offset_warning = styled_label("", "warning")
        self.machine_offset_warning.setWordWrap(True)
        self.machine_clear_offset = button("Clear", self.clear_software_offset, role="secondary")
        offset_box.addWidget(self.machine_offset_warning, 1)
        offset_box.addWidget(self.machine_clear_offset)
        outer.addWidget(self.machine_offset_box)
        outer.addWidget(design_divider())

        self.machine_sheet = button("Save Sheet…", self.save_calibration_sheet, role="secondary")
        self.machine_squares = button("Cut Squares…", self.cut_calibration_squares, role="secondary")
        step(1, "Print the calibration sheet at 100%.", self.machine_sheet)
        step(2, "Put it on the mat and cut the squares.", self.machine_squares)
        step(3, "Enter how far to move the cut onto the cross.")
        readings = QWidget()
        form = Form(readings)
        form.setContentsMargins(22, 0, 0, 0)
        self.machine_x = form.number("X (mm)", 0, -2, 2, 0.05, 2)
        self.machine_y = form.number("Y (mm)", 0, -2, 2, 0.05, 2)
        self.machine_x.setToolTip("+ moves cuts right, − moves left.")
        self.machine_y.setToolTip("+ moves cuts down, − moves up.")
        form.note(MACHINE_CALIBRATION["squares_hint"])
        self.machine_absolute = form.check("Replace stored total", False, self.on_machine_mode_changed)
        self.machine_absolute.setToolTip("Adds to the stored offset when off, or replaces it when on.")
        self.machine_offset = button("Save Hardware Offset",
                                     lambda *_: self.store_machine_calibration("offset"), primary=True)
        offset_row = QHBoxLayout()
        offset_row.addStretch(1)
        offset_row.addWidget(self.machine_offset)
        form.addRow(offset_row)
        outer.addWidget(readings)

        def disclosure(title):
            toggle = QToolButton(text=title, checkable=True, arrowType=Qt.ArrowType.RightArrow,
                                 toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            toggle.setProperty("role", "disclosure")
            body = QWidget()
            body.hide()
            toggle.toggled.connect(body.setVisible)
            toggle.toggled.connect(lambda shown: toggle.setArrowType(
                Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow))
            outer.addWidget(toggle, alignment=Qt.AlignmentFlag.AlignLeft)
            outer.addWidget(body)
            form = Form(body)
            form.setContentsMargins(22, 0, 0, 0)
            return form

        # Cuts the wrong size: distance adjustment, rarely needed.
        distance = disclosure("Wrong size? Adjust distance")
        self.machine_lines = button("Cut Lines…", self.cut_distance_lines)
        self.machine_map = button("Save Map…", self.save_distance_map)
        self.machine_map.setToolTip("Reference map of the slit positions. Do not cut.")
        distance.actions(self.machine_lines, self.machine_map)
        self.machine_across = distance.number("A to B (mm)", 200, 196, 204, 0.1, 1,
                                              self.update_machine_distance_preview)
        self.machine_along = distance.number("1 to 2 (mm)", 200, 196, 204, 0.1, 1,
                                             self.update_machine_distance_preview)
        distance.note(MACHINE_CALIBRATION["lines_hint"])
        self.machine_distance_preview = distance.note()
        self.machine_distance = button("Save Distance",
                                       lambda *_: self.store_machine_calibration("distance"), role="secondary")
        dist_row = QHBoxLayout()
        dist_row.addStretch(1)
        dist_row.addWidget(self.machine_distance)
        distance.addRow(dist_row)
        # Lines cut again with an adjustment stored are measured through it, so that measurement
        # is not a ruler reading: it is added to what is stored. This was Save Distance's default.
        refine = disclosure(MACHINE_CALIBRATION["refine_title"])
        self.machine_refine_across = refine.number("A to B (mm)", 200, 196, 204, 0.1, 1,
                                                   self.update_machine_distance_preview)
        self.machine_refine_along = refine.number("1 to 2 (mm)", 200, 196, 204, 0.1, 1,
                                                  self.update_machine_distance_preview)
        refine.note(MACHINE_CALIBRATION["refine_hint"])
        self.machine_refine_preview = refine.note()
        self.machine_refine = refine.push(
            "Add to Distance", lambda *_: self.store_machine_calibration("distance", refine=True))
        # For cutters that cannot store a calibration: a shift Cutline adds to every job on this computer.
        offset = disclosure("Software offset (when the cutter cannot store calibration)")
        offset.note(MACHINE_CALIBRATION["software_offset_hint"])
        dx, dy = config.cut_offset()
        self.cal_x = offset.number("X (mm)", dx, -5, 5, 0.05, 2, self.rebuild)
        self.cal_y = offset.number("Y (mm)", dy, -5, 5, 0.05, 2, self.rebuild)
        self.cal_x.setToolTip("+ moves cuts right, − moves left.")
        self.cal_y.setToolTip("+ moves cuts down, − moves up.")
        sw_save = button("Save Software Offset", self.save_calibration, role="secondary")
        sw_row = QHBoxLayout()
        sw_row.addStretch(1)
        sw_row.addWidget(sw_save)
        offset.addRow(sw_row)
        self.machine_feedback = styled_label("", "caption")
        self.machine_feedback.setWordWrap(True)
        self.machine_feedback.hide()
        outer.addWidget(self.machine_feedback)
        outer.addStretch(1)
        close = button("Close", dialog.close)
        # No default button: Enter in a reading commits the number, nothing else.
        for widget in dialog.findChildren(QPushButton):
            widget.setAutoDefault(False)
            widget.setDefault(False)
        close.setAutoDefault(False)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(close)
        outer.addLayout(footer)

    def check_for_updates(self):
        from .qt_update import UpdateDialog

        if self.update_dialog is None:
            self.update_dialog = UpdateDialog(self)
            self.update_dialog.check()
        dialog = self.update_dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def open_cut_settings(self):
        """Show the editable cut settings. An open material test stays open:
        only Exit Material Test closes one."""
        self.show_send()
        self.tabs.setCurrentIndex(self.tab("Send"))
        page = self.tabs.widget(self.tab("Send"))
        def reveal_settings():
            position = self.settings_box.mapTo(page.widget(), QPoint()).y()
            page.verticalScrollBar().setValue(max(0, position - 8))

        QTimer.singleShot(0, self, reveal_settings)

    def fill_cutter_menu(self, menu):
        """The hardware commands. Each puts Send on view first, where what it
        does shows. None of them has a shortcut: nothing that moves the cutter
        is one keystroke away."""
        def item(label, callback):
            menu.addAction(label, lambda: (self.show_send(), callback()))

        item("Refresh Cutters", self.find_cutters)
        item("Check Status", lambda: self.check_device())
        item(cutters.SCAN_LABEL, self.on_scan_cutters)
        menu.addSeparator()
        item("Dial In a Material…", self.open_material_guide)
        item("Corner Test Cut…", self.confirm_corner_test)
        item("Calibrate Cutter…", self.open_machine_calibration)

    def open_machine_calibration(self):
        self.machine_feedback.clear()
        self.machine_feedback.hide()
        self.refresh_send()
        # Reading moves nothing, so the stored values show without a click.
        if self._machine_cal is None and not self.machine_calibration_reason():
            self.read_machine_calibration()
        self.calibration_dialog.show()
        self.calibration_dialog.raise_()
        self.calibration_dialog.activateWindow()

    def calibration_message(self, text):
        self.machine_feedback.setText(text)
        self.machine_feedback.setVisible(bool(text))
        self.message(text)

    def open_send_advanced(self):
        self.show_send()
        self.tabs.setCurrentIndex(self.tab("Send"))
        self.send_advanced.disclosure.setChecked(True)
        page = self.tabs.widget(self.tab("Send"))
        QTimer.singleShot(0, self, lambda: page.ensureWidgetVisible(self.send_advanced.disclosure))

    def choose(self, form, field, label, choices, default=None, changed=None):
        self.controls[field] = form.choice(label, choices, default, changed or self.rebuild)

    def number(self, form, field, label, default, low, high, step=1, decimals=0):
        self.controls[field] = form.number(label, default, low, high, step, decimals, self.rebuild)

    def check(self, form, field, label, default=False):
        self.controls[field] = form.check(label, default, self.rebuild)

    def choice(self, field):
        return self.controls[field].currentData()

    def select(self, field, value):
        widget = self.controls[field]
        widget.setCurrentIndex(max(0, widget.findData(value)))

    def layout_page(self):
        page = Page()
        # What Send will cut, said once, with the ways to change it beside it.
        source = page.group("What to cut")
        self.source_kind, self.source_name = sources.CARD, ""
        self.source_label = source.note(sources.headline(sources.CARD))
        self.open_artwork_button = button("Open…", self.open_any)
        self.open_artwork_button.setToolTip("Open design, cut file (SVG, DXF, Studio3), or print file (PDF, ZIP)")
        self.draw_in_design_btn = button("Edit in Design", self.edit_in_design)
        self.draw_in_design_btn.setToolTip("Open active cut paths in Design")
        source.actions(self.open_artwork_button, self.draw_in_design_btn)
        self.nest_job_button = source.push(nest_job.button_label(None), self.open_nest_job)
        self.nest_job_button.setToolTip("Pack the objects of this job onto the sheet. The design stays as drawn")
        self.nest_job_button.hide()
        self.matrix_copy_button = source.push(matrix_copy.button_label(None), self.open_matrix_copy)
        self.matrix_copy_button.setToolTip("Cut the whole job several times on one sheet, in rows and columns")
        self.matrix_copy_button.hide()
        self.copy_sheet = source.choice("Sheet to cut", ())
        self.copy_sheet.currentIndexChanged.connect(self.choose_copy_sheet)
        self.copy_sheet_form = source
        source.setRowVisible(self.copy_sheet, False)
        # Shown only when there is something else to go back from.
        self.use_generated = source.push("Use Card Layout", self.reset_artwork)
        self.use_generated.setToolTip("Use generated card layout")
        self.use_generated.hide()
        layout = page.group("Media and cards")
        self.choose(layout, "layout_preset", "Layout preset",
                    {"": "Custom", **{key: value.name for key, value in layout_presets.desktop_presets().items()}},
                    default=layout_presets.DEFAULT_KEY, changed=self.apply_layout_preset)
        self.choose(layout, "sheet", "Sheet", sorted(geometry.SHEETS), config.DEFAULT_SHEET)
        self.choose(layout, "portrait", "Orientation", {"best": "Best fit", True: "Portrait", False: "Landscape"})
        self.choose(layout, "card", "Card size", {key: geometry.card_label(key) for key in sorted(geometry.CARDS)},
                    config.DEFAULT_CARD)
        advanced = page.advanced("More Layout Options")
        format_options = advanced.group("Cut layout")
        self.choose(format_options, "engine", "Layout engine", {"scm": "Silhouette Card Maker", "centered": "Centered grid"})
        self.choose(format_options, "mode", "Cut mode", dict(zip(template.MODES, ("Rounded", "Square", "Cross-cuts"))))
        self.number(format_options, "radius_mm", "Corner radius (mm)", 3.2, 0, 10, 0.1, 1)
        self.choose(format_options, "color", "Line color", {"": "All colors"})
        self.marks_form = marks = advanced.group("Registration Marks")
        self.choose(marks, "pattern", "Pattern", {regmarks.THREE: "Type 1 (3 marks)", regmarks.FOUR: "4 marks"})
        self.number(marks, "mark_inset_mm", "Inset (mm)", 10, regmarks.INSET.low, regmarks.INSET.high, 0.1, 2)
        self.check(marks, "separate_insets", "Separate insets")
        for side in regmarks.INSET_SIDES:
            self.number(marks, f"mark_{side}_inset_mm", f"{side.title()} (mm)", 10, regmarks.INSET.low, regmarks.INSET.high, 0.1, 2)
        self.number(marks, "mark_length_mm", "Arm length (mm)", 0, 0, regmarks.MAX_LENGTH_MM, 0.1, 4)
        self.controls["mark_length_mm"].setSpecialValueText("Auto")
        self.number(marks, "mark_thickness_mm", "Thickness (mm)", 1, regmarks.MIN_THICKNESS_MM, regmarks.MAX_THICKNESS_MM, 0.05, 2)
        self.number(marks, "bleed_mm", "Bleed (mm)", 0, 0, 5, 0.25, 3)
        self.skip = marks.text("Skip slots (0-based)", changed=self.rebuild)
        advanced.group("Templates").push("Export Cut Templates…", self.export_job)
        self.install_page("Layout", page)

    def sheet_page(self):
        page = Page()
        form = page.group("Print file")
        self.sheet_file = form.note("No print file open.")
        self.close_print = button("Close File", self.close_printed_sheet)
        self.open_print_button = button("Open Print File…", self.open_sheet)
        form.actions(self.open_print_button, self.close_print)
        self.bundle_export = form.push("Save Paired Cut File…", self.save_bundle_file)
        self.bundle_print = form.push("Save Print PDF…", self.save_bundle_print)
        self.bundle_export.hide()
        self.bundle_print.hide()
        self.sheet_page_number = form.number("Page", 1, 1, 999, changed=self.change_sheet_page)
        self.sheet_page_label = form.labelForField(self.sheet_page_number)
        self.measure_button = form.push("Check PDF Marks", self.measure_sheet)
        self.sheet_form = form
        result = page.group("PDF registration check")
        self.sheet_result_box = result.parentWidget()
        self.sheet_result = result.check_result("Not checked")
        self.sheet_result.set_colorblind(self.preview.colorblind)
        self.sheet_marks_toggle = QToolButton(
            text="Mark coordinates", checkable=True, arrowType=Qt.ArrowType.RightArrow,
            toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sheet_marks_toggle.setProperty("role", "disclosure")
        self.sheet_marks_toggle.hide()
        result.addRow(self.sheet_marks_toggle)
        self.sheet_marks_details = result.note()
        self.sheet_marks_details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sheet_marks_details.hide()
        self.sheet_marks_toggle.toggled.connect(self.sheet_marks_details.setVisible)
        self.sheet_marks_toggle.toggled.connect(lambda shown: self.sheet_marks_toggle.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow))
        scan = page.group("Last cutter scan")
        self.scan_box = scan.parentWidget()
        self.scan_result = scan.note()
        self.scan_result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.scan_diagnostics_toggle = QToolButton(
            text="Diagnostic details", checkable=True, arrowType=Qt.ArrowType.RightArrow,
            toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.scan_diagnostics_toggle.setProperty("role", "disclosure")
        scan.addRow(self.scan_diagnostics_toggle)
        self.scan_diagnostics = scan.note()
        self.scan_diagnostics.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.scan_diagnostics.hide()
        self.scan_diagnostics_toggle.toggled.connect(self.scan_diagnostics.setVisible)
        self.scan_diagnostics_toggle.toggled.connect(lambda shown: self.scan_diagnostics_toggle.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow))
        self.copy_scan = scan.push("Copy Scan Details", self.copy_scan_details)
        scan.push("Troubleshoot Registration…", lambda: self.troubleshoot_cut(REGISTRATION_PROBLEM))
        self.clear_scan_result()
        self.sheet_advanced = advanced = page.advanced("More Sheet Options")
        self.sheet_dpi = advanced.group("PDF check").choice("Measurement resolution", (150, 200, 300), 200, self.measure_sheet)
        self.update_sheet_controls()
        self.install_page("Sheet", page, title="Printed Sheet")

    def add_advanced_cut_settings(self, advanced):
        """Blade, Overcut and Cut Order, the first groups of More Cut Options."""
        self.blade_form = blade = advanced.group("Blade")
        blade.note(GROUP_HELP["Blade"])
        for key in ("acceleration", "blade_diameter_mm"):
            _, label, low, high, step, decimals = next(row for row in BLADE_NUMBERS if row[0] == key)
            self.blade[key] = blade.number(label, low, low, high, step, decimals, self.rebuild,
                                           special_text=BLADE_VALUE_TEXT.get(key, ""))
        # Each blade's own kerf, kept in the settings file. A tool holder cuts with its
        # blade's unless Kerf in Cut Settings overrides it.
        blade_kerf = advanced.group(KERF_NAMES["blade_kerf"])
        self.blade_kerf_fields = {}
        for key, name in tooling.BLADE_TYPES.items():
            field = blade_kerf.number(f"{name} (mm)", self.blade_kerf_table.get(key, 0.0), 0, kerf_mod.MAX_WIDTH_MM,
                                      0.05, 2, lambda key=key: self.change_blade_kerf(key))
            field.setAccessibleName(f"{name} kerf (mm)")
            field.setToolTip(KERF_HELP["blade_kerf"])
            self.blade_kerf_fields[key] = field
        self.kerf_join = blade_kerf.choice(KERF_NAMES["kerf_join"], KERF_JOIN_LABELS, self.kerf_state.join,
                                           self.change_kerf_corners)
        self.kerf_limit = blade_kerf.number(KERF_NAMES["kerf_limit"], self.kerf_state.limit, 1, 100, 0.5, 2,
                                            self.change_kerf_corners)
        self.kerf_join.setToolTip(KERF_HELP["kerf_join"])
        self.kerf_limit.setToolTip(KERF_HELP["kerf_limit"])
        self.kerf_corner_form = blade_kerf
        self.overcut_form = overcut = advanced.group("Overcut")
        overcut.note(GROUP_HELP["Overcut"])
        self.blade["software_overcut"] = overcut.check("Software Overcut", changed=self.rebuild)
        self.blade["sharpen_corners"] = overcut.check("Point Overcut", changed=self.rebuild)
        for key in ("corner_start_mm", "corner_end_mm", "overcut_mm"):
            _, label, low, high, step, decimals = next(row for row in BLADE_NUMBERS if row[0] == key)
            self.blade[key] = overcut.number(label, low, low, high, step, decimals, self.rebuild)
        self.order_form = order = advanced.group("Cut Order")
        order.note(GROUP_HELP["Cut Order"])
        self.blade["path_order"] = order.choice("Cut Order Sorting", toolpath.PATH_ORDERS, changed=self.rebuild)
        self.blade["interior_first"] = order.check("Sort Interior Contours First", changed=self.rebuild)
        self.blade["delicate_media"] = order.check("Delicate Media Path", changed=self.rebuild)
        self.blade["pass_order"] = order.choice("Pass order", toolpath.PASS_ORDERS, changed=self.rebuild)
        self.blade["alternate_direction"] = order.check("Alternate pass direction", changed=self.rebuild)

    def send_page(self):
        page = Page()
        normal = page.section()
        cutter = normal.group("Cutter")
        cutter.setRowWrapPolicy(cutter.RowWrapPolicy.WrapAllRows)
        self.cutter_box = cutter.parentWidget()
        self.choose(cutter, "cutter", "Resolved cutter", DEVICES, presets.DEFAULT_CUTTER, self.change_cutter)
        cutter.setRowVisible(self.controls["cutter"], False)
        self.cutter_model = cutter.choice("Cutter model", cutters.MODELS, cutters.AUTO, self.change_model)
        self.wireless_choices = {}
        self.wireless_scanning = False
        self.search_pending = False
        self.preferred_endpoint = None
        self.verified_wireless = None
        self._startup_wireless_autoconnect = True
        self.detected = cutter.choice("Selected cutter", {"": "Select a cutter"}, changed=self.select_detected)
        self.connection_status = cutter.note("Cutter status not checked.")
        # Offered only while no cutter is available, as in Silhouette Studio.
        self.cutter_form = cutter
        self.manual_scanning = False
        self.scan_cutters = button(cutters.SCAN_LABEL, self.on_scan_cutters, primary=True)
        cutter.addRow(self.scan_cutters)
        cutter.setRowVisible(self.scan_cutters, False)
        self.usb_access_needed = False
        self.setting_up_usb = False
        self.usb_access_button = button(linux_usb.action_label(), self.setup_usb_access, role="primary")
        cutter.addRow(self.usb_access_button)
        cutter.setRowVisible(self.usb_access_button, False)
        self.discover = button("Refresh Cutters", self.find_cutters)
        self.refresh_cutter = button("Check Status", lambda: self.check_device())
        self.calibrate_button = button("Calibrate…", self.open_machine_calibration)
        self.calibrate_button.setToolTip("Adjust print-to-cut alignment")
        # Status is read when a cutter is chosen; Check Status stays in the Cutter menu.
        cutter.actions(self.discover, self.calibrate_button)

        mode = normal.group("Send by")
        self.group_mode_box = mode.parentWidget()
        self.choose(mode, "send_mode", "Mode", {**actions.SEND_MODES, "simple": "Standard"},
                    changed=self.change_group_mode)
        self.controls["send_mode"].setToolTip(
            "Use one setting for the job (Standard) or separate settings per Line, Fill, or Layer.")

        groups = normal.group("Cut groups")
        self.group_box = groups.parentWidget()
        self.group_details = QWidget()
        self.group_layout = QVBoxLayout(self.group_details)
        self.group_layout.setContentsMargins(0, 0, 0, 0)
        groups.addRow(self.group_details)

        self.material_guide = button("Dial In a Material…", self.open_material_guide, role="secondary")
        settings = normal.group("Cut Settings", action=self.material_guide)
        self.cut_form = settings
        self.settings_box = settings.parentWidget()
        self.blade["holder"] = settings.holders(self.rebuild)
        self.tool_picker = settings.choice("Blade", (), changed=self.change_tool_selection)
        self.tool_picker.setToolTip("Override detected blade for this holder")
        # The lowest value is "Blade's kerf": this holder cuts with the kerf saved for its blade.
        self.kerf_field = settings.number(KERF_NAMES["kerf"], KERF_FROM_BLADE, KERF_FROM_BLADE, kerf_mod.MAX_WIDTH_MM,
                                          0.05, 2, self.change_kerf, special_text=KERF_FROM_BLADE_TEXT)
        self.kerf_field.setAccessibleName(KERF_NAMES["kerf"])
        self.kerf_field.setToolTip(KERF_HELP["kerf"])
        self.kerf_note = settings.note()
        preset_combo = QComboBox()
        preset_combo.setMinimumContentsLength(11)
        preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        set_choices(preset_combo, dict(config.ordered_preset_choices(presets.all_presets())), config.DEFAULT_PRESET)
        preset_combo.currentIndexChanged.connect(lambda: self.load_preset())
        self.controls["preset"] = preset_combo
        self.favorite_preset_btn = QToolButton()
        self.favorite_preset_btn.setCheckable(True)
        self.favorite_preset_btn.setProperty("role", "panelAction")
        self.favorite_preset_btn.setFixedSize(28, 28)
        self.favorite_preset_btn.setAccessibleName("Favorite material")
        self.favorite_preset_btn.setToolTip("Pin material to top of list")
        self.favorite_preset_btn.setText("☆")
        self.favorite_preset_btn.toggled.connect(self.toggle_preset_favorite)
        material_row = QWidget()
        material_layout = QHBoxLayout(material_row)
        material_layout.setContentsMargins(0, 0, 0, 0)
        material_layout.setSpacing(6)
        material_layout.addWidget(preset_combo, 1)
        material_layout.addWidget(self.favorite_preset_btn)
        settings.addRow("Material", material_row)
        # One place to choose a material: where it comes from sits under the
        # choice, and saving the tuned values sits after the values.
        self.material_note = settings.note()
        self.material_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for key, label, low, high, step, decimals in BLADE_NUMBERS:
            if key in EVERYDAY_NUMBERS:
                self.blade[key] = settings.number(label, low, low, high, step, decimals, self.rebuild,
                                                  slider=True, special_text=BLADE_VALUE_TEXT.get(key, ""))
            if key == "passes":
                # Keep Passes as a clean stepper, right-aligned with Force/Speed/Depth.
                self.blade[key].slider.hide()
                passes_layout = self.blade[key].parentWidget().layout()
                if isinstance(passes_layout, QHBoxLayout):
                    passes_layout.insertStretch(0, 1)
        self.depth_fields = []
        self.add_depth_field(self.blade["depth"])
        QApplication.instance().focusChanged.connect(self.settle_stage_depths)
        self.range_warning = styled_label("", "warning")
        self.range_warning.setWordWrap(True)
        self.range_warning.hide()
        settings.addRow(self.range_warning)
        self.pass_stages = ()
        self._stage_rows_key = self._stage_rows_layout = None
        self._stages_expanded = False
        self.stage_toggle_btn = None
        self.staged_passes_btn = button("Staged Passes…", self.edit_staged_passes, role="secondary")
        self.staged_passes_btn.setToolTip(CONTROL_HELP["staged_passes"])
        self.controls["staged_passes"] = self.staged_passes_btn
        settings.addRow(self.staged_passes_btn)
        self.staged_passes_panel = QWidget()
        staged_layout = QVBoxLayout(self.staged_passes_panel)
        staged_layout.setContentsMargins(0, 4, 0, 6)
        staged_layout.setSpacing(6)
        staged_header = QHBoxLayout()
        staged_header.setContentsMargins(0, 0, 0, 0)
        staged_header.setSpacing(8)
        self.staged_passes_title = styled_label("", "heading")
        self.edit_stages_btn = button("Edit…", self.edit_staged_passes, role="secondary")
        self.edit_stages_btn.setToolTip(CONTROL_HELP["staged_passes"])
        self.edit_stages_btn.setMinimumHeight(28)
        self.edit_stages_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.controls["edit_stages"] = self.edit_stages_btn
        staged_header.addWidget(self.staged_passes_title, 1)
        staged_header.addWidget(self.edit_stages_btn)
        staged_layout.addLayout(staged_header)
        self.stage_list_frame = QFrame()
        self.stage_list_frame.setProperty("role", "stageList")
        self.stage_list_layout = QVBoxLayout(self.stage_list_frame)
        self.stage_list_layout.setContentsMargins(0, 0, 0, 0)
        self.stage_list_layout.setSpacing(0)
        self.stage_row_buttons = []
        staged_layout.addWidget(self.stage_list_frame)
        self.staged_passes_panel.hide()
        settings.addRow(self.staged_passes_panel)
        # Let Manual grow with the font, keeping the four values aligned.
        depth = self.blade["depth"]
        width = max(depth.minimumWidth(), depth.sizeHint().width())
        for key in EVERYDAY_NUMBERS:
            self.blade[key].setMinimumWidth(width)
        self.automatic_depth_maximum = self.blade["depth"].maximum()
        self.blade["lift_head"] = settings.check("Line Segment Overcut", changed=self.rebuild)
        self.blade["track_enhancing"] = settings.check("Track Enhancing", changed=self.rebuild)
        self.save_preset_btn = button("Update Preset", self.save_preset, role="secondary")
        self.save_new_preset_btn = button("Save as New…", self.save_new_preset, role="secondary")
        # Beside the other material actions, shown only for a material that can be deleted or reverted.
        # It names the material, whatever its length: the label shortens instead of widening the tab.
        self.delete_preset_btn = button("Delete Preset", self.delete_selected_preset, role="secondary", eliding=True)
        self.preset_actions = AdaptiveActions((self.save_preset_btn, self.save_new_preset_btn,
                                               self.delete_preset_btn))
        settings.addRow(self.preset_actions)
        # It silences a warning, so it follows the actions instead of sitting among the values.
        self.tested_preset_check = settings.check("Tested on this stock", changed=self.toggle_preset_tested)
        self.tested_preset_row = self.tested_preset_check.parentWidget()

        registration = normal.group("Registration")
        self.registration_box = registration.parentWidget()
        self.registration_form = registration
        self.check(registration, "registration", "Scan for printed marks", True)
        self.check(registration, "auto_search", "Find marks automatically", True)
        self.offsets_toggle = QToolButton(
            text="Scan and Start Offsets", checkable=True, arrowType=Qt.ArrowType.RightArrow,
            toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.offsets_toggle.setProperty("role", "disclosure")
        registration.addRow(self.offsets_toggle)
        offsets_body = QWidget()
        self.offsets_form = offsets_form = Form(offsets_body)
        offsets_form.setContentsMargins(14, 0, 0, 4)
        self.scan_offset_fields = {}
        for key, saved in zip(("right", "down"), config.scan_offset()):
            field = offsets_form.number(SCAN_OFFSET_NAMES[key], saved, *graphtec.SCAN_OFFSET_MM, 0.5, 2,
                                        self.change_scan_offset)
            describe(field, SCAN_OFFSET_HELP[key])
            self.scan_offset_fields[key] = field
        # Shown while scanning is on too: test cuts and calibration distance lines still use them.
        self.start_shift_fields = {}
        for key, saved, span in zip(("right", "down", "min_y"), self.saved_start_shift(),
                                    (graphtec.START_OFFSET_MM, graphtec.START_OFFSET_MM, graphtec.MIN_START_Y_MM)):
            field = offsets_form.number(START_SHIFT_NAMES[key], saved, *span, 0.5, 2, self.change_start_shift)
            describe(field, START_SHIFT_HELP[key])
            self.start_shift_fields[key] = field
        registration.addRow(offsets_body)
        registration.setRowVisible(offsets_body, False)
        self.offsets_toggle.toggled.connect(lambda shown: (
            self.offsets_toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow),
            registration.setRowVisible(offsets_body, shown)))
        self.scan_button = button("Test Registration", lambda: self.confirm_send(scan_only=True), role="secondary")
        self.corner_button = button("Corner Test Cut…", self.confirm_corner_test, role="secondary")
        self.scan_button.setToolTip("Scan marks without cutting")
        self.corner_button.setToolTip("Cut a 3 mm square in a clear corner")
        registration.actions(self.scan_button, self.corner_button)

        self.send_advanced = advanced = normal.advanced("More Cut Options")
        self.add_advanced_cut_settings(advanced)
        self.media_form = media = advanced.group("Feed and Mat")
        media.note(GROUP_HELP["Feed and Mat"])
        self.choose(media, "mat", "Cutting mat", graphtec.MAT_OPTIONS)
        self.choose(media, "end_position", "After cutting", AFTER_CUTTING)
        self.number(media, "end_feed_mm", "Feed Distance (mm)", 0, 0, 3000, 0.5, 2)
        self.weed_form = weed = advanced.group("Weed Settings")
        self.weed_box = weed.parentWidget()
        weed.note(GROUP_HELP["Weed Settings"])
        self.weed_visibility = weed.choice("Show Weed Settings", ("Auto", "Always", "Never"),
                                           self.settings.get("show_weed_settings"), self.update_weed_preference)
        self.number(weed, "weed_border_mm", "Weed Border Padding (mm)", 0, 0, 1000, 0.5, 2)
        self.choose(weed, "weed_lines", "Weed Lines", toolpath.WEED_LINES)
        connection = advanced.group("Connection")
        connection.note(GROUP_HELP["Connection"])
        self.advanced_connection_form = connection
        self.link = connection.choice("Connection method", {"auto": "Automatic", **bluetooth.BLUETOOTH_MODES},
                                      changed=self.change_connection)
        self.link.setToolTip("Automatic searches USB and Bluetooth; select a Bluetooth method to connect manually.")
        self.identifier = connection.text("Bluetooth identifier")
        self.identifier.textChanged.connect(lambda: self.change_target())
        self.channel = connection.number("Channel", 1, 1, 30, changed=self.change_target)
        self.channel.setToolTip("Default Bluetooth Classic channel is 1.")
        # Import and restore are in the File menu; Delete Preset is beside the material's other actions.
        self.import_csv_btn = button("Import CSV…", self.choose_material_csv, role="secondary")
        self.import_folder_btn = button("Import Folder…", lambda: self.choose_material_csv(folder=True),
                                        role="secondary")
        self.restore_materials_btn = button("Restore Defaults…", self.restore_materials, role="secondary")

        self.guide_page = page.section()
        guide = self.guide_page.group("Dial In a Material")
        self.guide_box = guide.parentWidget()
        guide.note(starting_guide.GUIDE_TEXT)
        self.guide_shape = guide.choice("Test shape", testcut.TEST_SHAPES, self.guide.shape,
                                       self.change_guide_sample)
        self.guide_size = guide.choice("Sample size", starting_guide.SAMPLE_SIZES, self.guide.size_mm,
                                      self.change_guide_sample)
        for field in (self.guide_shape, self.guide_size):
            field.setToolTip("Changing size after a cut picks a new spot")
        self.guide_spot_selector = guide.number("Test spot", 1, 1, 999, 1, 0,
                                                self.on_guide_spot_selected)
        self.guide_spot_selector.setToolTip("Click a spot in preview to select")
        self.add_guide_slots(guide)
        self.guide_status = guide.note()
        self.guide_history = guide.note()
        self.guide_history.setProperty("role", "caption")
        self.guide_retry = button("Retry Spot", self.retry_guide_spot)
        self.guide_retry.setToolTip("Unlock spot to cut again")
        self.guide_confirm_pass = button("Count Pass", self.accept_unconfirmed_guide_pass)
        self.guide_confirm_pass.setToolTip("Count last pass and continue")
        self.guide_recovery = AdaptiveActions((self.guide_retry, self.guide_confirm_pass))
        guide.addRow(self.guide_recovery)
        self.guide_recovery.hide()
        self.guide_form = guide
        guide.addRow("Cut with", self.guide_slot_choice)
        self.guide_batch_passes = guide.number("Passes to cut", 1, 1, starting_guide.MAX_JOB_PASSES, 1, 0,
                                               self.on_guide_batch_changed)
        self.guide_batch_passes.setToolTip("Passes per run on this spot")
        self.guide_next = button("Next Spot", self.next_guide_spot)
        self.guide_next.setToolTip("Select next untouched spot")
        self.guide_use = button("Use Tested Settings…", self.use_guide_settings)
        self.guide_use.setToolTip("Apply spot settings to Cut Settings")
        self.guide_apply = button("Use Starting Settings", self.apply_guide_start)
        self.guide_apply.setToolTip("Apply starting values for this blade")
        self.guide_more = AdaptiveActions((self.guide_next, self.guide_use, self.guide_apply))
        guide.addRow(self.guide_more)
        extras = self.guide_page.advanced("Test Options")
        extra = extras.group("Test sheet")
        self.guide_registration = extra.check("Use Registration Marks", self.guide.registered,
                                              self.change_guide_registration)
        self.guide_marked_sheet = extra.push("Save Marked Test Sheet…", self.save_guide_marked_sheet)
        self.guide_reset = extra.push("New Test Sheet", self.reset_guide)
        help_form = extras.group("Troubleshooting")
        self.guide_outcome = help_form.choice("Optional symptom", starting_guide.OUTCOMES, changed=self.inspect_test_cut)
        self.guide_advice = help_form.note()
        help_form.note(starting_guide.TUNING_TIPS)
        help_form.push("Troubleshoot a Cut…", self.troubleshoot_cut)
        self.build_calibration_dialog()
        # The Test-Cut Matrix is a material test, so it sits with Dial In a Material.
        tests = extras.group("Test-Cut Matrix")
        self.test_shape = tests.choice("Shape", testcut.TEST_SHAPES)
        self.test_force = tests.text("Force values", "25,29,33")
        self.test_passes = tests.text("Pass counts", "1,2,3,4")
        self.test_button = tests.push("Test Cut…", self.confirm_test_cut)
        self.install_page("Send", page, title="Cut Job")
        self.change_connection()
        self.usb_timer = QTimer(self)
        self.usb_timer.timeout.connect(self.refresh_usb)
        self.usb_timer.start(2000)
        QTimer.singleShot(0, self, self.refresh_usb)
        self.wireless_timer = QTimer(self)
        self.wireless_timer.timeout.connect(self.refresh_wireless)
        # Every 3 minutes: often enough to keep a held Bluetooth link open (it closes after 5 idle minutes).
        self.wireless_timer.start(180000)
        QTimer.singleShot(0, self, self.refresh_wireless)

    def save_debug_log(self, path=None):
        if not path:
            default = str(config.save_folder() / "cutline-debug-log.txt")
            path, _ = QFileDialog.getSaveFileName(self, "Save Debug Log", default, "Text files (*.txt);;All files (*)")
            if not path:
                return None
            config.remember_save_folder(path)
        connection = self.connection()
        extra = {
            "Frontend": "qt",
            "Selected model": str(self.cutter_model.currentData() or ""),
            "Connection mode": str(connection[0]),
            "Cutter status": self.connection_status.text(),
        }
        try:
            saved = debug_log.save_report(path, extra=extra)
        except OSError as exc:
            self.message(f"Could not save debug log. {exc}")
            return None
        self.message(f"Debug log saved to {saved}.")
        return saved

    def _set_usb_access_needed(self, needed):
        self.usb_access_needed = bool(needed) and linux_usb.is_linux()
        self.usb_access_button.setText(linux_usb.action_label())
        self.cutter_form.setRowVisible(self.usb_access_button, self.usb_access_needed)
        self.usb_access_button.setEnabled(not self.setting_up_usb and not self.busy)

    def build_usb_setup_dialog(self, detail=None):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QDialog

        dialog = QDialog(self)
        dialog.setWindowTitle(linux_usb.MANUAL_DIALOG_TITLE)
        dialog.setMinimumWidth(520)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        body = styled_label(linux_usb.MANUAL_DIALOG_BODY, "body")
        body.setWordWrap(True)
        layout.addWidget(body)
        if detail:
            note = styled_label(detail, "warning")
            note.setWordWrap(True)
            layout.addWidget(note)
        command_text = linux_usb.manual_setup_command()
        command_box = QPlainTextEdit(command_text, dialog)
        command_box.setReadOnly(True)
        command_box.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        command_box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        command_box.setFixedHeight(110)
        layout.addWidget(command_box)
        def copy_command():
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(command_text)
            self.message("Command copied.")

        copy_button = button("Copy Command", copy_command, role="primary")
        close_button = button("Close", dialog.accept, role="secondary")
        layout.addLayout(dialog_footer(cancel=close_button, primary=copy_button))
        dialog.command_box = command_box
        dialog.copy_button = copy_button
        return dialog

    def show_usb_setup_dialog(self, detail=None):
        dialog = self.build_usb_setup_dialog(detail=detail)
        dialog.exec()

    def setup_usb_access(self):
        if not linux_usb.is_linux() or self.setting_up_usb:
            return
        if not linux_usb.can_install_via_pkexec():
            self.show_usb_setup_dialog()
            return
        self.setting_up_usb = True
        self.usb_access_button.setEnabled(False)
        self.set_cutter_status("Granting USB access…")

        def done(result, error):
            self.setting_up_usb = False
            if error is not None:
                result = linux_usb.InstallResult("error", str(error))
            if result.status == "installed":
                self._set_usb_access_needed(False)
                self.set_cutter_status(result.message)
                self.message(result.message)
                connection = self.connection()
                if connection[0] == "auto" and connection[1] and not cutters.wireless_endpoint(connection):
                    self.check_device()
            elif result.status == "canceled":
                self.set_cutter_status(linux_usb.BLOCKED_STATUS_TEXT if self.usb_access_needed else result.message)
                self._set_usb_access_needed(self.usb_access_needed)
            else:
                self.set_cutter_status(linux_usb.BLOCKED_STATUS_TEXT if self.usb_access_needed else result.message)
                self._set_usb_access_needed(self.usb_access_needed)
                self.message(result.message)
                self.show_usb_setup_dialog(detail=result.message)

        self.tasks.run(lambda: linux_usb.install_udev_rules(method="pkexec"), done)

    def setup_steps(self):
        """The Setup Guide's steps for Send as it is now (send_sections.setup_steps)."""
        grid = getattr(self.job, "grid", None) if self.job is not None else None
        layout, _ = send_sections.layout_summary(
            self.source_kind, self.source_name, sheet_name=getattr(grid, "sheet_name", ""),
            portrait=getattr(grid, "portrait", None), cards=getattr(grid, "count", 0) if grid is not None else 0)
        name = self.choice("preset") or self.controls["preset"].currentText()
        preset = getattr(self, "materials", {}).get(name)
        tested = preset is not None and (preset.origin == "measured" or config.is_preset_tested(preset))
        return send_sections.setup_steps(
            layout=layout, cutter=self.detected.currentText() if self.detected.currentData() else "",
            material=name, tested=tested, has_tests=self.guide.has_tests,
            registration=self.controls["registration"].isChecked(),
            sheet_file=getattr(self.pdf, "name", None) or (str(self.pdf) if self.pdf else None),
            marks=self.pdf_check_state)

    def show_setup_guide(self):
        """Help → Setup Guide: each step of a first cut, where it stands, and the control that does it."""
        from PySide6.QtWidgets import QDialog, QGridLayout
        if getattr(self, "setup_guide", None) is not None:
            self.setup_guide.raise_()
            self.setup_guide.activateWindow()
            return
        dialog = self.setup_guide = QDialog(self.shell)
        dialog.setWindowTitle("Set Up Your First Cut")
        dialog.setMinimumWidth(520)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda *_: setattr(self, "setup_guide", None))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(14)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        actions = {"source": lambda: self.open_any(), "cutter": lambda: self.find_cutters(),
                   "material": lambda: self.open_material_guide(), "sheet": lambda: self.open_sheet(),
                   "marks": lambda: self.scan_button.click()}
        titles = {"source": "What to cut", "cutter": "Cutter", "material": "Material",
                  "sheet": "Printed sheet", "marks": "Registration marks"}
        dialog.rows = {}
        dialog.row_widgets = {}
        for row, (key, heading_text) in enumerate(titles.items()):
            mark = QLabel()
            mark.setFixedSize(18, 18)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title = styled_label(heading_text, "heading")
            status = styled_label("", "caption")
            status.setWordWrap(True)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(title)
            text.addWidget(status)
            act = button("", actions[key], role="secondary")
            grid.addWidget(mark, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addLayout(text, row, 1)
            grid.addWidget(act, row, 2, Qt.AlignmentFlag.AlignTop)
            dialog.rows[key] = (mark, status, act)
            dialog.row_widgets[key] = (mark, title, status, act)
        dialog.send_button = button("Go to Send", lambda: (None if self.send_open else self.show_send(),
                                                           dialog.close()), role="secondary")
        layout.addLayout(dialog_footer(cancel=button("Close", dialog.close, role="secondary"), primary=dialog.send_button))
        self.refresh_setup_guide()
        dialog.show()

    def refresh_setup_guide(self):
        """The Setup Guide follows Send: each step's state, and the next step's button as the one to press."""
        dialog = getattr(self, "setup_guide", None)
        if dialog is None:
            return

        def emphasize(widget, on):
            widget.setDefault(on)
            role = "primary" if on else "secondary"
            if widget.property("role") != role:
                widget.setProperty("role", role)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

        steps = self.setup_steps()
        by_key = {step.key: step for step in steps}
        upcoming = send_sections.next_step(steps)
        style = dialog.style()
        done_pm = style.standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton).pixmap(16, 16)
        attn_pm = style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(16, 16)
        for key, (mark, title, status, act) in dialog.row_widgets.items():
            step = by_key.get(key)
            visible = step is not None
            mark.setVisible(visible)
            title.setVisible(visible)
            status.setVisible(visible)
            if not visible:
                act.setVisible(False)
                continue
            if step.state == send_sections.DONE:
                mark.setPixmap(done_pm)
            elif step.state == send_sections.ATTENTION:
                mark.setPixmap(attn_pm)
            else:
                mark.clear()
            mark.setAccessibleName({"done": "Done", "attention": "Check this"}.get(step.state, ""))
            status.setText(step.status)
            act.setText(step.action)
            act.setVisible(bool(step.action))
            if step.key == "marks":
                act.setEnabled(self.scan_button.isEnabled())
            emphasize(act, upcoming is not None and step.key == upcoming.key)
        emphasize(dialog.send_button, upcoming is None)

    def show_glossary(self):
        """Help > Glossary: one window for Send and Design, kept while Cutline is open."""
        from .qt_glossary import Glossary
        if getattr(self, "glossary", None) is None:
            self.glossary = Glossary(self)
        self.glossary.open_at()
        return self.glossary

    def troubleshoot_cut(self, symptom=None):
        from PySide6.QtWidgets import QDialog

        problems = list(CUT_PROBLEMS)
        initial = symptom if isinstance(symptom, str) and symptom in CUT_PROBLEMS else problems[0]
        dialog = QDialog(self)
        dialog.setWindowTitle("Troubleshoot a Cut")
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(styled_label("What happened?", "body"))
        picker = QComboBox(dialog)
        picker.addItems(problems)
        picker.setCurrentText(initial)
        layout.addWidget(picker)
        advice = styled_label("", "body")
        advice.setWordWrap(True)
        layout.addWidget(advice, 1)
        follow = button("", lambda: None, primary=True)
        close = button("Close", dialog.reject)
        layout.addLayout(dialog_footer(cancel=close, primary=follow))
        chosen_action = [None]

        def update_view():
            text, action = CUT_PROBLEMS[picker.currentText()]
            advice.setText(text)
            chosen_action[0] = action
            follow.setVisible(bool(action))
            if action:
                follow.setText(action)

        def accept_action():
            dialog.accept()

        picker.currentIndexChanged.connect(update_view)
        follow.clicked.connect(accept_action)
        update_view()
        if dialog.exec() == QDialog.DialogCode.Accepted and chosen_action[0]:
            self.follow_troubleshooting(chosen_action[0])

    def follow_troubleshooting(self, action):
        if action == OPEN_SHEET:
            self.show_send()
            self.tabs.setCurrentIndex(self.tab("Sheet"))
        elif action == DIAL_IN:
            self.open_material_guide()
        elif action == CUT_SETTINGS:
            self.open_cut_settings()
        elif action == CALIBRATE:
            self.open_machine_calibration()

    def open_material_guide(self):
        index = self.tab("Send")
        self.show_send()
        self.tabs.setCurrentIndex(index)
        self.tuning = True
        self.start_guide_slots()
        if self.guide.placement is None:
            try:
                self.guide.placement = self.guide.make_placement(self.job, self.job_options())
            except Exception:
                pass
        self.refresh_send()
        scroll = self.tabs.widget(index)
        QTimer.singleShot(0, self, lambda: scroll.verticalScrollBar().setValue(
            self.guide_box.mapTo(scroll.widget(), QPoint()).y() - 12))

    def open_send_workspace(self):
        """Choose the Send tab, as a click on it does: the design is handed
        over first, and a design that cannot be sent keeps the window on
        Design. An open material test stays open: only Exit Material Test
        closes one. Returns whether Send is on view."""
        if self.send_open:
            self.tabs.setCurrentIndex(self.tab("Send"))
        else:
            self.design.dock.show_send(True)
        return self.send_open

    def fit_preview(self):
        """Fit the sheet Send previews, which is not always the design's page (a material test's is its own)."""
        if self.open_send_workspace():
            self.design.canvas.fit_rect(self.preview.page_bounds)

    def open_send_section(self, name):
        """View › Send: open Send at one of its sections."""
        if self.open_send_workspace() and not self.tuning:
            self.tabs.setCurrentIndex(self.tab(name))

    def close_material_guide(self):
        self.tuning = False
        self.tabs.setCurrentIndex(self.tab("Send"))
        self.refresh_send()

    def change_page(self, index):
        if self.send_open:
            for name, idx in self.pages.items():
                if idx == index:
                    self.last_send_tab = name
                    break
        self.refresh_send()

    def change_preview(self):
        self.preview.mode = self.preview_mode.currentData()
        self.preview.render_sheet()

    def change_toolpath_view(self, on):
        if not on:
            self.toolpath_bar.pause()
        self.preview.set_toolpath_view(on)
        self.toolpath_bar.setVisible(on and not self.tuning)
        if not self.preview.test_placement:
            self.preview_title.setText("Tool Path preview (simulated)" if on else "Sheet preview")

    def message(self, text):
        """Show feedback over the preview or, while editing, on Design’s canvas."""
        self.last_message = text or ""
        self.toast.show_message(self.last_message, timeout_ms=9000)
        if text and self.design is not None and not self.send_open:
            self.design.message(text)

    def save_settings(self, key, value):
        settings = config.load_settings()
        settings[key] = value
        self.settings = settings
        try:
            config.save_settings(settings)
        except OSError as error:
            self.message(f"Could not save preference. {error}")

    def design_unit(self):
        return self.design.unit if self.design is not None else config.load_design_ui()["units"]

    def save_preference(self, save, value):
        try:
            save(value)
        except OSError as error:
            self.message(f"Could not save preference. {error}")

    def set_design_unit(self, unit):
        """The units Design shows: its View › Units menu and Preferences both land here."""
        if self.design is not None:
            self.design.set_unit(unit)
        elif unit != config.load_design_ui()["units"]:
            self.save_preference(config.save_design_ui, {"units": unit})

    def set_theme(self, name):
        self.apply_appearance(name, config.text_size())
        self.save_preference(config.save_theme, name)

    def set_text_size(self, name):
        self.apply_appearance(config.theme(), name)
        self.save_preference(config.save_text_size, name)

    def apply_appearance(self, theme, text_size):
        apply_theme(QApplication.instance(), theme, text_size)
        # The palette events do not reliably reach this window when the style
        # changes too, so redraw here rather than wait for one.
        self.setPalette(QApplication.instance().palette())
        self.restyle()

    def open_preferences(self):
        """Edit › Preferences…: the theme, the text size, Design's units and the
        colorblind palette. Each applies and saves as it changes, and each reads
        what the menus and Preview Options last set."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout

        dialog = QDialog(self)
        dialog.setWindowTitle("Preferences")
        form = QFormLayout(dialog)
        theme = QComboBox()
        theme.addItems(config.THEMES)
        theme.setCurrentText(config.theme())
        theme.setAccessibleName("Theme")
        text_size = QComboBox()
        text_size.addItems(config.TEXT_SIZES)
        text_size.setCurrentText(config.text_size())
        text_size.setAccessibleName(TEXT_SIZE_NAME)
        text_size.setToolTip(TEXT_SIZE_HELP)
        units = QComboBox()
        for key, label in UNIT_CHOICES:
            units.addItem(label, key)
        units.setCurrentIndex(units.findData(self.design_unit()))
        units.setAccessibleName("Units")
        colorblind = QCheckBox("Colorblind mode")
        colorblind.setToolTip(COLORBLIND_HELP)
        colorblind.setChecked(self.colorblind.isChecked())
        theme.currentTextChanged.connect(self.set_theme)
        text_size.currentTextChanged.connect(self.set_text_size)
        units.currentIndexChanged.connect(lambda _index: self.set_design_unit(units.currentData()))
        colorblind.toggled.connect(self.colorblind.setChecked)
        form.addRow("Theme", theme)
        form.addRow(TEXT_SIZE_NAME, text_size)
        form.addRow("Units", units)
        form.addRow("", colorblind)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self.preferences = dialog
        self.preference_fields = {"theme": theme, "text_size": text_size, "units": units, "colorblind": colorblind}
        dialog.open()
        return dialog

    def change_palette(self, enabled):
        self.preview.colorblind = enabled
        self.preview.render_sheet()
        self.sheet_result.set_colorblind(enabled)
        self.save_settings("colorblind_mode", enabled)

    def update_weed_preference(self):
        mode = self.weed_visibility.currentData()
        self.update_enabled_fields()
        self.save_settings("show_weed_settings", mode)

    def load_preset(self):
        cutter = self.choice("cutter")
        name, slot = self.choice("preset"), self.holder_state.active
        selected = presets.get(name, cutter)
        try:
            selected = presets.for_context(selected, cutter, slot)
        except ValueError as error:
            self.message(str(error))
            selected = presets.get(presets.STARTING_NAME, cutter)
        if selected.name != name:
            with self.editing():
                self.select("preset", selected.name)
        self.update_material_details()
        self.set_blade_settings(for_holder(selected.cut_settings(), slot))
        if self.settings.get("last_preset") != selected.name:
            self.settings["last_preset"] = selected.name
            self.save_settings("last_preset", selected.name)

    def kerf_holder(self):
        device = graphtec.device_by_name(self.choice("cutter"))
        return self.blade["holder"].value() if device.two_tools else 1

    def sync_kerf(self):
        """Show the selected tool holder's kerf: its override or "Blade's kerf", and where it comes from."""
        if not hasattr(self, "kerf_field"):
            return
        holder = self.kerf_holder()
        override = self.kerf_state.override[holder]
        for field, value in ((self.kerf_field, KERF_FROM_BLADE if override is None else override),
                             (self.kerf_limit, self.kerf_state.limit)):
            blocked = field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(blocked)
        blocked = self.kerf_join.blockSignals(True)
        self.kerf_join.setCurrentIndex(self.kerf_join.findData(self.kerf_state.join))
        self.kerf_join.blockSignals(blocked)
        self.kerf_corner_form.setRowVisible(self.kerf_limit, self.kerf_state.join == "miter")
        self.kerf_note.setText(self.kerf_state.note(holder, self.blade_kerf_table, self.tool_selection,
                                                    self.detected_tools))
        self.kerf_note.setVisible(bool(self.kerf_note.text()))

    def change_kerf(self):
        if self.loading:
            return
        value = self.kerf_field.value()
        self.kerf_state.set(self.kerf_holder(), None if value < 0 else round(value, 3))
        self.sync_kerf()
        self.rebuild()

    def change_blade_kerf(self, key):
        if self.loading:
            return
        width = round(self.blade_kerf_fields[key].value(), 3)
        try:
            config.save_blade_kerf(key, width)
        except (OSError, ValueError) as error:
            self.message(f"The {tooling.BLADE_TYPES[key]}'s kerf was not saved: {error}")
        self.blade_kerf_table = {name: value for name, value in {**self.blade_kerf_table, key: width}.items() if value}
        self.sync_kerf()
        self.rebuild()

    @staticmethod
    def saved_start_shift():
        return (*config.start_offset(), config.min_start_y())

    def change_start_shift(self):
        if self.loading:
            return
        right, down, min_y = (round(self.start_shift_fields[key].value(), 3) for key in ("right", "down", "min_y"))
        try:
            config.save_start_offset(right, down)
            config.save_min_start_y(min_y)
        except (OSError, ValueError) as error:
            self.message(f"{START_SHIFT_NOT_SAVED}: {error}")
            with self.editing():
                for field, value in zip(self.start_shift_fields.values(), self.saved_start_shift()):
                    field.setValue(value)
        self.rebuild()

    def change_scan_offset(self):
        if self.loading:
            return
        right, down = (round(self.scan_offset_fields[key].value(), 3) for key in ("right", "down"))
        try:
            config.save_scan_offset(right, down)
        except (OSError, ValueError) as error:
            self.message(f"{SCAN_OFFSET_NOT_SAVED}: {error}")
            with self.editing():
                for field, value in zip(self.scan_offset_fields.values(), config.scan_offset()):
                    field.setValue(value)
        self.rebuild()

    def change_kerf_corners(self):
        if self.loading:
            return
        self.kerf_state.join, self.kerf_state.limit = self.kerf_join.currentData(), float(self.kerf_limit.value())
        try:
            config.save_kerf_corners(self.kerf_state.join, self.kerf_state.limit)
        except (OSError, ValueError) as error:
            self.message(f"Kerf corner settings were not saved: {error}")
        self.sync_kerf()
        self.rebuild()

    def current_holder_profile(self):
        preset = presets.get(self.choice("preset"), self.choice("cutter"))
        return preset, replace(preset.cut_settings(), **self.blade_values())

    def restore_holder(self):
        device = graphtec.device_by_name(self.choice("cutter"))
        holder = self.blade["holder"]
        slot = holder.value() if device.two_tools else 1
        if slot == self.holder_state.active:
            return
        fresh = slot not in self.holder_state.drafts
        preset, settings = self.holder_state.switch(slot, *self.current_holder_profile())
        if fresh and preset.factory_group:
            try:
                preset = presets.for_context(preset, device.name, slot)
                settings = for_holder(preset.cut_settings(), slot)
            except ValueError:
                preset = presets.get(presets.STARTING_NAME, device.name)
                settings = for_holder(preset.cut_settings(), slot)
        with self.editing():
            self.select("preset", preset.name if self.controls["preset"].findData(preset.name) >= 0 else config.DEFAULT_PRESET)
            self.set_blade_settings(settings)
        self.update_material_details()

    def set_blade_settings(self, settings):
        with self.editing():
            self.pass_stages = settings.stages()[:-1] if settings.light_passes else settings.pass_stages
            # Reset the old minimum before loading a shorter sequence or a plain preset.
            self.blade["passes"].setMinimum(1 + sum(stage.passes for stage in self.pass_stages))
            for key, *_ in BLADE_NUMBERS:
                value = getattr(settings, key)
                self.blade[key].setValue(-1 if value is None else value)
            for key, _ in BLADE_SWITCHES:
                self.blade[key].setChecked(getattr(settings, key))
            for key, _, _ in BLADE_CHOICES:
                widget = self.blade[key]
                widget.setCurrentIndex(widget.findData(getattr(settings, key)))
        self.rebuild()

    def update_material_details(self):
        cutter, name = self.choice("cutter"), self.choice("preset")
        preset = getattr(self, "materials", {}).get(name)
        note_text = presets.display_note(preset, tested=config.is_preset_tested(preset))
        untested = bool(note_text) and ("never cut" in note_text.lower() or (
            preset is not None and preset.origin == "derived" and not config.is_preset_tested(preset)))
        self.material_note.setProperty("role", "warning" if untested else "caption")
        self.material_note.style().unpolish(self.material_note)
        self.material_note.style().polish(self.material_note)
        self.material_note.setText(note_text)
        self.material_note.setVisible(bool(note_text))
        measured = preset is not None and preset.origin == "measured"
        with self.editing():
            self.tested_preset_check.setChecked(config.is_preset_tested(preset))
            is_fav = bool(name and name in config.favorite_presets())
            self.favorite_preset_btn.setChecked(is_fav)
            self.favorite_preset_btn.setText("★" if is_fav else "☆")
        self.favorite_preset_btn.setEnabled(preset is not None and not self.settings_locked())
        self.tested_preset_check.setEnabled(preset is not None and not measured and not self.settings_locked())
        tip = ("Saved from Dial In a Material." if measured
               else "Stops the untested-material warning for this material.")
        self.tested_preset_check.setToolTip(tip)
        if hasattr(self.tested_preset_check, "caption"):
            self.tested_preset_check.caption.setToolTip(tip)
        action = presets.removal_action(name, cutter) if preset else ""
        self.delete_preset_btn.setText(f"Revert '{name}' to Default" if action == "restore"
                                       else f"Delete '{name}'")
        self.delete_preset_btn.setEnabled(bool(action) and not self.settings_locked())
        self.delete_preset_btn.setVisible(bool(action))
        self.delete_preset_btn.setToolTip("" if action else "Built-in presets cannot be deleted.")
        self.save_preset_btn.setToolTip(f"Save current values to '{name}'.")

    def toggle_preset_tested(self):
        if self.loading:
            return
        preset = getattr(self, "materials", {}).get(self.choice("preset"))
        if preset is None or preset.origin == "measured":
            return
        self.save_preference(lambda tested: config.set_preset_tested(preset.name, tested),
                             self.tested_preset_check.isChecked())
        self.update_material_details()

    def toggle_preset_favorite(self):
        if self.loading or self.settings_locked():
            return
        name = self.choice("preset")
        if not name:
            return
        self.save_preference(lambda favorite: config.set_preset_favorite(name, favorite),
                             self.favorite_preset_btn.isChecked())
        self.refresh_preset_choices(name)
        self.update_material_details()

    def material_buttons(self):
        return (self.save_preset_btn, self.save_new_preset_btn, self.delete_preset_btn,
                self.import_csv_btn, self.import_folder_btn, self.restore_materials_btn)

    @property
    def busy(self):
        return self.sending or self.checking_status

    def can_import_template(self):
        return self.active_job is None and not self.sending

    def settings_locked(self):
        """A sent job owns its settings until it ends."""
        return self.active_job is not None or self.sending

    def delete_selected_preset(self):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        name, cutter = self.choice("preset"), self.choice("cutter")
        action = presets.removal_action(name, cutter)
        if not action:
            return
        restore = action == "restore"
        prompt = presets.removal_prompt(name, action)
        if not self.confirm(prompt.title, prompt.body, confirm_label=prompt.confirm, destructive=True):
            return
        if not presets.delete_preset(name, cutter):
            self.message(f"Could not remove '{name}'.")
            return
        if not restore:
            self.save_preference(lambda tested: config.set_preset_tested(name, tested), False)
            self.save_preference(lambda favorite: config.set_preset_favorite(name, favorite), False)
        self.holder_state.forget(name)
        self.refresh_preset_choices()
        self.load_materials()
        self.load_preset()
        self.message(prompt.done)

    def save_preset(self, name=None):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        target_name = self.choice("preset")
        values = self.blade_values()
        try:
            saved = presets.save_blade_settings(
                target_name, new_name=name, cutter=self.choice("cutter"),
                **{key: values.pop(key) for key in ("force", "speed", "depth", "passes")},
                blade_options=values)
        except (OSError, ValueError) as error:
            self.message(str(error))
            return
        if saved is not None:
            active_name = name.strip() if name is not None else target_name
            self.refresh_preset_choices(active_name)
            self.load_materials()
            self.rebuild()
        self.message("Preset saved." if saved else "Preset settings are already saved.")

    def save_new_preset(self):
        name, accepted = QInputDialog.getText(self, "Save as New Preset", "Preset name")
        if accepted:
            self.save_preset(name)

    def load_materials(self):
        self.materials = presets.all_presets(self.choice("cutter"))
        self.update_material_details()

    def refresh_preset_choices(self, selected=None):
        catalog = presets.all_presets(self.choice("cutter"))
        choices = dict(config.ordered_preset_choices(catalog))
        set_choices(self.controls["preset"], choices, selected)
        if self.group_rows:
            self.change_group_mode()

    def choose_material_csv(self, *, folder=False):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        path = (QFileDialog.getExistingDirectory(self, "Choose Studio factory folder") if folder
                else self.select_open("Choose Silhouette condition.csv", "CSV files (*.csv *.CSV)"))
        if path:
            try:
                materials.select_condition_csv(path)
            except (OSError, ValueError) as error:
                self.message(str(error))
            else:
                active = self.choice("preset")
                self.refresh_preset_choices()
                self.load_materials()
                if self.choice("preset") != active:
                    self.load_preset()
                self.message(f"Loaded {len(presets.factory_presets(self.choice('cutter')))} material presets.")

    def change_cutter(self):
        selected = self.choice("preset")
        self.refresh_preset_choices()
        self.load_materials()
        active = self.materials[self.choice("preset")]
        if active.factory_id or active.name != selected:
            self.load_preset()
        else:
            self.rebuild()

    def export_presets(self):
        cutter = self.choice("cutter")
        saved = sorted(preset_files.exportable(cutter))
        if not saved:
            self.message("There are no saved presets to export. Save a preset first.")
            return
        names = choose_presets(self, saved)
        if not names:
            return
        path = self.choose_output("Export Presets", "cutline-presets.json", "Cutline presets (*.json)")
        if path is None:
            return
        if path.suffix.lower() != preset_files.SUFFIX:
            path = path.with_name(path.name + preset_files.SUFFIX)
            if path.exists():
                self.message(f"{path.name} already exists. Choose it in the dialog to replace it.")
                return
        try:
            written = preset_files.export(path, names, cutter)
        except (OSError, ValueError) as error:
            self.message(str(error))
            return
        self.message(f"Exported {len(written)} preset{'' if len(written) == 1 else 's'} to {path.name}.")

    def import_presets(self):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        path = self.select_open("Import Presets", "Cutline presets (*.json);;All files (*)")
        if path is None:
            return
        cutter = self.choice("cutter")
        try:
            result = preset_files.import_file(path, cutter)
        except (OSError, ValueError) as error:
            self.message(str(error))
            return
        self.refresh_preset_choices(self.choice("preset"))
        self.load_materials()
        self.message(result.summary(cutter))

    def restore_materials(self):
        if self.settings_locked():
            self.message("The cutter is running this job. Wait for it to finish before changing settings.")
            return
        if not self.confirm("Restore Default Materials?",
                            "Edits to built-in presets will be backed up. Custom presets stay available.",
                            confirm_label="Restore Defaults", destructive=True):
            return
        active = self.choice("preset")
        is_override = presets.removal_action(active, self.choice("cutter")) == "restore"
        try:
            count, _ = presets.restore_default_materials()
        except OSError as error:
            self.message(str(error))
            return
        if count:
            self.refresh_preset_choices()
            self.load_materials()
            if self.choice("preset") != active or is_override:
                self.load_preset()
        self.message(f"Restored {count} built-in presets." if count else "Default materials are already restored.")

    def save_calibration(self):
        try:
            config.save_cut_offset(self.cal_x.value(), self.cal_y.value())
        except OSError as error:
            self.message(str(error))
            return
        self.refresh_send()
        self.message("Offset saved.")

    def clear_software_offset(self):
        try:
            config.save_cut_offset(0.0, 0.0)
        except OSError as error:
            self.calibration_message(str(error))
            return
        with self.editing():
            self.cal_x.setValue(0.0)
            self.cal_y.setValue(0.0)
        self.rebuild()
        self.calibration_message("Cutline offset cleared.")

    # ---- machine calibration, stored in the cutter ------------------------
    def calibration_sheet_name(self):
        name = self.choice("sheet")
        return name if name in geometry.SHEETS else config.DEFAULT_SHEET

    def calibration_sheet_size(self):
        return geometry.sheet(self.calibration_sheet_name()).size(portrait=True)

    def build_calibration_squares(self):
        return machine_calibration.build_calibration_job(
            *self.calibration_sheet_size(), **machine_calibration.job_options(self.job_options()))

    def build_distance_lines(self):
        return machine_calibration.build_distance_job(
            *self.calibration_sheet_size(), **machine_calibration.job_options(self.job_options()))[1]

    def machine_calibration_reason(self, connection=None):
        connection = self.connection() if connection is None else connection
        return machine_calibration.unavailable_reason(
            self.cutter_model.currentData(), self.choice("cutter"), connection, self.verified_wireless,
            busy=bool(self.busy or self.settings_locked()))

    def format_machine_status(self, stored=None):
        return machine_calibration.status_text(self.cutter_model.currentData(), self.choice("cutter"), stored,
                                               prefix="In the cutter: ")

    def reset_machine_calibration_status(self):
        self._machine_cal = None
        self._machine_cal_connection = None
        if hasattr(self, "machine_status"):
            self.machine_status.setText(self.format_machine_status())

    def save_calibration_sheet(self):
        try:
            plan = self.build_calibration_squares()
        except (ValueError, KeyError) as error:
            self.calibration_message(str(error))
            return
        if plan.blocked:
            self.calibration_message(plan.blocked[0])
            return
        path = self.choose_output("Save Calibration Sheet", "calibration-sheet.pdf", "PDF (*.pdf);;SVG (*.svg)")
        if path is None:
            return
        try:
            machine_calibration.write_calibration_sheet(path, plan)
        except OSError as error:
            self.calibration_message(str(error))
            return
        self.calibration_message(MACHINE_CALIBRATION["sheet_saved"].format(sheet=self.calibration_sheet_name()))

    def save_distance_map(self):
        try:
            lines = machine_calibration.distance_lines(*self.calibration_sheet_size())
        except ValueError as error:
            self.calibration_message(str(error))
            return
        path = self.choose_output("Save Distance Map", "distance-map.svg", "SVG (*.svg)")
        if path is None:
            return
        try:
            machine_calibration.write_distance_map(path, lines)
        except OSError as error:
            self.calibration_message(str(error))
            return
        self.calibration_message(MACHINE_CALIBRATION["map_saved"].format(sheet=self.calibration_sheet_name()))

    def cut_calibration_squares(self):
        self.send_calibration_cut(self.build_calibration_squares, "squares", "Calibration cut sent.")

    def cut_distance_lines(self):
        self.send_calibration_cut(self.build_distance_lines, "lines", "Distance lines sent.")

    def send_calibration_cut(self, build, kind, success):
        connection = self.connection()
        reason = self.machine_calibration_reason(connection)
        if reason:
            self.calibration_message(reason)
            return
        try:
            plan = build()
        except (ValueError, KeyError) as error:
            self.calibration_message(str(error))
            return
        if plan.blocked:
            self.calibration_message(plan.blocked[0])
            return
        refusal = cutters.usb_refusal(connection, plan.device, self.cutter_model.currentData())
        if refusal:
            self.calibration_message(refusal)
            return
        prompt = f"{MACHINE_CALIBRATION[f'{kind}_prompt']}\n\n{machine_calibration.cut_summary(plan)}"
        if self.confirm(MACHINE_CALIBRATION[f"{kind}_title"], prompt, confirm_label="Cut", destructive=True):
            if not self.busy and self.connection() == connection:
                self.send_steps(plan.device, connection, plan.steps, success, wait_done=True)
            else:
                self.calibration_message("The cutter connection changed. Try again.")

    def machine_readings(self):
        return dict(x=self.machine_x.value(), y=self.machine_y.value(),
                    across=self.machine_across.value(), along=self.machine_along.value())

    def clear_machine_distances(self):
        for field in (self.machine_across, self.machine_along,
                      self.machine_refine_across, self.machine_refine_along):
            field.setValue(200)

    def sync_machine_inputs(self, stored=None):
        # The offset readings follow the exact-total switch. The distances are not touched here:
        # they are always exact readings, and start at 200 mm, which is no adjustment.
        if self.machine_absolute.isChecked() and stored is not None:
            ox, oy = stored.offset_mm
            self.machine_x.setValue(ox)
            self.machine_y.setValue(oy)
        elif not self.machine_absolute.isChecked():
            self.machine_x.setValue(0)
            self.machine_y.setValue(0)
        self.update_machine_distance_preview()

    def on_machine_mode_changed(self):
        known = self._machine_cal if self._machine_cal_connection == self.connection() else None
        self.sync_machine_inputs(known)

    def update_machine_distance_preview(self):
        if not hasattr(self, "machine_distance_preview"):
            return
        known = self._machine_cal if self._machine_cal_connection == self.connection() else None
        self.machine_distance_preview.setText(machine_calibration.distance_readout(
            self.machine_across.value(), self.machine_along.value(), current=known, absolute=True))
        if hasattr(self, "machine_refine_preview"):
            self.machine_refine_preview.setText(machine_calibration.distance_readout(
                self.machine_refine_across.value(), self.machine_refine_along.value(), current=known))

    def read_machine_calibration(self):
        self.run_machine_calibration(None)

    def store_machine_calibration(self, kind, *, refine=False):
        reason = self.machine_calibration_reason()
        if reason:
            self.calibration_message(reason)
            return
        destructive = kind == "reset"
        # The distances are stored as the readings they are, as Studio's rulers are: 200 mm is the
        # default, whatever the cutter holds. The offset has an adding mode, and so has the
        # adjusted measurement (`refine`), which has its own two fields.
        absolute = not refine if kind == "distance" else self.machine_absolute.isChecked()
        readings = self.machine_readings()
        if refine:
            readings.update(across=self.machine_refine_across.value(), along=self.machine_refine_along.value())
        if kind == "offset":
            readings.update(across=None, along=None)
        elif kind == "distance":
            readings.update(x=None, y=None)
        known = self._machine_cal if self._machine_cal_connection == self.connection() else None
        if machine_calibration.nothing_measured(kind, absolute=absolute, current=known, **readings):
            # Readings that add nothing cannot take a stored value out again: offer that instead.
            offer = None if absolute else machine_calibration.zero_offer(kind, known)
            if offer is None:
                self.calibration_message(MACHINE_CALIBRATION[
                    "distance_unchanged" if kind == "distance" and absolute else "nothing_measured"])
            elif self.confirm(MACHINE_CALIBRATION[f"{kind}_title"], offer[1],
                              confirm_label="Set to Zero", destructive=True):
                self.run_machine_calibration(kind, offer[0], absolute=True)
            return
        if known is None and not absolute and kind != "reset":
            # A save can fail after its write: only what was read shows whether this was added already.
            self.calibration_message(MACHINE_CALIBRATION["unread"])
            return
        try:
            prompt = machine_calibration.store_preview(kind, readings, current=known, absolute=absolute)
        except ValueError as error:
            self.calibration_message(str(error))
            return
        label = ("Reset" if destructive else "Save Offset" if kind == "offset"
                 else "Add to Distance" if refine else "Save Distance")
        if not self.confirm(MACHINE_CALIBRATION["refine_confirm" if refine else f"{kind}_title"], prompt,
                            confirm_label=label, destructive=destructive):
            return
        self.run_machine_calibration(kind, readings, absolute=absolute, known=known)

    def run_machine_calibration(self, kind, readings=None, *, absolute=False, known=None):
        connection = self.connection()
        reason = self.machine_calibration_reason(connection)
        if reason:
            self.calibration_message(reason)
            return
        previous_status = self.machine_status.text()
        self.checking_status = True
        self.machine_status.setText(MACHINE_CALIBRATION["reading" if kind is None else "storing"])
        self.update_enabled_fields()
        self.refresh_send()

        def work():
            with self.open_link(connection) as cutter:
                errors = machine_calibration.machine_errors(cutter.device, cutter.can_read)
                if errors:
                    raise ValueError(errors[0])
                current = machine_calibration.read(cutter)
                if kind is None:
                    return current
                # The question showed what adding to `known` gives. A store that failed after its
                # write, or another program, may have changed it since.
                if known is not None and not absolute and kind != "reset" and current != known:
                    raise ValueError(MACHINE_CALIBRATION["changed"])
                return machine_calibration.write(
                    cutter, machine_calibration.target_for(
                        current, kind, absolute=absolute, **(readings or {})),
                    current=current)

        def done(stored, error):
            self.checking_status = False
            self.update_enabled_fields()
            if error:
                if self.connection() == connection:
                    self.machine_status.setText(previous_status)
                self.refresh_send()
                self.calibration_message(str(error))
                return
            if self.connection() == connection:
                self._machine_cal = stored
                self._machine_cal_connection = connection
                self.machine_status.setText(self.format_machine_status(stored))
            if self.machine_absolute.isChecked():
                self.sync_machine_inputs(stored)
            elif kind == "offset":
                self.machine_x.setValue(0)
                self.machine_y.setValue(0)
            # Saved exact readings stay as typed: they are what is stored. A reset, or a measurement
            # added, leaves them saying something the cutter no longer holds, so they go back to
            # 200 mm (0.1 mm is too coarse to show what it holds: saved again it would change it).
            # The adjusted measurement goes back too: it is added once.
            if kind == "reset" or (kind == "distance" and not absolute):
                self.clear_machine_distances()
            self.update_machine_distance_preview()
            self.refresh_send()
            key = "read" if kind is None else "reset_done" if kind == "reset" else "stored"
            self.calibration_message(MACHINE_CALIBRATION[key])

        self.tasks.run(work, done)

    def apply_layout_preset(self):
        if self.loading:
            return
        profile = layout_presets.desktop_presets().get(self.choice("layout_preset"))
        if profile is None:
            if layout_presets.is_published(self.artwork):
                self.reset_artwork()
            return
        settings = profile.options()
        self.clear_bundle()
        self.project_shapes = None
        self.design_mark_shape = None
        self.forget_sent_design()
        with self.editing():
            for key in ("sheet", "card", "engine", "portrait", "mode", "pattern"):
                self.select(key, "best" if key == "portrait" and settings[key] is None else settings[key])
            for key in ("radius_mm", "mark_inset_mm", "mark_length_mm", "mark_thickness_mm", "bleed_mm"):
                self.controls[key].setValue(settings[key] or 0)
            self.controls["separate_insets"].setChecked(False)
            self.controls["registration"].setChecked(True)
            self.controls["auto_search"].setChecked(True)
            self.skip.clear()
        if isinstance(profile, layout_presets.PublishedTemplate):
            self.use_artwork(profile.artwork(), profile.name, kind=sources.TEMPLATE)
        else:
            self.use_artwork(None, "", kind=sources.CARD)

    def open_any(self):
        """Send's one Open…: a design opens in Design, a cut file in Send, and
        a PDF or Print & Cut ZIP as the printed sheet."""
        if not self.can_import_template():
            # File › Open… stays enabled, as it is Design's Open… too: say why nothing opens.
            self.message("The cutter is running this job. Wait for it to finish before opening a file.")
            return
        path = self.select_open("Open", f"Designs, cut files, and print files ({' '.join(sources.OPEN_PATTERNS)})")
        if path is not None:
            self.open_any_path(path)

    def open_any_path(self, path):
        target = sources.open_target(path)
        if target == "design":
            self.open_design()
            if not self.send_open:
                self.design.open_path(path)
        elif target == "print":
            self.open_sheet_path(path)
        elif target == "cut":
            self.load_artwork(path)
        else:
            self.message(f"Cannot open {path.name}. Supported formats: design, SVG, DXF, GSD, Studio3, Ai, EPS, "
                         "embroidery, PDF, or Print & Cut ZIP.")

    def edit_in_design(self):
        """Open what Send will cut in Design: the design itself, or Send's
        cut paths as a new design."""
        if self.source_kind == sources.DESIGN and self.design is not None:
            self.open_design()
            self.show_open_design(self.reviewed_document)
        else:
            self.open_design(replace_design=True)

    def open_artwork(self):
        if not self.can_import_template():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open Cut Template", "", ARTWORK_FILTER)
        if path:
            self.load_artwork(Path(path))

    def load_artwork(self, path, page=None):
        if not self.can_import_template():
            return
        try:
            opened = twomf.open_cut_file(path, self.choice("cutter"), page)
        except importer.InkscapePageRequired as error:
            page, accepted = QInputDialog.getInt(self, f"Choose {'an Inkscape' if error.kind == 'Inkscape' else 'a PDF'} Page",
                                                 "Page", 1, 1, error.count)
            if accepted:
                self.load_artwork(path, page)
            return
        except (OSError, ValueError) as error:
            self.message(str(error))
            return
        drawing, design_bytes, package, names, name, project = (
            opened.artwork, opened.design, opened.package, opened.names, opened.material, opened.project)
        self.clear_bundle()
        self.project_shapes = None
        self.design_mark_shape = None
        self.forget_sent_design()
        with self.editing():
            self.select("layout_preset", "")
            if package and project is not None:
                self.apply_project_page(project)
        # Kept with the artwork it came from: Save offers it only while that artwork is open.
        self.package_design = (drawing, design_bytes, project)
        self.use_artwork(drawing, path.name + (f" · Page {page}" if page else ""), kind=sources.CUT_FILE)
        if package:
            self.refresh_preset_choices(name)
            self.load_materials()
            self.load_preset()
            if project is not None and project.layers and package.send is None:
                self.use_artwork(drawing, path.name, "layer", editor_model.send_defaults(project, drawing),
                                 kind=sources.CUT_FILE, group_overrides=editor_model.send_overrides(project, drawing))
                self.package_design = (drawing, self.package_design[1], project)
            elif (saved := twomf.send_rows(package, names)) is not None:
                mode, rows = saved
                self.use_artwork(drawing, path.name, mode, kind=sources.CUT_FILE,
                                 group_overrides=editor_model.send_overrides(project, drawing) if project else None)
                self.package_design = (drawing, self.package_design[1], project)
                self.group_choices[mode] = rows
                self.change_group_mode(keep=False)
            if note := twomf.cutter_note(package, self.choice("cutter")):
                self.message(f"Opened {path.name}. {note}")

    def save_package(self):
        """Write the open design and the material as set now to a .2mf: a Studio3
        file as opened, or a design sent from Design with its layers and theirs."""
        artwork, design, project = getattr(self, "package_design", (None, None, None))
        if getattr(self, "reviewed_design", None) is not None:   # Send holds a design from Design
            design, project = None, self.reviewed_design
        elif (design is None and project is None) or artwork is not self.artwork:
            self.message("Open a Studio3 or .2mf file, or send from Design first. "
                         "A .2mf keeps materials.")
            return
        elif (project is not None and self.job is not None and not twomf.is_stencilcraft(design)
              and not editor_model.same_sheet(shown := self.job_project(self.job), project)):
            design, project = None, shown   # the sheet, mat or marks were changed in Send
        preset, settings = self.current_holder_profile()
        preset = replace(preset, settings=asdict(settings))
        mode = self.rendered_group_mode if self.artwork is not None else "simple"
        rows = {key: (enable.isChecked(), profile.currentData(), holder.currentData(), order.value())
                for key, (enable, profile, holder, order) in self.group_rows.items()}
        cutter = self.choice("cutter")
        try:
            design, materials, project, send = twomf.from_send(project, design, mode, rows, preset, cutter)
        except ValueError as error:
            self.message(str(error))
            return
        path = self.choose_output("Save Design and Material", Path(self.source_name).stem + ".2mf",
                                  "Cutline design and material (*.2mf)")
        if path is None:
            return
        if path.suffix.lower() != ".2mf":
            path = path.with_name(path.name + ".2mf")
            if path.exists():
                self.message(f"{path.name} already exists. Choose it in the dialog to replace it.")
                return
        try:
            twomf.write(path, design, materials, preset.name, project, cutter=cutter, send=send)
        except (OSError, ValueError) as error:
            self.message(str(error))
        else:
            self.message(f"Saved {path.name} with {', '.join(dict.fromkeys(m.name for m in materials))}.")

    def reset_artwork(self):
        if self.settings_locked():
            return
        self.clear_bundle()
        self.project_shapes = None
        self.design_mark_shape = None
        self.forget_sent_design()
        with self.editing():
            self.select("layout_preset", "")
        self.use_artwork(None, "", kind=sources.CARD)

    def use_artwork(self, drawing, label, send_mode="simple", group_defaults=None, *, kind=None,
                    group_overrides=None):
        self.artwork = drawing
        self.job_nest = None
        self.set_matrix_copy(None, restore_marks=kind != sources.DESIGN)   # a design brings its own setting
        self.group_overrides = group_overrides or {}
        self.source_kind = kind or (sources.CARD if drawing is None else sources.CUT_FILE)
        self.source_name = label
        # A document that says its kerf applies to output sets the tool holders' override.
        kerf_message = self.kerf_state.take(drawing.kerf if drawing is not None else None, label)
        self.sync_kerf()
        if kerf_message:
            self.message(kerf_message)
        self.clear_scan_result()
        self.group_choices.clear()
        if group_defaults:
            self.group_choices["layer"] = group_defaults
        headline = sources.headline(self.source_kind, "" if self.source_kind == sources.CARD else label)
        self.source_label.setText(headline + ("\n" + drawing.describe() if drawing else ""))
        if drawing and drawing.warnings:
            self.source_label.setText(self.source_label.text() + "\n" + "\n".join(drawing.warnings))
        sizes = sorted(geometry.SHEETS)
        document_size = drawing is not None and drawing.use_document_page
        if document_size:
            sizes.append("Document Size")
        with self.editing():
            selected = self.choice("sheet")
            set_choices(self.controls["sheet"], sizes, "Document Size" if document_size else (
                selected if selected in sizes else config.DEFAULT_SHEET))
            set_choices(self.controls["color"], {"": "All colors", **(
                {name: name for name in drawing.colors()} if drawing else {})}, "")
            self.select("send_mode", send_mode)
        self.change_group_mode(keep=False)

    def can_matrix_copy(self):
        return self.artwork is not None and self.bundle is None and not self.tuning and not self.settings_locked()

    def set_matrix_copy(self, copies, *, restore_marks=True):
        self.matrix_copy = matrix_copy.in_force(copies)
        self.last_matrix_copy = self.matrix_copy or self.last_matrix_copy
        self.sync_layout_marks(restore_marks)

    def sync_layout_marks(self, restore=True):
        """Copied and nested jobs are cut without the mark scan. A job cut where it was drawn gets the
        scan back if they turned it off, one copy a sheet too."""
        marks = self.controls["registration"]
        with self.editing():
            moved = self.job_nest or (self.matrix_copy and matrix_copy.moves_copies(self.matrix_copy))
            if moved and marks.isChecked():
                self.copies_hid_marks = True
                marks.setChecked(False)
            elif not moved:
                if self.copies_hid_marks and restore:
                    marks.setChecked(True)
                self.copies_hid_marks = False

    def open_nest_job(self):
        """Pack the job's objects onto the sheet, leaving the design as it is."""
        from .qt_nest_job import NestJobDialog

        if not self.can_matrix_copy():
            self.message("Open a cut file or send a design first. Printed sheets cannot be nested.")
            return None
        options = self.job_options()

        def chosen(nest):
            if not self.can_matrix_copy():
                return
            self.job_nest, self.last_job_nest = nest, nest or self.last_job_nest
            self.sync_layout_marks()
            self.rebuild()

        dialog = self.nest_job_dialog = NestJobDialog(
            options["imported"], job.sheet_size_mm(**options), self, active=self.job_nest is not None,
            options=self.job_nest or self.last_job_nest, registration=options["registration"])
        dialog.chosen.connect(chosen)
        dialog.open()
        return dialog

    def choose_copy_sheet(self, index):
        """Show and cut another of the sheets the copies are spread over."""
        if self.matrix_copy and not self.settings_locked() and 0 <= index != self.matrix_copy.sheet - 1:
            self.matrix_copy = replace(self.matrix_copy, sheet=index + 1)
            with self.editing():
                self.skip.clear()   # skipped paths were on the other sheet
            self.rebuild()

    def finish_copy_sheet(self, copies, layout):
        """A sheet of copies is cut: go to the next and ask for it. Only that answer sends it."""
        following = matrix_copy.next_sheet(copies, layout)
        if following is None or self.matrix_copy is not copies:
            return False
        self.choose_copy_sheet(following.sheet - 1)
        if following.sheet > 1:
            QTimer.singleShot(0, self, self.confirm_send)
        return True

    def open_matrix_copy(self):
        """Repeat the whole job in rows and columns on the sheet."""
        from .qt_matrix_copy import MatrixCopyDialog

        if not self.can_matrix_copy():
            self.message("Open a cut file or send a design first. Printed sheets cannot be copied.")
            return None
        options = self.job_options()
        sheet_mm = job.sheet_size_mm(**options)
        try:
            artwork = nest_job.in_job(options["imported"], self.job_nest, sheet_mm)
        except ValueError as error:
            self.message(str(error))
            return None

        def chosen(copies):
            if not self.can_matrix_copy():
                return
            self.set_matrix_copy(copies)
            with self.editing():
                self.skip.clear()   # the numbers belonged to the paths as they were
            self.rebuild()

        dialog = self.matrix_copy_dialog = MatrixCopyDialog(
            artwork, sheet_mm, self, active=self.matrix_copy is not None,
            options=matrix_copy.starting_options(self.last_matrix_copy, self.matrix_copy),
            registration=options["registration"])
        dialog.chosen.connect(chosen)
        dialog.open()
        return dialog

    def change_group_mode(self, keep=True):
        if keep and self.loading:
            return
        if keep and self.group_rows:
            self.group_choices[self.rendered_group_mode] = {
                key: (enable.isChecked(), profile.currentData(), holder.currentData(), order.value())
                for key, (enable, profile, holder, order) in self.group_rows.items()}
        while self.group_layout.count():
            self.group_layout.takeAt(0).widget().deleteLater()
        self.group_rows.clear()
        self.group_missing.clear()
        self.rendered_group_mode = mode = self.choice("send_mode") if self.artwork else "simple"
        if mode != "simple":
            groups = actions.group_paths(self.artwork.paths, mode)
            saved = self.group_choices.get(mode, {})
            for number, (key, paths) in enumerate(groups.items(), 1):
                enabled, profile, holder, order = saved.get(
                    key, (True, actions.CURRENT_SETTINGS, None, number))
                profiles = (actions.CURRENT_SETTINGS, *actions.HOLDER_SETTINGS.values(),
                            *sorted(presets.all_presets(self.choice("cutter"))))
                extra = (self.group_overrides.get(key) or ()) if mode == "layer" else ()
                missing = "" if profile in profiles else profile
                if missing:  # never cut a missing material with other settings unseen
                    enabled = False
                box = QGroupBox(f"{key} · {len(paths)} paths")
                self.group_layout.addWidget(box)
                form = Form(box)
                note = form.note("\n".join(send_sections.group_notes(extra, missing)))
                note.setVisible(bool(extra or missing))
                row = self.group_rows[key] = (
                    form.check("Send this group", enabled, self.rebuild),
                    form.choice("Preset", profiles, profile, self.rebuild),
                    form.choice("Tool holder", {None: "Use preset", 1: "1", 2: "2"}, holder, self.rebuild),
                    form.number("Send order", order, 1, len(groups), changed=self.rebuild))
                if missing:
                    self.group_missing[key] = missing
                    settle = lambda *_, key=key, note=note, extra=extra: self.settle_group_material(key, note, extra)
                    row[0].toggled.connect(settle)
                    row[1].currentIndexChanged.connect(settle)
        self.rebuild()

    def settle_group_material(self, key, note, extra):
        """The user has turned on or re-chosen a group whose material was missing: drop the note."""
        if self.group_missing.pop(key, None) is None:
            return
        note.setText("\n".join(send_sections.group_notes(extra)))
        note.setVisible(bool(extra))
        self.refresh_section_summaries()

    def group_assignments(self):
        rows = sorted(self.group_rows.items(), key=lambda item: item[1][-1].value())
        overrides = self.group_overrides if self.rendered_group_mode == "layer" else {}
        return tuple(actions.Assignment(key, profile.currentData(), holder.currentData(), overrides.get(key, ()))
                     for key, (enabled, profile, holder, _) in rows if enabled.isChecked())

    def blade_values(self):
        values = {key: self.blade[key].value() for key, *_ in BLADE_NUMBERS}
        values.update({key: self.blade[key].isChecked() for key, _ in BLADE_SWITCHES})
        values.update({key: self.blade[key].currentData() for key, _, _ in BLADE_CHOICES})
        for name in ("depth", "acceleration"):
            if values[name] < 0:
                values[name] = None
        device = graphtec.device_by_name(self.choice("cutter"))
        # While switching holders the controls still describe the outgoing draft.
        if (not device.autoblade or self.holder_state.active != 1 or self.tool_selection.manual_depth
                or values["blade_diameter_mm"] <= 0 or values["depth"] is None):
            values["depth"] = None
        values["pass_stages"] = graphtec.stage_depths(self.pass_stages, values["depth"])
        values.update(light_passes=0, light_force=None, light_speed=None, light_depth=None)
        return values

    def job_options(self, *, holder_profiles=True):
        mode = self.choice("send_mode") if self.artwork else "simple"
        artwork = self.artwork
        if artwork and mode == "simple" and self.choice("color") and not self.bundle:
            artwork = artwork.only(self.choice("color"))
        names = ("card", "engine", "cutter", "mode", "pattern", "mat", "end_position")
        options = {key: self.choice(key) for key in names}
        options["preset_name"] = self.choice("preset")
        options.update({key: self.controls[key].value() for key in (
            "radius_mm", "mark_inset_mm", "mark_length_mm", "mark_thickness_mm", "bleed_mm", "end_feed_mm")})
        options["mark_length_mm"] = options["mark_length_mm"] or None
        options["mark_insets_mm"] = (tuple(self.controls[key].value() for key in INSET_KEYS)
                                     if self.controls["separate_insets"].isChecked() else None)
        options["auto_search"] = self.controls["auto_search"].isChecked()
        options["registration"] = self.controls["registration"].isChecked()
        values = self.blade_values()
        for key in ("force", "speed", "passes", "depth"):
            options[key] = values.pop(key)
        device = graphtec.device_by_name(options["cutter"])
        if not device.two_tools:
            values["holder"] = 1
        options["manual_depth"] = self.tool_selection.manual_depth
        options["blade_options"] = values
        portrait = self.choice("portrait")
        source_sheet = self.choice("sheet")
        skip = tuple(int(s.strip()) for s in self.skip.text().replace(";", ",").split(",") if s.strip().isdecimal())
        options.update(imported=artwork, sheet=config.DEFAULT_SHEET if source_sheet == "Document Size" else source_sheet,
                       portrait=portrait if type(portrait) is bool else None, skip=skip,
                       use_document_page=source_sheet == "Document Size", offset_mm=(self.cal_x.value(), self.cal_y.value()),
                       send_mode=mode, assignments=self.group_assignments() if mode != "simple" else (),
                       copies=self.matrix_copy, nest=self.job_nest)
        if holder_profiles and mode != "simple":
            options["holder_profiles"] = self.holder_state.profiles(*self.current_holder_profile())
        self.kerf_built = options["holder_kerf"] = self.kerf_state.settings(
            self.blade_kerf_table, self.tool_selection, self.detected_tools)
        if options["end_position"] != "below":
            options["end_feed_mm"] = 0
        if artwork:
            options["weed_border_mm"] = self.controls["weed_border_mm"].value()
            options["weed_lines"] = self.choice("weed_lines") if options["weed_border_mm"] else "none"
        if self.design_mark_shape is not None:
            options["mark_square_mm"], options["mark_anchor"] = self.design_mark_shape
        if self.bundle:
            options.update(self.bundle.layout, engine="scm", mode=template.ROUNDED, bleed_mm=0, registration=True,
                           skip=(), imported=self.artwork)
        return options

    def update_enabled_fields(self):
        active = self.settings_locked()
        self.detected.setEnabled(not active and not self.checking_status)
        self.tool_picker.setEnabled(not active and not self.checking_status and bool(self.connection()[1]))
        for field in (self.kerf_field, self.kerf_join, self.kerf_limit, *self.blade_kerf_fields.values(),
                      *self.scan_offset_fields.values(), *self.start_shift_fields.values()):
            field.setEnabled(not active)
        device = graphtec.device_by_name(self.choice("cutter"))
        holders = self.blade["holder"].holders
        holders.button(1).setEnabled(not active and device.two_tools)
        holders.button(2).setEnabled(not active and device.two_tools)
        for group in self.group_rows.values():
            for field in group:
                field.setEnabled(not active)
        if active:
            for c in self.controls.values():
                c.setEnabled(False)
            for c in getattr(self, "stage_row_buttons", ()):
                c.setEnabled(False)
            for c in self.blade.values():
                c.setEnabled(False)
                if hasattr(c, "slider"):
                    c.slider.setEnabled(False)
            self.cutter_model.setEnabled(False)
            self.link.setEnabled(False)
            self.identifier.setEnabled(False)
            self.channel.setEnabled(False)
            self.skip.setEnabled(False)
            self.use_generated.setEnabled(False)
            for c in self.material_buttons():
                c.setEnabled(False)
            self.tested_preset_check.setEnabled(False)
            self.favorite_preset_btn.setEnabled(False)
            return
        for c in self.blade.values():
            c.setEnabled(True)
        for c in self.controls.values():
            c.setEnabled(True)
        for c in getattr(self, "stage_row_buttons", ()):
            c.setEnabled(True)
        self.cutter_model.setEnabled(not self.checking_status)
        self.link.setEnabled(not self.checking_status)
        self.identifier.setEnabled(not self.checking_status)
        self.channel.setEnabled(not self.checking_status)
        self.skip.setEnabled(True)
        for c in self.material_buttons():
            c.setEnabled(True)
        self.update_material_details()
        fixed_layout = self.bundle or layout_presets.is_published(self.artwork)
        for key in ("sheet", "portrait", "engine", "card", "mode", "radius_mm"):
            self.controls[key].setEnabled(not fixed_layout)
        if self.bundle_locked:
            for key in self.BUNDLE_LOCKED:
                self.controls[key].setEnabled(False)
            self.skip.setEnabled(False)
        for name, upper in (("force", device.max_pressure), ("speed", device.max_speed)):
            self.blade[name].setToolTip(f"{CONTROL_HELP[name]} Range on {DEVICES[device.name]} is 1–{upper}.")
        if hasattr(self, "range_warning"):
            short_name = DEVICES[device.name]
            warnings = actions.stage_range_warnings(self._effective_stages(), device, short_name)
            text = " ".join(warnings)
            self.range_warning.setText(text)
            self.range_warning.setVisible(bool(text) and not self.tuning)
        self.blade["holder"].setEnabled(device.two_tools)
        self.update_holder_labels()
        depth = self.blade["depth"]
        maximum = tooling.MANUAL_DEPTH if self.tool_selection.manual_depth else self.automatic_depth_maximum
        if depth.maximum() != maximum:
            with self.editing():
                depth.setMaximum(maximum)
                depth.slider.setMaximum(maximum)
        depth.setEnabled(device.autoblade and self.blade["holder"].value() == 1
                         and not self.tool_selection.manual_depth)
        self.blade["acceleration"].setEnabled(device.detects_tools)
        for field in QUICK_NUMBERS:
            control = self.blade[field]
            control.slider.setEnabled(control.isEnabled())
        self.blade["lift_head"].setEnabled(device.cameo3_on)
        corners = device.cameo3_on and self.blade["blade_diameter_mm"].value() > 0
        self.blade["sharpen_corners"].setEnabled(corners)
        # Lean panels: a setting's own values show only while it is on.
        for field in ("corner_start_mm", "corner_end_mm"):
            _show_row(self.overcut_form, self.blade[field], corners and self.blade["sharpen_corners"].isChecked())
        weed = self.weed_visibility.currentData()
        shown = weed == "Always" or (weed == "Auto" and self.artwork is not None)
        for field in ("weed_border_mm", "weed_lines"):
            _show_row(self.weed_form, self.controls[field], shown)
        self.controls["weed_border_mm"].setEnabled(self.artwork is not None)
        self.controls["weed_lines"].setEnabled(
            self.artwork is not None and self.controls["weed_border_mm"].value() > 0)
        self.controls["color"].setEnabled(
            self.artwork is not None and self.choice("send_mode") == "simple" and self.bundle is None)
        _show_row(self.media_form, self.controls["end_feed_mm"], self.choice("end_position") == "below")
        _show_row(self.registration_form, self.controls["auto_search"], self.controls["registration"].isChecked())
        for field in self.scan_offset_fields.values():
            _show_row(self.offsets_form, field, self.controls["registration"].isChecked()
                      and self.controls["auto_search"].isChecked())
        separate = self.controls["separate_insets"].isChecked()
        self.marks_form.setRowVisible(self.controls["mark_inset_mm"], not separate)
        for key in INSET_KEYS:
            self.marks_form.setRowVisible(self.controls[key], separate)
        self.group_mode_box.setVisible(self.shows_send_modes())
        self.group_box.setVisible(self.shows_cut_groups())
        can_reset = self.artwork is not None or self.bundle is not None
        self.use_generated.setEnabled(can_reset)
        self.use_generated.setVisible(can_reset)
        self.use_generated.setToolTip(
            "Discard custom template and use generated layout"
            if can_reset
            else "Already using the generated layout."
        )

    def edit_staged_passes(self, focus=0):
        from .qt_staged_passes import StagedPassesDialog

        if self.settings_locked() or self.tuning:
            return
        settings = graphtec.CutSettings(**self.blade_values())
        dialog = StagedPassesDialog(self, settings.stages(), focus=focus)

        def apply_stages():
            current = graphtec.CutSettings(**self.blade_values())
            if self.settings_locked() or current.holder != settings.holder:
                return
            stages = dialog.stages()
            # A tool reply can switch the blade to Manual while this dialog is open.
            if current.depth is None:
                stages = [replace(stage, depth=None) for stage in stages]
            self.set_blade_settings(current.with_stages(stages))

        dialog.accepted.connect(apply_stages)
        dialog.open()
        return dialog

    GUIDE_SLOT_KEYS = ("force", "speed", "depth")

    def add_guide_slots(self, form):
        """Cut Settings A and B: two settings to compare, each collapsible on
        its own. The dropdown by Cut One Pass picks which one cuts, and each
        pass records it by name."""
        self.guide_headers, self.guide_fields, self.guide_bodies = {}, {}, {}
        for name in ("A", "B"):
            header = QToolButton(text=f"Cut Settings {name}", checkable=True, arrowType=Qt.ArrowType.RightArrow,
                                 toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            header.setProperty("role", "disclosure")
            body = QWidget()
            fields = Form(body)
            fields.setContentsMargins(18, 0, 0, 4)
            self.guide_fields[name] = {}
            for key, label, low, high, step, decimals in BLADE_NUMBERS:
                if key in self.GUIDE_SLOT_KEYS:
                    field = fields.number(label, low, low, high, step, decimals,
                                          lambda name=name: self.change_guide_slot(name),
                                          slider=True, special_text=BLADE_VALUE_TEXT.get(key, ""))
                    field.setAccessibleName(f"Cut Settings {name} {label}")
                    self.guide_fields[name][key] = field
            self.add_depth_field(self.guide_fields[name]["depth"])
            form.addRow(header)
            form.addRow(body)
            form.setRowVisible(body, False)
            header.toggled.connect(lambda shown, name=name: self.show_guide_slot(name, shown))
            self.guide_headers[name], self.guide_bodies[name] = header, body
        self.guide_slot_form = form
        self.guide_slot_choice = QComboBox()
        set_choices(self.guide_slot_choice, {"A": "Cut Settings A", "B": "Cut Settings B"}, "A")
        self.guide_slot_choice.setAccessibleName("Settings for the next pass")
        self.guide_slot_choice.setToolTip("Cut settings for next pass")
        self.guide_slot_choice.currentIndexChanged.connect(lambda _i: self.use_guide_slot())

    @property
    def guide_slot(self):
        return self.guide_slot_choice.currentData()

    def guide_slot_values(self, name):
        return {key: (None if field.value() < 0 else field.value())
                for key, field in self.guide_fields[name].items()}

    def _refresh_guide_slot_header(self, name):
        if not hasattr(self, "guide_headers") or name not in self.guide_headers:
            return
        values = self.guide_slot_values(name)
        depth = "Manual" if values["depth"] is None else f"D{values['depth']}"
        self.guide_headers[name].setText(f"Cut Settings {name} · F{values['force']} S{values['speed']} {depth}")

    def _show_guide_slot_values(self, name, values):
        for key, field in self.guide_fields[name].items():
            blocked = field.blockSignals(True)
            field.setValue(-1 if values[key] is None else values[key])
            if hasattr(field, "slider"):
                field.slider.blockSignals(True)
                field.slider.setValue(field.value())
                field.slider.blockSignals(False)
            field.blockSignals(blocked)
        self._refresh_guide_slot_header(name)

    def start_guide_slots(self):
        """Compare the final stage (A) with the first stage (B)."""
        stages = graphtec.CutSettings(**self.blade_values()).stages()
        for name, stage in (("A", stages[-1]), ("B", stages[0])):
            self._show_guide_slot_values(name, {key: getattr(stage, key) for key in self.GUIDE_SLOT_KEYS})
        self.guide_headers["A"].setChecked(True)
        self.guide_slot_choice.setCurrentIndex(self.guide_slot_choice.findData("A"))

    def show_guide_slot(self, name, shown):
        self.guide_headers[name].setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.guide_slot_form.setRowVisible(self.guide_bodies[name], shown)

    def use_guide_slot(self):
        """The chosen setting is what the next pass is planned and checked with."""
        self.set_guide_blade_values(self.guide_slot_values(self.guide_slot))

    def change_guide_slot(self, name):
        self._refresh_guide_slot_header(name)
        if name == self.guide_slot:
            self.use_guide_slot()

    def sync_guide_slot(self):
        """Settings changed from elsewhere (Use Starting Settings, a material)
        land in the chosen setting."""
        if not hasattr(self, "guide_fields"):
            return
        values = {key: (None if self.blade[key].value() < 0 else self.blade[key].value())
                  for key in self.GUIDE_SLOT_KEYS}
        if values != self.guide_slot_values(self.guide_slot):
            self._show_guide_slot_values(self.guide_slot, values)

    @property
    def guide_pass_name(self):
        """Every pass records its setting; the history shows the names only
        once a spot has passes from both."""
        return self.guide_slot

    def _effective_stages(self):
        return graphtec.CutSettings(**self.blade_values()).stages()

    def _toggle_stages_expanded(self):
        self._stages_expanded = not self._stages_expanded
        self.update_staged_passes()

    def _make_stage_row(self, index: int, stage, *, show_depth: bool, divider: bool, locked: bool):
        row = StageRow()
        row.setProperty("role", "stageRow")
        row.setProperty("divider", divider)
        row.setCursor(Qt.CursorShape.PointingHandCursor)
        row.setEnabled(not locked)
        row.setToolTip(f"Edit Stage {index + 1}")
        row.clicked.connect(lambda _checked=False, i=index: self.edit_staged_passes(focus=i))
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(8)
        index_label = styled_label("", "stageIndex")
        index_label.setMinimumWidth(18)
        index_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        summary_label = QLabel()
        summary_label.setTextFormat(Qt.TextFormat.PlainText)
        summary_label.setWordWrap(True)
        summary_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        passes_label = styled_label("", "stagePasses")
        passes_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        passes_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        passes_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(index_label)
        layout.addWidget(summary_label, 1)
        layout.addWidget(passes_label)
        row.labels = (index_label, summary_label, passes_label)
        self._show_stage(row, index, stage, show_depth=show_depth)
        return row

    @staticmethod
    def _show_stage(row, index, stage, *, show_depth):
        for label, text in zip(row.labels, actions.format_stage_row(index + 1, stage, show_depth=show_depth)):
            label.setText(text)
        row.setAccessibleName(actions.format_stage_accessible_label(index + 1, stage, show_depth=show_depth))

    def _populate_stage_rows(self, stages, *, show_depth: bool):
        if len(stages) <= actions.EXCESS_STAGE_THRESHOLD:
            self._stages_expanded = False
        collapsible = len(stages) > actions.EXCESS_STAGE_THRESHOLD
        key = (stages, show_depth, self._stages_expanded)
        if key == self._stage_rows_key:
            return
        self._stage_rows_key = key
        visible, hidden_count = actions.visible_stage_entries(stages, expanded=self._stages_expanded)
        rows = (tuple(index for index, _stage in visible), hidden_count, self._stages_expanded)
        if rows == self._stage_rows_layout:
            # The same rows with new values. A click on a row can be what sets a typed number, and
            # the click is lost if its row is replaced.
            for row, (index, stage) in zip(self.stage_row_buttons, visible):
                self._show_stage(row, index, stage, show_depth=show_depth)
            return
        self._stage_rows_layout = rows
        while self.stage_list_layout.count():
            item = self.stage_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.stage_row_buttons = []
        self.stage_toggle_btn = None
        locked = self.settings_locked()

        def make_toggle():
            toggle = QPushButton(actions.staged_passes_toggle_label(hidden_count))
            toggle.setProperty("role", "stageToggle")
            toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle.setMinimumHeight(28)
            toggle.clicked.connect(self._toggle_stages_expanded)
            self.stage_toggle_btn = toggle
            return toggle

        if hidden_count > 0:
            head = visible[:actions.HEAD_STAGE_COUNT]
            tail = visible[actions.HEAD_STAGE_COUNT:]
            for pos, (index, stage) in enumerate(head):
                row = self._make_stage_row(index, stage, show_depth=show_depth, divider=pos > 0, locked=locked)
                self.stage_list_layout.addWidget(row)
                self.stage_row_buttons.append(row)
            self.stage_list_layout.addWidget(make_toggle())
            for index, stage in tail:
                row = self._make_stage_row(index, stage, show_depth=show_depth, divider=True, locked=locked)
                self.stage_list_layout.addWidget(row)
                self.stage_row_buttons.append(row)
        else:
            for pos, (index, stage) in enumerate(visible):
                row = self._make_stage_row(index, stage, show_depth=show_depth, divider=pos > 0, locked=locked)
                self.stage_list_layout.addWidget(row)
                self.stage_row_buttons.append(row)
            if collapsible:
                self.stage_list_layout.addWidget(make_toggle())

    def add_depth_field(self, field):
        self.depth_fields.append(field)
        field.slider.sliderReleased.connect(self.rebuild)

    def depth_held(self):
        return any(field.slider.isSliderDown() for field in self.depth_fields)

    def depth_in_use(self):
        """Whether Blade depth is being set: its slider is held, or it has the focus."""
        return self.depth_held() or any(
            field.window().focusWidget() in (field, field.slider) for field in self.depth_fields)

    def settle_stage_depths(self, *_focus):
        """Stages with no depth follow Blade depth while it is being set, and keep the one it is left at."""
        if self.pass_stages and not self.loading and not self.depth_in_use():
            values = self.blade_values()
            if values["depth"] is not None:
                self.pass_stages = values["pass_stages"]

    def update_staged_passes(self):
        # A material test uses the A/B controls and its own batch count.
        staged = bool(self.pass_stages) and not self.tuning
        stages = self._effective_stages() if staged else ()
        varying_depth = actions.stage_has_varying_depth(stages) if staged else False
        for key in QUICK_NUMBERS:
            # The depth row is never hidden while it is in use.
            visible = not self.tuning and (
                not staged or (key == "depth" and (not varying_depth or self.depth_in_use())))
            _show_row(self.cut_form, self.blade[key], visible)
        self.cut_form.setRowVisible(self.staged_passes_btn, not self.tuning and not staged)
        self.cut_form.setRowVisible(self.staged_passes_panel, staged)
        if staged:
            self.staged_passes_title.setText(
                actions.staged_passes_summary_title(sum(s.passes for s in stages), len(stages)))
            self._populate_stage_rows(stages, show_depth=varying_depth)

    def rebuild(self):
        if self.loading:
            return
        if self.active_job is not None:
            self.refresh_send()
            return
        self.restore_holder()
        self.update_enabled_fields()
        self.correct_detected_depth()
        self.settle_stage_depths()
        self.job = None
        problems = []
        title = "Layout checked"
        if self.bundle and self.artwork is None:
            title = "Cut paths unavailable" if self.bundle_row_error else "Cut file missing"
            summary = (self.bundle_row_error or
                       "Save the cut SVG from Printed Sheet before cutting directly.")
        else:
            try:
                options = self.job_options()
                if self.choice("layout_preset") in ("", *layout_presets.CARD_LAYOUTS):
                    with self.editing():
                        self.select("layout_preset", (self.bundle is None and
                                                      layout_presets.matching_card_layout(options)) or "")
                self.job = job.build(**options)
            except (ValueError, KeyError) as error:
                title = "Layout needs attention"
                summary = str(error)
            else:
                current = self.job
                problems = current.blocked
                caption = send_sections.material_summary(current)
                estimate = config.format_cut_estimate(current, include_paths=True)
                if estimate:
                    caption = f"{caption} · {estimate}"
                orientation = "portrait" if current.grid.portrait else "landscape"
                ver_text = confirmation.verification_statement(current)
                # What to do comes first; the verification detail last.
                summary = (f"{current.grid.sheet_name} {orientation} · "
                           f"{current.grid.sheet_w_mm:g} × {current.grid.sheet_h_mm:g} mm · "
                           f"{caption}")
                if problems:
                    title = "Layout needs attention"
                    summary += "\n" + problems[0]
                elif not current.registration:
                    title = "Layout checked · Registration off"
                    summary += "\nThe cutter uses sheet coordinates. Use a blank sheet."
                elif current.mask_hints:
                    summary += "\n" + current.cover_note()
                elif current.warnings:
                    summary += "\n" + current.warnings[0]
                summary += f"\n{ver_text}"
        marks = self.job.marks if self.job else None
        orientation_changed = self.checked_scm_orientation != layout_presets.is_published(self.artwork)
        if (self.pdf and not self.bundle and self.checked_marks is not None
                and (self.checked_marks != marks or orientation_changed)):
            self.invalidate_measurement(clear_image=orientation_changed)
            self.sheet_result.show_result(None, "Registration settings changed", "Check PDF Marks again.")
        self.set_summary_title(title)
        self.summary.setText(summary)
        diagnostics = ([f"{key}: {value}" for key, value in self.job.summary()] +
                       [f"{'OK' if row.ok else 'FAIL'} · {row.label}: {row.got}" for row in self.job.rows] +
                       list(dict.fromkeys((*problems, *self.job.warnings, *(h["text"] for h in self.job.mask_hints))))
                       if self.job else [summary])
        self.details.setPlainText("\n".join(diagnostics))
        self.preview.show_job(self.job)
        self.follow_send()
        self.refresh_send()

    def pending_design(self):
        """Why Design must be reviewed before Send's job is cut, or "": it has unsent edits, or shows another design."""
        return open_designs.pending_reason(self.design, self.reviewed_design, self.reviewed_document)

    def review_tab(self):
        if self.pending_design():
            return "Design"
        if self.bundle:
            if self.artwork is None or not self.bundle_checked:
                return "Sheet"
        elif self.pdf is not None and self.job and self.job.registration:
            if self.pdf_check_state != sheet.RegistrationDecision.PASSED:
                return "Sheet"
        return "Send"

    def follow_review(self):
        target = self.review_tab()
        if target == "Design":
            self.open_design()
        else:
            self.tabs.setCurrentIndex(self.tab(target))
            if target == "Sheet":
                action = self.measure_button
                if self.bundle_row_error:
                    action = self.sheet_page_number
                elif self.bundle and self.artwork is None:
                    action = self.bundle_export
                if action.isEnabled():
                    action.setFocus()
            elif self.send_button.isEnabled():
                self.send_button.setFocus()

    def send_refusal(self, plan, connection, *, scan_only=False):
        if self.sending:
            return send_sections.SENDING
        if self.checking_status:
            return send_sections.CHECKING_STATUS
        if reason := self.pending_design():
            return reason
        if self.bundle and (self.artwork is None or not self.bundle_checked):
            return send_sections.bundle_refusal(row_error=self.bundle_row_error, has_artwork=self.artwork is not None,
                                                check_state=self.pdf_check_state)
        if plan and plan.registration_steps() and self.pdf is not None:
            allowed, refusal = sheet.RegistrationDecision.evaluate(
                self.pdf_check_state, has_pdf=True, registration_on=True)
            if not allowed:
                return refusal
        if plan is None or self.job is not plan or plan.blocked:
            return "Review the current job and resolve its checks."
        if connection != self.connection():
            return "The cutter connection changed. Review the job again."
        refusal = cutters.usb_refusal(connection, plan.device, self.cutter_model.currentData())
        if refusal:
            return refusal
        if not connection[1]:
            return send_sections.SELECT_CUTTER
        if refusal := cutters.wireless_refusal(connection, self.verified_wireless):
            return refusal
        if scan_only and not plan.registration_steps():
            return "Turn on Scan for printed marks to test the scan."
        if not scan_only and plan.settings.passes <= 0:
            return send_sections.NO_PASSES
        return ""

    def shows_send_modes(self):
        if self.tuning or self.artwork is None:
            return False
        if self.choice("send_mode") != "simple":
            return True
        paths = getattr(self.artwork, "paths", None)
        if not isinstance(paths, (tuple, list)):
            return False
        return (len(actions.group_paths(paths, "line")) > 1
                or len(actions.group_paths(paths, "layer")) > 1
                or len(actions.group_paths(paths, "fill")) > 1)

    def shows_cut_groups(self):
        """Cut groups exist only for a grouped send; with nothing to list the
        box would be an empty frame."""
        return not self.tuning and self.artwork is not None and self.choice("send_mode") != "simple"

    def refresh_send(self):
        if self.loading or "Send" not in self.pages or not hasattr(self, "close_print_action"):
            return
        target = self.review_tab()
        self.cutter_box.setVisible(not self.tuning or not bool(self.connection()[1]))
        # Cutter model matters only when no cutter is chosen (prepare for a
        # model) or when one was forced; on Auto with a cutter chosen it
        # repeats what Selected cutter already says.
        self.cutter_form.setRowVisible(self.cutter_model, not (
            self.cutter_model.currentData() == cutters.AUTO and bool(self.detected.currentData())))
        # A material test uses its own blank sheet: hide the step switcher so
        # the whole inspector focuses on Dial In a Material.
        self.tabs.set_step_bar_visible(not self.tuning)
        self.group_mode_box.setVisible(self.shows_send_modes())
        self.group_box.setVisible(self.shows_cut_groups())
        self.registration_box.setVisible(not self.tuning)
        self.send_advanced.disclosure.setVisible(not self.tuning)
        if hasattr(self.send_advanced, "disclosure_holder"):
            self.send_advanced.disclosure_holder.setVisible(not self.tuning)
        self.send_advanced.setVisible(not self.tuning and self.send_advanced.disclosure.isChecked())
        self.settings_box.setVisible(True)
        self.tested_preset_row.setVisible(not self.tuning)
        self.preset_actions.setVisible(not self.tuning)
        self.guide_page.setVisible(self.tuning)
        self.update_staged_passes()
        # One column: the primary button is Send to Cutter, unless a step must
        # come first (an unchecked printed sheet, unsent Design changes); then
        # it names that step and takes you to it.
        self.review_button.setText("Review Printed Sheet" if target == "Sheet" else f"Review {target}")
        editable = not self.settings_locked()
        self.open_artwork_button.setEnabled(self.can_import_template())
        for control in (self.open_print_button, self.draw_in_design_btn):
            control.setEnabled(editable)
        self.close_print_action.setEnabled(editable and self.pdf is not None)
        self.update_sheet_controls()
        self.paired_cut_action.setEnabled(self.bundle is not None)
        self.package_action.setEnabled(self.can_save_package())
        can_reset = editable and (self.artwork is not None or self.bundle is not None)
        self.reset_layout_action.setEnabled(can_reset)
        self.use_generated.setEnabled(can_reset)
        self.use_generated.setVisible(self.artwork is not None or self.bundle is not None)
        for control in (self.nest_job_action, self.nest_job_button):
            control.setEnabled(self.can_matrix_copy())
        self.nest_job_button.setVisible(self.artwork is not None and self.bundle is None)
        self.nest_job_button.setText(nest_job.button_label(self.job_nest))
        self.matrix_copy_action.setEnabled(self.can_matrix_copy())
        self.matrix_copy_button.setEnabled(self.can_matrix_copy())
        self.matrix_copy_button.setVisible(self.artwork is not None and self.bundle is None)
        self.matrix_copy_button.setText(matrix_copy.button_label(self.matrix_copy))
        if self.job is not None or self.matrix_copy is None:   # a refused job keeps the sheets it had
            from .qt_matrix_copy import show_sheets
            self.copy_sheet_form.setRowVisible(self.copy_sheet, show_sheets(self.copy_sheet, self.job and self.job.copies))
        self.copy_sheet.setEnabled(self.can_matrix_copy())
        self.back_to_send.setText("Exit Material Test")
        self.back_to_send.setVisible(self.tuning)
        self.guide_send.setVisible(self.tuning)
        self.review_button.setVisible(not self.tuning and target != "Send")
        self.refresh_section_summaries()
        control = self.cut_control
        at_send = not self.tuning and target == "Send" and control is None
        self.send_button.setVisible(at_send)
        self.scan_button.setVisible(not self.tuning and bool(self.job and self.job.registration_steps()))
        self.corner_button.setVisible(not self.tuning)
        for control_button in (self.pause_cut, self.cancel_cut):
            control_button.setVisible(control is not None)
        if control is not None:
            if self.design is not None and self.design.sidebar_holder.isHidden():
                self.design.set_sidebar_visible(True, persist=False)
            pause_text, pause_enabled, cancel_text, cancel_enabled = control.buttons
            self.pause_cut.setText(pause_text)
            self.pause_cut.setEnabled(pause_enabled)
            self.cancel_cut.setText(cancel_text)
            self.cancel_cut.setEnabled(cancel_enabled)
        reason = self.send_refusal(self.job, self.connection())
        self.send_button.setEnabled(not reason)
        self.corner_button.setEnabled(not reason)
        self.scan_button.setEnabled(not self.send_refusal(self.job, self.connection(), scan_only=True))
        connection = self.connection()
        self.test_button.setEnabled(not self.busy and (
            not cutters.wireless_refusal(connection, self.verified_wireless)))
        machine_reason = self.machine_calibration_reason(connection)
        for name in ("machine_read", "machine_squares", "machine_offset", "machine_lines",
                     "machine_distance", "machine_refine", "machine_reset"):
            if hasattr(self, name):
                widget = getattr(self, name)
                widget.setEnabled(not machine_reason)
                default_tip = "Set the cutter's offset and distance back to zero." if name == "machine_reset" else ""
                widget.setToolTip(machine_reason or default_tip)
        if hasattr(self, "machine_sheet"):
            self.machine_sheet.setText("Save Sheet…")
        if hasattr(self, "machine_offset_box"):
            dx, dy = config.cut_offset()
            has_offset = bool(dx or dy)
            self.machine_offset_box.setVisible(has_offset)
            if has_offset:
                self.machine_offset_warning.setText(
                    MACHINE_CALIBRATION["software_offset_warning"].format(dx=dx, dy=dy))
        if hasattr(self, "machine_refine_along") and connection[1] and connection != self._machine_readings_connection:
            if self._machine_readings_connection is not None:   # another cutter's distances
                self.clear_machine_distances()
            self._machine_readings_connection = connection
        if hasattr(self, "machine_status") and not self.checking_status:
            if self._machine_cal_connection != connection:
                self._machine_cal = None
                self._machine_cal_connection = None
            known = self._machine_cal if self._machine_cal_connection == connection else None
            # When calibration can't run, say why where the eye lands first.
            self.machine_status.setText(machine_reason if machine_reason and known is None
                                        else self.format_machine_status(known))
        self.update_machine_distance_preview()
        can_check = not self.busy and bool(self.connection()[1])
        self.refresh_cutter.setEnabled(can_check)
        if self.bundle and self.report is not None and not self.bundle_checked:
            self.set_summary_title("PDF registration needs attention")
        self.update_guide()
        self.update_tuning_preview()
        if control is not None:
            self.footer_warning_icon.hide()
            self.footer_status.setText(control.status_text)
        elif not self.tuning:
            display_job = self.active_job or self.job
            is_send_page = self.tabs.currentIndex() == self.tab("Send")
            if reason in send_sections.MISSING_CUTTER_REASONS and not is_send_page:
                self.footer_warning_icon.hide()
                self.footer_status.setProperty("role", "body")
                self.footer_status.style().unpolish(self.footer_status)
                self.footer_status.style().polish(self.footer_status)
                self.footer_status.setText("No cutter connected.")
            else:
                self.footer_warning_icon.setVisible(bool(reason))
                self.footer_status.setProperty("role", "warning" if reason else "body")
                self.footer_status.style().unpolish(self.footer_status)
                self.footer_status.style().polish(self.footer_status)
                if reason:
                    status_text = reason
                else:
                    status_text = send_sections.footer_summary(display_job)
                    estimate = config.format_cut_estimate(display_job)
                    if estimate:
                        status_text = f"{status_text} · {estimate}"
                self.footer_status.setText(status_text)

    def confirm(self, title, prompt, *, confirm_label="Continue", destructive=False, details=None,
                checkbox_label=None, on_checked=None):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(prompt)
        if details:
            box.setDetailedText(details)
        checkbox = None
        if checkbox_label:
            checkbox = QCheckBox(checkbox_label, box)
            box.setCheckBox(checkbox)
        btn = box.addButton(
            confirm_label or "Continue",
            QMessageBox.ButtonRole.DestructiveRole if destructive else QMessageBox.ButtonRole.AcceptRole,
        )
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setIcon(QMessageBox.Icon.Warning if destructive else QMessageBox.Icon.Information)
        box.exec()
        accepted = box.clickedButton() == btn
        if accepted and checkbox is not None and checkbox.isChecked() and on_checked is not None:
            on_checked()
        return accepted

    def select_open(self, title, filters, *, options=QFileDialog.Option(0)):
        value, _ = QFileDialog.getOpenFileName(self, title, "", filters, options=options)
        return Path(value) if value else None

    def choose_output(self, title, name, filters=""):
        """Sheets and files start in the last folder saved to, else Downloads."""
        value, _ = QFileDialog.getSaveFileName(self, title, str(config.save_folder() / name), filters)
        if not value:
            return None
        config.remember_save_folder(value)
        return Path(value)

    def export_job(self):
        if self.job is None:
            self.message("Build the layout before exporting.")
            return
        plan = self.job
        folder = QFileDialog.getExistingDirectory(self, "Export Cut Templates", str(config.template_dir()))
        if folder:
            try:
                job.write_templates(plan, self.job_name(plan), Path(folder))
            except (OSError, ValueError) as error:
                self.message(str(error))
            else:
                self.message(f"Exported templates to {folder}.")

    @staticmethod
    def job_name(plan):
        return f"{plan.grid.sheet_name.lower()}-{plan.grid.card.name}-{plan.grid.cols}x{plan.grid.rows}-{plan.mode}"

    def dump_stream(self):
        if self.job is None:
            self.message("Build the layout before exporting.")
            return
        plan = self.job
        path = self.choose_output("Save Cutter Commands", self.job_name(plan) + ".bin")
        if path:
            try:
                path.write_bytes(plan.stream)
            except OSError as error:
                self.message(str(error))
            else:
                self.message(f"Saved {path.name}.")

    def invalidate_measurement(self, *, clear_image=False):
        self.sheet_token = self.report = None
        self.bundle_checked = False
        self.pdf_check_state = sheet.RegistrationDecision.NONE
        self.checked_marks = None
        self.preview.report = None
        self.clear_scan_result()
        if clear_image:
            self.preview.show_pdf()
            self.preview_mode.hide()

    BUNDLE_LOCKED = ("layout_preset", "sheet", "portrait", "engine", "card", "mode", "radius_mm",
                     "pattern", "mark_inset_mm", "separate_insets", *INSET_KEYS, "mark_length_mm",
                     "mark_thickness_mm", "bleed_mm", "registration")

    def lock_bundle_controls(self, locked):
        self.bundle_locked = bool(locked)
        self.update_enabled_fields()

    def clear_bundle(self):
        if self.bundle:
            self.bundle = None
            self.bundle_export.hide()
            self.bundle_print.hide()
            self.lock_bundle_controls(False)
            self.clear_printed_sheet()

    def update_sheet_controls(self):
        loaded = self.pdf is not None
        editable = not self.settings_locked()
        self.close_print.setEnabled(editable and loaded)
        self.close_print.setToolTip("Close the open PDF." if loaded else "No print file open.")
        checking = self.pdf_check_state == sheet.RegistrationDecision.CHECKING
        can_measure = editable and loaded and self.bundle_row_error is None
        self.measure_button.setEnabled(can_measure and not checking)
        self.measure_button.setText("Checking PDF Marks…" if checking else "Check PDF Marks")
        self.measure_button.setToolTip(
            "Measure printed registration marks on the open PDF."
            if can_measure
            else (self.bundle_row_error or "Open a PDF first.")
        )
        self.sheet_dpi.setEnabled(editable and loaded)
        # Before a PDF is open the section is one note and one button.
        self.close_print.setVisible(loaded)
        self.measure_button.setVisible(loaded)
        self.sheet_form.setRowVisible(self.sheet_page_number, loaded)
        self.sheet_result_box.setVisible(loaded)
        self.sheet_advanced.disclosure.setVisible(loaded)
        if hasattr(self.sheet_advanced, "disclosure_holder"):
            self.sheet_advanced.disclosure_holder.setVisible(loaded)
        self.sheet_advanced.setVisible(loaded and self.sheet_advanced.disclosure.isChecked())
        self.sheet_page_label.setText("Matched sheet" if self.bundle else "PDF page")
        self.sheet_page_number.setEnabled(editable and loaded and (not self.bundle or len(self.bundle.rows) > 1))

    def clear_printed_sheet(self):
        self.pdf = self.bundle_row_error = None
        self.invalidate_measurement(clear_image=True)
        self.sheet_file.setText("No print file open.")
        self.sheet_result.show_result(None, "Not checked")
        with self.editing():
            self.sheet_page_number.setRange(1, 999)
            self.sheet_page_number.setValue(1)
        self.update_sheet_controls()

    def close_printed_sheet(self):
        if self.settings_locked():
            return
        if self.bundle:
            self.reset_artwork()
        else:
            self.clear_printed_sheet()
            self.refresh_send()

    def save_bundle_file(self):
        matched, row = self.bundle, self.current_bundle_row()
        if matched is None:
            return
        try:
            name = matched.cut_file_name(row)
            path = self.choose_output("Save Paired Cut File", name)
            if path:
                self.message(f"Saved {matched.save_cut_file(row, path).name}.")
        except bundle.BundleError as error:
            self.message(str(error))

    def save_bundle_print(self):
        matched = self.bundle
        if matched is None:
            return
        path = self.choose_output("Save Print PDF", Path(matched.pdf).name)
        if path:
            try:
                self.message(f"Saved {matched.save_print_pdf(path).name}. Print at actual size.")
            except bundle.BundleError as error:
                self.message(str(error))

    def open_sheet(self):
        if self.settings_locked():
            return
        path = self.select_open("Open Print File", "Print files (*.pdf *.PDF *.zip *.ZIP)",
                                options=QFileDialog.Option.HideNameFilterDetails)
        if path:
            self.open_sheet_path(path)

    def open_sheet_path(self, path):
        if self.settings_locked():
            return
        if path.suffix.casefold() == ".zip" or zipfile.is_zipfile(path):
            try:
                self.load_bundle(path)
            except (OSError, ValueError) as error:
                self.message(str(error))
            else:
                self.tabs.setCurrentIndex(self.tab("Sheet"))
            return
        if self.bundle:
            self.reset_artwork()
        self.pdf = path
        self.sheet_file.setText(path.name)
        with self.editing():
            self.sheet_page_number.setValue(1)
        self.update_sheet_controls()
        self.measure_sheet()
        self.tabs.setCurrentIndex(self.tab("Sheet"))

    def load_bundle(self, path):
        matched = bundle.load(path)
        first = matched.first_cut
        row = matched.rows[first]
        drawing = matched.artwork(row) if "svg" in row else None
        self.clear_bundle()
        self.bundle, self.pdf = matched, path
        self.bundle_export.show()
        self.bundle_print.show()
        self.project_shapes = None
        self.design_mark_shape = None
        self.forget_sent_design()
        self.lock_bundle_controls(True)
        with self.editing():
            self.select("layout_preset", "")
            self.sheet_page_number.setRange(1, len(matched.rows))
            self.sheet_page_number.setValue(first + 1)
        self.use_bundle_row(row, drawing)

    def use_bundle_row(self, row, drawing, error=None):
        self.invalidate_measurement(clear_image=True)
        self.bundle_row_error = error
        self.sheet_file.setText(
            f"{self.pdf.name} · {self.bundle.describe(row)}\n"
            + self.bundle.mat_placement())
        self.use_artwork(drawing, self.pdf.name if self.pdf else (row.get("svg") or row["cutFile"]),
                         kind=sources.PRINT_AND_CUT)
        self.update_sheet_controls()
        if error:
            self.sheet_result.show_result(False, "Could not open cut paths", error)
        else:
            self.measure_sheet()

    def current_bundle_row(self):
        return self.bundle.rows[self.sheet_page_number.value() - 1] if self.bundle else None

    def change_sheet_page(self):
        if self.loading or self.settings_locked():
            return
        if self.bundle:
            row = self.current_bundle_row()
            try:
                drawing = self.bundle.artwork(row) if "svg" in row else None
            except (OSError, ValueError) as error:
                self.use_bundle_row(row, None, str(error))
            else:
                self.use_bundle_row(row, drawing)
        else:
            self.measure_sheet()

    def measure_sheet(self):
        path, matched, current = self.pdf, self.bundle, self.job
        if self.loading:
            return
        # The command palette reaches here with nothing to check; the button is disabled then.
        if self.settings_locked():
            self.message("Wait for the cutter to finish before checking PDF marks.")
            return
        if path is None or self.bundle_row_error:
            self.message(self.bundle_row_error or "Open a PDF first.")
            return
        if not matched and not current:
            self.message("Check the layout before measuring the sheet.")
            return
        from . import sheet

        self.invalidate_measurement(clear_image=True)
        self.pdf_check_state = sheet.RegistrationDecision.CHECKING
        token = self.sheet_token = object()
        self.sheet_result.show_result(None, "Checking PDF marks…")
        self.refresh_send()
        row = self.current_bundle_row()
        marks = matched.marks() if matched else current.marks
        self.checked_marks = marks
        dpi, page = self.sheet_dpi.currentData(), self.sheet_page_number.value()
        orient_scm = layout_presets.is_published(self.artwork)
        self.checked_scm_orientation = orient_scm

        def work():
            if matched:
                report, image = matched.measure(row, marks, dpi)
            else:
                report, image = sheet.measure_preview(path, marks, page, dpi, orient_scm=orient_scm)
            png = io.BytesIO()
            image.save(png, format="PNG")
            return report, report.problems(marks.sheet_w_mm, marks.sheet_h_mm), png.getvalue()

        def done(value, error):
            if self.sheet_token is not token:
                return
            if error:
                self.pdf_check_state = sheet.RegistrationDecision.ERROR
                self.sheet_result.show_result(False, "Could not check PDF marks", str(error))
                self.sheet_marks_details.clear()
                self.sheet_marks_details.hide()
                self.sheet_marks_toggle.hide()
            else:
                report, issues, png = value
                self.report = report
                self.bundle_checked = bool(matched) and not issues
                self.pdf_check_state = (sheet.RegistrationDecision.FAILED if issues
                                        else sheet.RegistrationDecision.PASSED)
                self.sheet_result.show_result(not issues, *report.result(issues))
                mark_lines = "\n".join(mark.describe() for mark in report.marks)
                self.sheet_marks_details.setText(mark_lines)
                self.sheet_marks_toggle.setChecked(False)
                self.sheet_marks_toggle.setVisible(bool(mark_lines))
                self.sheet_marks_details.hide()
                self.preview.show_pdf(png, (report.page_w_mm, report.page_h_mm), report)
                self.preview_mode.show()
            self.refresh_send()

        self.tasks.run(work, done)

    def connection(self):
        mode = self.link.currentData()
        if mode == "auto":
            endpoint = self.detected.currentData() or None
            if endpoint and endpoint[0] in bluetooth.BLUETOOTH_MODES:
                return endpoint[0], endpoint[1], None
            return mode, endpoint, None
        return mode, self.identifier.text().strip() or None, self.channel.value() if mode == "bluetooth" else None

    open_link = staticmethod(cutters.open_link)

    def change_model(self):
        model = self.cutter_model.currentData()
        if model in DEVICES:
            self.select("cutter", model)
        elif model == cutters.AUTO:
            self.device_selected()
        self.change_target()

    def refresh_usb(self):
        if self.busy or self.link.currentData() != "auto":
            return
        if cutters.usb_choices():
            self._startup_wireless_autoconnect = False
        self._refresh_cutter_list()
        self._update_scan_ui()
        if self.search_pending and not self.wireless_scanning and not self.busy:
            self.search_pending = False
            self.refresh_wireless(search=True)

    def _refresh_cutter_list(self):
        choices = {**cutters.usb_choices(), **self.wireless_choices}
        if cutters.wireless_endpoint(self.preferred_endpoint) and self.preferred_endpoint not in choices:
            self.preferred_endpoint = self.verified_wireless = None
        items = {"": "Select a cutter", **choices}
        if [(self.detected.itemData(i), self.detected.itemText(i)) for i in range(self.detected.count())] != list(items.items()):
            preferred = self.preferred_endpoint
            if cutters.wireless_endpoint(preferred) and self.verified_wireless != (*preferred, None):
                selected = ""
            else:
                selected = cutters.detected_choice(choices, preferred) or ""
            same_cutter = selected and (selected, choices[selected]) == (
                self.detected.currentData(), self.detected.currentText())
            set_choices(self.detected, items, selected)
            if same_cutter:
                return
            self.device_selected()
            if not selected:   # otherwise device_selected is reading its status
                self.set_cutter_status("Select a cutter." if choices else cutters.NO_CUTTER_TEXT)


    def refresh_wireless(self, search=False):
        """Refresh the wireless list; a search also listens for unpaired
        Classic cutters (13 s), and is only run when asked for."""
        if search and (self.wireless_scanning or self.busy):
            self.search_pending = True   # run it once the window is free
            self._update_scan_ui()
            return
        if self.busy or self.wireless_scanning:
            return
        if self.link.currentData() != "auto":
            connection = self.connection()
            if (not search and connection == self.verified_wireless
                    and cutters.refresh_reads(connection, self.verified_wireless)):
                self.check_device(quiet=True)
            return
        self.wireless_scanning = True
        self._update_scan_ui()
        self.tasks.run(lambda: cutters.wireless_choices(search=search), self._wireless_done)

    def _wireless_done(self, value, error):
        self.wireless_scanning = False
        selected = self.detected.currentData()
        last_label = self.wireless_choices.get(selected)
        self.wireless_choices = dict(value) if not error else {}
        if last_label and cutters.wireless_endpoint(selected):
            # The selected cutter keeps the label it was chosen under, found again or not. A scan
            # can name it differently (an advertisement without its name), and a changed label
            # rebuilds the list, which reads the cutter's status as if it had just been chosen.
            self.wireless_choices[selected] = last_label
        self.refresh_usb()
        self._update_scan_ui()
        startup = self._startup_wireless_autoconnect
        self._startup_wireless_autoconnect = False
        if (startup and not error and not self.busy and self.active_job is None
                and self.link.currentData() == "auto"):
            choices = {**cutters.usb_choices(), **self.wireless_choices}
            auto = cutters.startup_wireless_choice(
                choices, config.known_wireless_cutters(),
                preferred=self.preferred_endpoint or self.detected.currentData() or None,
            )
            if auto is not None:
                self.preferred_endpoint = auto
                self.check_device(pending="Connecting…", endpoint=auto)
                return
        if (cutters.wireless_endpoint(self.detected.currentData())
                and cutters.refresh_reads(self.connection(), self.verified_wireless)):
            self.check_device()

    def on_scan_cutters(self):
        if self.link.currentData() == "auto":
            self.refresh_usb()
            self.refresh_wireless(search=True)
        else:
            self.find_cutters()

    def _update_scan_ui(self):
        """With no cutter available, offer a scan under the status and say
        what is happening; once there is one, the actions below suffice."""
        none = self.detected.count() <= 1 and (self.link.currentData() == "auto"
                                               or not self.identifier.text().strip())
        scanning = (self.wireless_scanning or self.search_pending if self.link.currentData() == "auto"
                    else self.manual_scanning)
        self.cutter_form.setRowVisible(self.scan_cutters, none)
        self.scan_cutters.setEnabled(not scanning and not self.busy)
        self.discover.setVisible(not none)
        if none:
            self.connection_status.setText(cutters.SCANNING_TEXT if scanning else cutters.NO_CUTTER_TEXT)

    def change_connection(self):
        mode = self.link.currentData()
        if not self.loading:
            self._startup_wireless_autoconnect = False
        self.preferred_endpoint = None
        self.verified_wireless = None
        self.advanced_connection_form.setRowVisible(self.identifier, mode != "auto")
        self.advanced_connection_form.setRowVisible(self.channel, mode == "bluetooth")
        self.identifier.clear()
        set_choices(self.detected, {"": "Select a cutter"}, "")
        self.change_target()
        if mode == "auto" and not self.loading:
            self.refresh_usb()
        self._update_scan_ui()

    def change_target(self):
        if self.tools_connection is not None and self.tools_connection != self.connection():
            self.detected_tools = ()
            self.tools_connection = self.corrected_tools = None
        if self._machine_cal_connection is not None and self._machine_cal_connection != self.connection():
            self.reset_machine_calibration_status()
        changed = self.update_holder_labels()
        self.tool_picker.setEnabled(not self.busy and self.active_job is None and bool(self.connection()[1]))
        self._set_usb_access_needed(False)
        self.set_cutter_status("Cutter status not checked.")
        self.clear_scan_result()
        if changed:
            self.rebuild()
        else:
            self.refresh_send()

    def set_cutter_status(self, text):
        self.connection_status.setText(text)

    def update_holder_labels(self):
        device = graphtec.device_by_name(self.choice("cutter"))
        changed = self.tool_selection.bind(self.connection(), device)
        holder = self.blade["holder"].value() if device.two_tools else 1
        choices = tooling.tool_choices(device)
        selected = self.tool_selection.selected(holder)
        if list(choices) != [self.tool_picker.itemData(i) for i in range(self.tool_picker.count())]:
            set_choices(self.tool_picker, choices, selected)
        else:
            blocked = self.tool_picker.blockSignals(True)
            self.tool_picker.setCurrentIndex(self.tool_picker.findData(selected))
            self.tool_picker.blockSignals(blocked)
        labels = tooling.holder_labels(self.detected_tools, device, self.tool_selection)
        picker = self.blade["holder"].holders
        for slot in (1, 2):
            label = labels[slot - 1] if slot <= len(labels) else f"Tool Holder {slot}"
            tab = picker.button(slot)
            tab.setText(label.replace(" · ", "\n", 1))
            tab.setAccessibleName(label)
            tab.setToolTip(f"{label} (manually selected)" if self.tool_selection.selected(slot) else label)
        self.sync_kerf()
        return changed

    def change_tool_selection(self):
        if self.loading or self.active_job is not None or self.busy or not self.connection()[1]:
            return
        device = graphtec.device_by_name(self.choice("cutter"))
        holder = self.blade["holder"].value() if device.two_tools else 1
        choice = self.tool_picker.currentData()
        self.tool_selection.select(holder, choice)
        self.rebuild()

    def apply_tool_detection(self, codes):
        """Take a holder reply, label the tabs, and send depth back to manual once."""
        self.detected_tools = tuple(codes)
        self.tools_connection = self.connection()
        self.update_holder_labels()
        self.correct_detected_depth()
        # A blade just reported can bring its own kerf: the job is rebuilt for it, so what
        # was checked is what the blade will cut.
        if self.kerf_state.settings(self.blade_kerf_table, self.tool_selection, self.detected_tools) != self.kerf_built:
            self.rebuild()

    def correct_detected_depth(self):
        # Not under a held slider, whose next move would undo it: letting go asks again.
        if self.active_job is not None or self.busy or self.tool_selection.selected(1) or self.depth_held():
            return
        device = graphtec.device_by_name(self.choice("cutter"))
        if device.two_tools and self.blade["holder"].value() != 1:
            return
        if not self.detected_tools or self.corrected_tools == self.detected_tools:
            return
        self.corrected_tools = self.detected_tools
        depth, reason = tooling.depth_correction(self.detected_tools, self.blade["depth"].value())
        if depth is None:
            return
        self.blade["depth"].setValue(depth)
        self.set_cutter_status(reason)
        self.message(reason)

    def detect_tools(self):
        """Read the installed tools once for this connection, in the background."""
        connection = self.connection()
        device = graphtec.device_by_name(self.choice("cutter"))
        if (self.busy or self.active_job is not None or not connection[1]
                or not device.detects_tools or self.tools_connection == connection):
            return

        self.checking_status = True
        self.update_enabled_fields()
        self.refresh_send()

        def work():
            with self.open_link(connection) as cutter:
                return cutter.tool_codes()

        def done(codes, error):
            self.checking_status = False
            self.update_enabled_fields()
            if connection == self.connection():
                if error:
                    self.detected_tools = ()
                    self.tools_connection = connection
                    self.update_holder_labels()
                else:
                    self.apply_tool_detection(codes)
            else:
                self.detect_tools()
            self.refresh_send()

        self.tasks.run(work, done)

    def select_detected(self):
        self._startup_wireless_autoconnect = False
        mode = self.link.currentData()
        item = self.detected.currentData() or None
        if mode == "auto":
            self.preferred_endpoint = item
            endpoint = item if cutters.wireless_endpoint(item) else None
        else:
            endpoint = (mode, item) if item else None
        if endpoint:
            blocked = self.detected.blockSignals(True)
            self.detected.setCurrentIndex(0)
            self.detected.blockSignals(blocked)
            if mode != "auto":
                self.identifier.clear()
            self.change_target()
            pending = "Pairing with cutter…" if cutters.unpaired(endpoint) else "Connecting…"
            self.check_device(pending=pending, endpoint=endpoint)
            return
        self.device_selected()

    def device_selected(self):
        identifier = self.detected.currentData()
        if self.link.currentData() == "auto":
            model = cutters.auto_model(identifier, self.detected.currentText()) if identifier else None
            if model and self.cutter_model.currentData() == cutters.AUTO:
                self.select("cutter", model.name)
            self.change_target()
            if identifier:
                # As in Studio, choosing a cutter reads its status, so the window
                # never calls a paired cutter that is switched off "connected";
                # one a search found is paired first.
                name = self.detected.currentText().split(" · ")[0]
                self.check_device(pending=f"Pairing with {name}…" if cutters.unpaired(identifier)
                                  else "Reading cutter status…")
            return
        self.identifier.setText(identifier or "")
        device = bluetooth.advertised_model(self.detected.currentText().split(" · ")[0])
        if device and self.cutter_model.currentData() == cutters.AUTO:
            self.select("cutter", device.name)
        self.detect_tools()

    def find_cutters(self):
        mode = self.link.currentData()
        if mode == "auto":
            self.refresh_usb()
            self.refresh_wireless(search=True)
            return
        self.discover.setEnabled(False)
        self.manual_scanning = True
        self._update_scan_ui()
        self.connection_status.setText("Searching for Bluetooth cutters…")

        def done(devices, error):
            self.discover.setEnabled(True)
            self.manual_scanning = False
            if mode != self.link.currentData():
                self._update_scan_ui()
                return
            if error:
                self.connection_status.setText(str(error))
                return
            set_choices(self.detected, {"": "Select a cutter", **{
                identifier: f"{name or 'Unnamed'} · {identifier}" for identifier, name in devices}}, "")
            self.connection_status.setText("Select a cutter from the list." if devices else "No cutters found.")
            self._update_scan_ui()

        self.tasks.run(lambda: cutters.discover_desktop(mode), done)

    def check_device(self, pending="Reading cutter status…", *, endpoint=None, quiet=False):
        """Read the cutter's status. `quiet` is the periodic check that keeps the link open: it leaves
        the window usable and the status line as it is until the answer comes."""
        original = self.connection()
        automatic = self.link.currentData() == "auto"
        connection = (*endpoint, None if automatic else original[2]) if endpoint else original
        if self.busy or self.active_job is not None:
            return
        if connection[0] != "auto" and not connection[1]:
            self.message("Select a Bluetooth cutter.")
            return
        if not quiet:
            self.checking_status = True
            self.update_enabled_fields()
            self.set_cutter_status(pending)
            self.refresh_send()

        def work():
            with self.open_link(connection) as cutter:
                return cutters.read_status(cutter, firmware=connection[0] in bluetooth.BLUETOOTH_MODES)

        def done(value, error):
            self.checking_status = False
            self.update_enabled_fields()
            if original == self.connection():
                if connection[0] in bluetooth.BLUETOOTH_MODES:
                    self.verified_wireless = None if error else connection
                    if not error:
                        try:
                            config.remember_wireless_cutter(connection[0], connection[1])
                        except OSError:
                            pass
                    wireless = endpoint or self.detected.currentData()
                    if error and automatic and cutters.wireless_endpoint(wireless):
                        self.wireless_choices.pop(wireless, None)
                        self.preferred_endpoint = None
                        self._refresh_cutter_list()
                        self._update_scan_ui()
                    elif error and not automatic:
                        index = self.detected.findData(connection[1])
                        if index > 0:
                            blocked = self.detected.blockSignals(True)
                            self.detected.setCurrentIndex(0)
                            self.detected.removeItem(index)
                            self.detected.blockSignals(blocked)
                            if self.identifier.text().strip() == connection[1]:
                                self.identifier.clear()
                    elif endpoint:
                        blocked = self.detected.blockSignals(True)
                        self.detected.setCurrentIndex(self.detected.findData(endpoint if automatic else endpoint[1]))
                        self.detected.blockSignals(blocked)
                        if not automatic:
                            self.identifier.setText(endpoint[1])
                        self.change_target()
                self.set_cutter_status(cutters.status_failure_text(error) if error else value[1])
                self._set_usb_access_needed(isinstance(error, transport.UsbPermissionError))
                if not error and self.cutter_model.currentData() == cutters.AUTO:
                    self.select("cutter", value[0].name)
                if not error and value[2] is not None:
                    self.apply_tool_detection(value[2])
                if not error and len(value) > 3 and value[3] is not None:
                    self._machine_cal = value[3]
                    self._machine_cal_connection = connection
                    self.machine_status.setText(self.format_machine_status(value[3]))
                    if self.machine_absolute.isChecked():
                        self.sync_machine_inputs(value[3])
            self.refresh_send()

        self.tasks.run(work, done)

    def confirm_send(self, *, scan_only=False):
        plan, connection = self.job, self.connection()
        reason = self.send_refusal(plan, connection, scan_only=scan_only)
        if reason:
            self.message(reason)
            return
        conf = confirmation.build_send_confirmation(
            plan, connection, scan_only=scan_only, bundle=self.bundle, artwork=self.artwork
        )
        confirm_kwargs = dict(
            confirm_label=conf.confirm_label,
            destructive=conf.destructive,
            details=conf.details,
        )
        if conf.untested_presets:
            def mark_tested():
                self.save_preference(lambda tested: config.set_presets_tested(conf.untested_presets, tested), True)
                self.update_material_details()

            confirm_kwargs["checkbox_label"] = "Mark these settings as tested on this stock"
            confirm_kwargs["on_checked"] = mark_tested
        if self.confirm(conf.title, conf.summary, **confirm_kwargs):
            self.start_send(plan, connection, scan_only=scan_only)

    def confirm_corner_test(self):
        plan, connection = self.job, self.connection()
        reason = self.send_refusal(plan, connection)
        if reason:
            self.message(reason)
            return
        try:
            sample = corner_test.build(plan, self.artwork, self.project_shapes or (), self.controls["bleed_mm"].value())
        except ValueError as error:
            self.message(str(error))
            return
        if self.confirm("Cut a corner test?", sample.describe(), confirm_label="Cut Corner Test", destructive=True):
            self.start_send(plan, connection, corner=sample)

    def start_send(self, plan, connection, *, scan_only=False, corner=None):
        reason = self.send_refusal(plan, connection, scan_only=scan_only)
        if reason:
            self.message(reason)
            return
        checked = corner.job if corner else plan
        self.active_job = checked
        self.update_enabled_fields()
        steps = checked.registration_steps() if scan_only else checked.steps
        report, row, matched = self.report, self.current_bundle_row(), self.bundle
        started = monotonic()

        def failed(error):
            notes = plan.registration_notes(report, matched.near_marks(row) if matched else None)
            if report is None:
                notes.insert(0, "Open the print PDF in Printed Sheet to check each mark.")
            if matched:
                notes.append(matched.mat_placement())
            notes.append("Check the print scale, keep all marks visible, and look for glare.")
            route = bluetooth.BLUETOOTH_MODES.get(connection[0], "USB")
            detail = "\n".join(line for line in (
                f"{plan.device.name} · {route}",
                f"Scan failed after {monotonic() - started:.1f} s.",
                f"PDF front page {row['frontPage']}" if row else "",
                "Commands sent before the reply", *plan.registration_writes(),
            ) if line)
            self.show_scan_result("\n\n".join((str(error), *notes)), diagnostics=detail, reveal=True)

        copies = self.matrix_copy
        success = ("Corner test sent." if corner else "Registration scan passed." if scan_only else
                   matrix_copy.sheet_cut_message(plan.copies) if plan.copies and plan.copies.sheets > 1 else "Cut sent.")
        self.send_steps(checked.device, connection, steps, success,
                        on_registration_failure=failed, wait_done=corner is not None,
                        controllable=not scan_only and corner is None,
                        on_success=(lambda: self.show_scan_result("Registration passed. No cut paths were sent."))
                        if scan_only else None if corner else (lambda: self.finish_copy_sheet(copies, plan.copies)))

    def release_job(self):
        """Return the window to an editable state after a send ends, however it ended."""
        self.cut_control = None
        self.active_job = None
        self.sending = False
        self.update_enabled_fields()
        self.refresh_send()

    def clear_scan_result(self):
        self.scan_result.clear()
        self.scan_diagnostics.clear()
        self.scan_diagnostics_toggle.setChecked(False)
        self.scan_diagnostics_toggle.hide()
        self.scan_diagnostics.hide()
        self.scan_box.hide()

    def show_scan_result(self, message, *, diagnostics="", reveal=False):
        self.scan_result.setText(message)
        self.scan_diagnostics.setText(diagnostics)
        self.scan_diagnostics_toggle.setChecked(False)
        self.scan_diagnostics_toggle.setVisible(bool(diagnostics))
        self.scan_diagnostics.hide()
        self.scan_box.show()
        if reveal:
            index = self.tab("Sheet")
            self.tabs.setCurrentIndex(index)
            self.tabs.widget(index).ensureWidgetVisible(self.scan_box, 0, 12)

    def copy_scan_details(self):
        text = "\n\n".join(part for part in (self.scan_result.text(), self.scan_diagnostics.text()) if part)
        QApplication.clipboard().setText(text)
        self.message("Scan details copied.")

    def send_steps(self, device, connection, steps, success, *, on_registration_failure=None,
                   on_success=None, wait_done=False, controllable=False):
        refusal = cutters.usb_refusal(connection, device, self.cutter_model.currentData())
        if refusal:
            self.release_job()
            self.message(refusal)
            return
        self.guide.moved()
        control = self.cut_control = (transport.CutControl(
            lambda: self.tasks.send(lambda *_: self.refresh_send()))
            if controllable else None)
        self.sending = True
        self.update_enabled_fields()
        self.clear_scan_result()
        self.refresh_send()

        def work():
            with self.open_link(connection, device) as cutter:
                return transport.run_when_ready(cutter, steps, control=control, wait_done=wait_done)

        def done(sent, error):
            self.release_job()
            if isinstance(error, transport.UsbPermissionError):
                self._set_usb_access_needed(True)
                self.set_cutter_status(linux_usb.BLOCKED_STATUS_TEXT)
            elif error is None:
                self._set_usb_access_needed(False)
            if isinstance(error, transport.RegistrationFailed) and on_registration_failure:
                on_registration_failure(error)
            elif error is None and on_success:
                on_success()
            self.message(str(error) if error else success)

        self.tasks.run(work, done)

    def update_guide(self):
        state = self.guide
        if self.tuning:
            state.sync_cutter(self.choice("cutter"))
            self.sync_guide_slot()
        for field in (self.guide_apply, self.guide_next, self.guide_reset, self.guide_slot_choice,
                      self.guide_batch_passes, self.guide_spot_selector):
            field.setEnabled(not self.settings_locked())
        max_batch = max(1, state.remaining_passes)
        if state.batch_passes > max_batch:
            state.batch_passes = max_batch
        blocked = self.guide_batch_passes.blockSignals(True)
        self.guide_batch_passes.setMaximum(max_batch)
        self.guide_batch_passes.setValue(state.batch_passes)
        self.guide_batch_passes.blockSignals(blocked)
        self.guide_next.setEnabled(not self.settings_locked() and (
            state.placement is None or any(number != state.spot for number in state.fresh_spots())))
        used = state.current_spot
        sample_shape = state.trial.sheet.shape if state.trial else state.shape
        sample_size = used.rect.w if used else state.size_mm
        for field, choice in ((self.guide_shape, sample_shape), (self.guide_size, sample_size)):
            blocked = field.blockSignals(True)
            field.setCurrentIndex(field.findData(choice))
            field.blockSignals(blocked)
            field.setEnabled(not self.settings_locked())
        connected = starting_guide.has_cutter_endpoint(self.connection())
        self.guide_send.setEnabled(not self.busy and connected and state.can_cut
                                   and not cutters.wireless_refusal(self.connection(), self.verified_wireless))
        self.guide_use.setEnabled(not self.settings_locked() and state.tested_settings is not None)
        self.guide_use.setToolTip(state.mixed_reason or "Copy what this spot was cut with into Cut Settings, "
                                                       "and optionally save it as a material.")
        show_recovery = state.can_retry_spot or state.can_confirm_pass
        self.guide_form.setRowVisible(self.guide_recovery, show_recovery)
        self.guide_retry.setVisible(state.can_retry_spot)
        self.guide_retry.setEnabled(not self.settings_locked() and state.can_retry_spot)
        self.guide_confirm_pass.setVisible(state.can_confirm_pass)
        self.guide_confirm_pass.setEnabled(not self.settings_locked() and state.can_confirm_pass)
        if state.trial and state.trial.passes > 1:
            self.guide_confirm_pass.setText(f"Count {state.trial.passes} Passes")
        else:
            self.guide_confirm_pass.setText("Count Pass")
        self.guide_registration.setEnabled(not self.settings_locked() and not (state.spots or state.sheet_exported))
        self.guide_marked_sheet.setEnabled(not self.settings_locked() and state.registered)
        guide_options = self.job_options(holder_profiles=False) if state.completed and state.trial else {}
        self.guide_send.setText(state.pass_label(guide_options))
        if hasattr(self, "guide_spot_selector"):
            blocked = self.guide_spot_selector.blockSignals(True)
            self.guide_spot_selector.setMaximum(max(state.max_spots, state.spot))
            self.guide_spot_selector.setValue(state.spot)
            self.guide_spot_selector.blockSignals(blocked)
        differ = state.settings_differ(guide_options)
        self.material_guide.setText("Resume Material Test" if state.has_tests else "Dial In a Material…")
        # Inside the test, Cut Settings needs no way back into it.
        self.material_guide.setVisible(not self.tuning)
        if self.tuning:
            self.footer_warning_icon.hide()
            status = f"Spot {state.spot} · Cut Settings {self.guide_slot} · {state.sheet_status}"
            if self.settings_locked():
                status = "Waiting for the cutter to finish…"
            elif not connected:
                status = "Select a cutter above to run a test pass."
            if self.footer_status.property("role") != "body":
                self.footer_status.setProperty("role", "body")
                self.footer_status.style().unpolish(self.footer_status)
                self.footer_status.style().polish(self.footer_status)
            self.footer_status.setText(status)
        status = state.summary(differ)
        if self.settings_locked():
            status += "\nWaiting for the cutter to finish…"
        elif not connected:
            status += "\nSelect a cutter above to run a test pass."
        if state.resume_error:
            status += "\n" + state.resume_error
        self.guide_status.setText(status)
        self.guide_history.setText(f"Passes by spot: {state.history_text()}" if state.history_text()
                                   else "Completed passes appear here.")
        blocked = self.guide_outcome.blockSignals(True)
        self.guide_outcome.setCurrentIndex(self.guide_outcome.findData(state.outcome))
        self.guide_outcome.blockSignals(blocked)
        self.guide_outcome.setEnabled(not self.settings_locked())
        advice = state.advice()
        self.guide_advice.setText(advice)
        self.guide_advice.setVisible(bool(advice))

    def on_guide_spot_selected(self):
        if self.settings_locked():
            return
        value = int(self.guide_spot_selector.value())
        if value != self.guide.spot:
            try:
                self.guide.select_spot(value)
            except ValueError as error:
                self.update_guide()
                self.message(str(error))
                return
            self.persist_guide()
            self.update_guide()
            self.update_tuning_preview()

    def on_preview_spot_clicked(self, x, y):
        if not self.tuning or self.settings_locked():
            return False
        spot = self.guide.spot_for_point(x, y)
        if spot is not None:
            self.guide.select_spot(spot)
            self.persist_guide()
            self.update_guide()
            self.update_tuning_preview()
            return True
        return False

    def inspect_test_cut(self):
        self.guide.inspect(self.guide_outcome.currentData())
        self.update_guide()

    def change_guide_sample(self):
        if self.settings_locked():
            return
        try:
            self.guide.configure_sample(self.guide_shape.currentData(), self.guide_size.currentData())
        except ValueError as error:
            self.message(str(error))
        else:
            self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()

    def update_tuning_preview(self):
        trial = None
        if self.tuning:
            trial = self.guide.trial
            if trial is None:
                try:
                    trial = self.guide.prepare(self.connection(), self.job_options(), self.job)
                except (ValueError, KeyError):
                    pass
        placement = self.guide.placement if self.tuning else None
        active_rect = self.guide.spot_rect(self.guide.spot) if self.tuning else None
        self.preview.show_trial(trial, self.guide.spots if self.tuning else (), placement, active_rect,
                                grid=self.guide.fresh_spots() if self.tuning else {})
        if self.preview.test_placement:
            title = "Material test sheet"
        elif self.toolpath_toggle.isChecked():
            title = "Tool Path preview (simulated)"
        else:
            title = "Sheet preview"
        self.preview_title.setText(title)
        self.preview_mode.setVisible(self.preview.test_placement is None and not self.preview.pdf.isNull())
        # The material test sheet has the preview while a material is dialled in.
        if self.tuning:
            self.toolpath_bar.pause()
        self.toolpath_toggle.setVisible(not self.tuning)
        self.toolpath_bar.setVisible(not self.tuning and self.toolpath_toggle.isChecked())
        self.summary_bar.setVisible(not self.tuning)
        self.bundle_notice_bar.setVisible(self.bundle is not None and not self.tuning)
        self.details.setVisible(not self.tuning and self.details_toggle.isChecked())

    def set_guide_blade_values(self, values):
        with self.editing():
            for key, value in values.items():
                self.blade[key].setValue(-1 if value is None else value)
        self.rebuild()

    def apply_guide_start(self):
        values = self.blade_values()
        device = graphtec.device_by_name(self.choice("cutter"))
        self.set_guide_blade_values(starting_guide.starting_values(
            device, values["holder"] if device.two_tools else 1, values["blade_diameter_mm"]))
        suffix = "" if self.blade["depth"].value() >= 0 else " Set depth on the blade."
        self.message("Starting settings applied." + suffix)

    def use_guide_settings(self):
        settings = self.guide.tested_settings
        if self.settings_locked() or settings is None:
            return
        device = graphtec.device_by_name(self.choice("cutter"))
        holder = self.blade["holder"].value() if device.two_tools else 1
        if device != self.guide.trial.sheet.device or settings.holder != holder:
            self.message("Select the tested cutter and tool holder first.")
            return
        self.set_blade_settings(settings)
        staged = f" in {len(self.pass_stages) + 1} stages" if self.pass_stages else ""
        self.message(f"Applied the tested settings with {settings.passes} "
                     f"{'pass' if settings.passes == 1 else 'passes'}{staged}.")
        self.offer_tested_preset(settings, device.name)

    def offer_tested_preset(self, settings, cutter):
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Save Material Preset?")
        dialog.setLabelText("Material name for the saved preset:")
        dialog.setOkButtonText("Save Preset")
        dialog.setCancelButtonText("Use Without Saving")
        while dialog.exec():
            name = dialog.textValue().strip()
            try:
                presets.save_tested_settings(name, settings, cutter)
            except (OSError, ValueError) as error:
                dialog.setLabelText(str(error))
            else:
                self.refresh_preset_choices(name)
                self.load_preset()
                self.message(f"Saved {name}.")
                break

    def next_guide_spot(self):
        if self.settings_locked():
            return
        try:
            self.guide.next_spot()
        except ValueError as error:
            self.message(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()

    def retry_guide_spot(self):
        if self.settings_locked():
            return
        try:
            self.guide.retry_spot()
        except ValueError as error:
            self.message(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()
        self.message(f"Spot {self.guide.spot} unlocked to retry.")

    def on_guide_batch_changed(self):
        if self.settings_locked():
            return
        try:
            self.guide.set_batch_passes(int(self.guide_batch_passes.value()))
        except ValueError as error:
            self.message(str(error))
        self.update_guide()

    def accept_unconfirmed_guide_pass(self):
        if self.settings_locked():
            return
        try:
            self.guide.confirm_unconfirmed_pass()
        except ValueError as error:
            self.message(str(error))
            return
        self.persist_guide()
        self.update_guide()
        self.update_tuning_preview()
        count = "pass" if self.guide.completed == 1 else "passes"
        self.message(f"Spot {self.guide.spot} confirmed at {self.guide.completed} {count}.")

    def reset_guide(self):
        if not self.settings_locked() and self.confirm(
                "Start a New Test Sheet?", "Load a fresh test sheet to start at the first spot.",
                confirm_label="Start New Sheet", destructive=True):
            self.guide.reset()
            self.guide.placement = self.guide.make_placement(self.job, self.job_options())
            self.persist_guide()
            self.update_guide()
            self.update_tuning_preview()

    def persist_guide(self):
        try:
            self.guide.persist()
        except OSError as error:
            self.message(f"Could not save the marked test sheet history. {error}")
            return False
        return True

    def change_guide_registration(self):
        self.guide.registered = self.guide_registration.isChecked()
        if self.guide.placement is not None and not self.guide.spots:
            from dataclasses import replace
            self.guide.placement = replace(self.guide.placement, registered=self.guide.registered)
        self.update_guide()
        self.update_tuning_preview()

    def save_guide_marked_sheet(self):
        path = self.choose_output("Save Marked Test Sheet", "material-test.svg", "Printable SVG (*.svg)")
        if path:
            try:
                self.guide.write_marked_sheet(path, self.job, self.job_options())
            except (OSError, ValueError, KeyError) as error:
                self.message(str(error))
            else:
                self.message("Saved the marked test sheet. Print at actual size.")
            self.update_guide()
            self.update_tuning_preview()

    def confirm_guide_pass(self):
        if self.busy or not self.guide.can_cut or cutters.wireless_refusal(
                self.connection(), self.verified_wireless):
            return
        try:
            trial = self.guide.prepare(self.connection(), self.job_options(), self.job)
        except (ValueError, KeyError) as error:
            self.message(str(error))
            return
        if self.guide.is_repeat(trial) or self.confirm(
                self.guide.confirm_title(trial), self.guide.prompt(trial),
                confirm_label="Cut Pass", destructive=True):
            self.start_guide_pass(trial)

    def start_guide_pass(self, trial):
        if self.busy or not self.guide.can_cut or cutters.wireless_refusal(
                self.connection(), self.verified_wireless):
            return
        try:
            current = self.guide.prepare(self.connection(), self.job_options(), self.job)
        except (ValueError, KeyError) as error:
            self.message(str(error))
            return
        if trial != current:
            self.message("Test settings or cutter connection changed. Review the pass again.")
            return
        refusal = cutters.usb_refusal(trial.connection, trial.sheet.device, self.cutter_model.currentData())
        if refusal:
            self.message(refusal)
            return
        if trial.placement.registered:
            try:
                self.guide.persist(pending=trial)
            except OSError as error:
                self.message(f"Could not save the marked test sheet history. {error}")
                return
        self.sending = True
        self.update_enabled_fields()
        self.refresh_send()

        def work():
            with self.open_link(trial.connection, trial.sheet.device) as cutter:
                return starting_guide.run_pass(cutter, trial)

        name = self.guide_pass_name

        def done(_sent, error):
            self.guide.record(trial, error, name)
            self.sending = False
            self.update_enabled_fields()
            self.refresh_send()
            if self.persist_guide():
                done_msg = "Pass complete." if trial.passes == 1 else f"{trial.passes} passes complete."
                self.message(str(error) if error else done_msg)

        self.tasks.run(work, done)

    def confirm_test_cut(self):
        connection, current = self.connection(), self.job
        if self.busy or cutters.wireless_refusal(connection, self.verified_wireless):
            self.message("Connect an available cutter first.")
            return
        try:
            opts = self.job_options()
            device = graphtec.device_by_name(opts["cutter"])
            base = graphtec.CutSettings(force=opts["force"], speed=opts["speed"], passes=opts["passes"],
                                        depth=opts["depth"], **opts["blade_options"])
            samples = testcut.build(device, base, forces=self.test_force.text(), passes=self.test_passes.text(),
                sheet_w_mm=current.grid.sheet_w_mm if current else 215.9,
                sheet_h_mm=current.grid.sheet_h_mm if current else 279.4,
                offset_mm=opts["offset_mm"], shape=self.test_shape.currentData(),
                mat=opts["mat"], end_position=opts["end_position"], end_feed_mm=opts["end_feed_mm"])
        except (ValueError, KeyError) as error:
            self.message(str(error))
            return
        prompt = "\n".join(("Load a blank offcut. Registration is off.", *samples.notes)) + "\n\n" + "\n".join(
            f"{label} · {description}" for label, description in samples.map_rows())
        if self.confirm("Cut Test Samples?", prompt, confirm_label="Cut Test Samples", destructive=True):
            if not self.busy and self.connection() == connection and self.job is current:
                self.send_steps(device, connection, samples.steps, "Test cut sent.", wait_done=True)
            else:
                self.message("The settings or cutter connection changed. Review the test cut again.")

    def can_save_package(self):
        """Save Design and Material packs a design from Design, or the Studio3 or .2mf open in Send."""
        if getattr(self, "reviewed_design", None) is not None:
            return True
        artwork, studio3, project = getattr(self, "package_design", (None, None, None))
        return artwork is not None and artwork is self.artwork and (studio3 is not None or project is not None)

    def packaged_project(self):
        """The Cutline design inside the .2mf open in Send, or None."""
        artwork, _studio3, project = getattr(self, "package_design", (None, None, None))
        return project if project is not None and artwork is self.artwork else None

    @property
    def send_open(self):
        """Whether the Send tab, and with it the preview over the canvas, is on view."""
        return self.design is not None and self.design.dock.sending()

    def show_workspace(self, send):
        """Put Send or the design on view: the dock's tab, and the preview over
        the canvas. Nothing is checked or handed over here."""
        on = bool(send)
        self._switching += 1
        try:
            self.design.dock.show_send(on)
        finally:
            self._switching -= 1
        if on:
            self._sent_project, self._sent_document = self.design.project, self.design.document
            self.preview.render_sheet()   # on the mat and under the rulers the design shows now
            self.preview.show()
            self.preview.raise_()
            self.preview.setFocus()   # not the canvas under it: its keys edit the design
        else:
            self.toolpath_bar.pause()
            self.preview.hide()
            self.design.canvas.setFocus()

    def choose_workspace(self, sending):
        """The dock's Send tab was chosen, or left for Properties or Layers.
        Either can be refused, and then the tab goes back."""
        if self._switching:
            return
        if sending:
            if not self.send_from_design():
                self.show_workspace(False)
        else:
            self.show_workspace(not self.may_open_design())

    def design_edited(self):
        """The design changed while Send covers it (Undo, a toolbar command, a
        file opened): show it, so the change is seen. Send takes the design
        again when its tab is next chosen."""
        if (self.send_open and not self._adopting
                and (self.design.project != self._sent_project or self.design.document is not self._sent_document)
                and self.may_open_design(quiet=True)):
            self.show_workspace(False)

    def may_open_design(self, *, replacing=False, quiet=False):
        """Whether the design can be shown now. Says why not, unless `quiet`."""
        if self.settings_locked():
            if not quiet:
                self.message("Wait for the cutter operation to finish before opening Design.")
            return False
        exported = self.exported_design
        if self.bundle and exported is not None and self.pdf == exported[0] and not replacing:
            # The bundle is this design's own export: go back to the design.
            # Send says to export again if it changes.
            if not quiet:
                self.show_open_design(self.exported_document)
            return True
        if self.bundle:
            if quiet:
                return False
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Matched Cut Paths Locked")
            dialog.setText("Matched cut paths are locked to the printed sheet.")
            dialog.setInformativeText("Edit or clear the match in Printed Sheet.")
            open_sheet = dialog.addButton("Open Printed Sheet", QMessageBox.ButtonRole.ActionRole)
            dialog.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() == open_sheet:
                self.show_send()
                self.tabs.setCurrentIndex(self.tab("Sheet"))
            return False
        return True

    def design_registration(self, plan):
        """The marks a design drawn from Send's job gets."""
        return editor_model.sent_registration(plan, self.artwork, paused=self.copies_hid_marks)

    def job_project(self, plan, *, blank=False):
        """Send's job as a design: its sheet, mat and marks, and its cut paths as shapes. A .2mf
        open in Send gives the shapes and layers of the design inside it, not its cut paths."""
        registration = self.design_registration(plan)
        if not blank and (packaged := self.packaged_project()) is not None:
            return replace(packaged, width=plan.grid.sheet_w_mm, height=plan.grid.sheet_h_mm,
                           registration=registration, mat=plan.mat)
        shapes = () if blank else (self.project_shapes or (
            editor_model.editable_import(self.artwork)[0] if self.artwork else
            editor_model.card_shapes(plan.paths, len(plan.grid.cards))))
        return editor_model.Project(plan.grid.sheet_w_mm, plan.grid.sheet_h_mm, shapes, registration, plan.mat)

    def own_layout(self):
        """Whether Send's job is its own card layout, which any design may take the place of."""
        return self.artwork is None and not self.project_shapes

    def give_design(self, project, plan, *, follows=True, keep_view=False, new_tab=False):
        """Make a project drawn from Send's job a design, in the open tab or one of its own.
        The design then counts as seen: only later edits replace Send's artwork.
        `follows`: Send's job may draw it again while nobody works on it (a
        blank page started from Send does not). `keep_view`: leave the zoom
        and position as they are."""
        self._adopting = True
        try:
            if new_tab:
                self.design.open_document(project)
            else:
                self.design.replace_document(project, keep_view=keep_view)
        finally:
            self._adopting = False
        self.design.document.placeholder = follows and self.own_layout()
        self.design.device = plan.device
        self.design.second_holder_action.setEnabled(plan.device.two_tools)
        if follows or self.reviewed_design is None:
            self.forget_sent_design()
        # else a blank page beside the design Send still holds: that one's later edits must still count
        self.design_follows = follows
        self._followed = self.follow_key(plan)
        self._sent_project, self._sent_document = self.design.project, self.design.document

    def follow_key(self, plan):
        """What job_project draws a design from. The same key draws the same design."""
        if plan is None:
            return None
        registration = self.design_registration(plan)
        return (self.artwork if self.artwork is not None else plan.paths, plan.grid.sheet_w_mm,
                plan.grid.sheet_h_mm, registration, plan.mat)

    def design_untouched(self):
        """Whether the design is still Send's job as Cutline drew it: never
        edited, opened from a file, started as a new document or saved."""
        design = self.design
        return (design is not None and self.design_follows and self.reviewed_design is None and design.path is None
                and design.document is self.origin_document
                and design.source is None and design.project == self.design_origin
                and design.project == design.saved)

    def follow_send(self):
        """Draw the untouched design again from Send's job when the job's cut
        paths, sheet or marks change, so Design shows what Send will cut, as
        opening Design from Send used to make it. A design someone has worked
        on is theirs, and stays."""
        plan = self.job
        if plan is None or not self.design_untouched():
            return
        key = self.follow_key(plan)
        if key == self._followed:
            return
        try:
            project = self.job_project(plan)
        except ValueError:
            return
        if project == self.design.project:
            self._followed = key
        else:
            # The same page drawn again (a corner radius, a card count) leaves the view where it is.
            now = self.design.project
            same_page = (project.width, project.height, project.mat) == (now.width, now.height, now.mat)
            self.give_design(project, plan, keep_view=same_page)

    def open_design(self, *, blank=False, replace_design=False):
        """Show the design. `replace_design` first makes Send's cut paths the
        design; `blank` an empty page of Send's sheet, and then asks for the
        new document."""
        replacing = blank or replace_design
        if not self.may_open_design(replacing=replacing):
            return
        if replacing:
            plan = self.job
            if plan is None:
                self.message("Check the layout before opening Design.")
                return
            try:
                project = self.job_project(plan, blank=blank)
            except ValueError as error:
                self.message(str(error))
                return
            self.give_design(project, plan, follows=not blank, new_tab=not self.design_untouched())
            if problem := editor_model.unsaveable(project):   # a cut file's page may be longer than a design's
                self.design.message(f"This design cannot be saved. {problem}", level="warning")
        self.show_workspace(False)
        if blank:
            # A blank start: New Document chooses the page, as in the Craft apps.
            self.design.new_document()

    def send_from_design(self):
        """Hand off the current design or explain why it cannot be sent.
        Returns whether Send is on view."""
        self.design.finish_text()
        verdict, detail = open_designs.handoff(
            self.design, origin=self.design_origin, origin_document=self.origin_document,
            sent=self.reviewed_design, sent_document=self.reviewed_document,
            exported=self.held_export(), exported_document=self.exported_document)
        if self.settings_locked():
            # A running job keeps its artwork, and its Pause and Cancel buttons are in Send.
            self.show_send()
            if verdict != "keep":
                self.message("Wait for the cutter to finish, then send the design again.")
            return True
        if verdict == "invalid":
            self.design.message(detail, level="warning")
            return False
        if verdict == "apply":
            return self.review_design(self.design.project, detail)
        if verdict == "stickers":
            exported = self.exported_design
            msg = editor_model.sticker_send_refusal(self.design.project, exported, self.bundle is not None, self.pdf)
            if msg:
                self.message(msg)
                self.design.message(msg, level="warning")
                if self.design.review_button.isEnabled():
                    self.design.review_button.setFocus()
                return False
            self.message(f"Cutting {exported[0].name}, the Print & Cut file exported from this design.")
        if verdict != "keep":
            self.forget_sent_design()
        self.show_send()
        return True

    def held_export(self):
        """The project of Design's last Print & Cut export while Send holds it, or None."""
        path, project = self.exported_design or (None, None)
        return project if self.bundle is not None and self.pdf == path else None

    def open_exported_bundle(self, path, project, document=None):
        """Export Print & Cut from Design: open it in Printed Sheet straight
        away instead of a trip through the file manager. Returns whether it opened."""
        if self.settings_locked():
            return False
        follows, self.design_follows = self.design_follows, False   # the export's sheet is not drawn over its design
        try:
            self.load_bundle(path)
        except (OSError, ValueError) as error:
            self.design_follows = follows
            self.message(str(error))
            return False
        self.exported_design = (path, project)
        # The design it was exported from, which may no longer be the one in the open tab.
        self.exported_document = document or (self.design.document if self.design is not None else None)
        self.refresh_send()
        return True

    def forget_sent_design(self):
        """Send has artwork of its own now: the design as it stands counts as
        seen, so only later edits replace that artwork."""
        self.reviewed_design = self.reviewed_document = None
        self.design_origin = self.design.project if self.design is not None else None
        self.origin_document = self.design.document if self.design is not None else None

    def design_tab_chosen(self):
        """The person went to another open design. It is shown, if Send covers it and may be left,
        and going to Send from it sends it, edited or not."""
        self.design_origin = self.origin_document = None
        if self.send_open and not self._adopting:
            if self.may_open_design(quiet=True):
                self.show_workspace(False)
            elif self.settings_locked():
                self.may_open_design()   # says why Send stays on view
            else:   # not a question: closing the window goes through the tabs as well
                self.message("Matched cut paths are locked to the printed sheet. Edit or clear the match in Printed Sheet.")
        self.refresh_send()

    def show_open_design(self, document):
        """Go to a design's tab, if it is still open."""
        if document is not None and document in self.design.designs:
            self.design.show_design(document)

    def show_send(self):
        """Put Send on view as it stands, at the section it was left on. The
        design is not handed over: this is the end of a handoff, and what the
        Cutter menu's commands do first."""
        self.show_workspace(True)
        target = getattr(self, "last_send_tab", "Send")
        idx = self.tab(target) if target in self.pages else self.tab("Send")
        self.tabs.setCurrentIndex(idx)
        self.refresh_send()

    def apply_project_page(self, project):
        self.select("mat", project.mat)
        self.controls["registration"].setChecked(project.registration is not None)
        self.copies_hid_marks = False   # the project says whether to scan, not the job before it
        self.controls["separate_insets"].setChecked(False)
        self.design_mark_shape = None
        if project.registration:
            marks = project.registration
            self.select("pattern", marks.pattern)
            for field in ("inset_mm", "length_mm", "thickness_mm"):
                self.controls[f"mark_{field}"].setValue(getattr(marks, field))
            self.controls["separate_insets"].setChecked(marks.insets_mm is not None)
            for key, value in zip(INSET_KEYS, marks.insets_mm or ()):
                self.controls[key].setValue(value)
            self.design_mark_shape = (marks.square_mm, marks.anchor)

    def review_design(self, project, action):
        """Make a design Send's job, and show Send. Returns whether it did."""
        artwork = project.artwork(action)
        if not artwork.paths or any(path.length_mm() <= 0 for path in artwork.paths):
            self.design.message("Draw or resize the paths before reviewing.", level="warning")
            return False
        self.clear_bundle()   # a Print & Cut file's marks and layout are not this design's
        self.tuning = False
        self.project_shapes = project.shapes
        self.reviewed_design, self.reviewed_document = project, self.design.document
        with self.editing():
            self.select("layout_preset", "")
            self.select("mode", template.ROUNDED)
            self.skip.clear()
            self.apply_project_page(project)
        groups = editor_model.send_defaults(project, artwork)
        grouped = groups or action == editor_model.ALL_ACTIONS
        self.use_artwork(artwork, self.design.document.name, "layer" if grouped else "simple", groups, kind=sources.DESIGN,
                         group_overrides=editor_model.send_overrides(project, artwork))
        self.show_send()
        self.tabs.setCurrentIndex(self.tab("Send"))
        return True

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationFontChange) and hasattr(self, "preview"):
            self.restyle()

    def restyle(self):
        """Redraw the window in the current palette: after a theme or font change."""
        # Setting a style sheet can send a palette change, which comes back here. A second
        # setStyleSheet inside the first deletes the style Qt is still using, and Cutline crashes.
        if self.restyling:
            return
        self.restyling = True
        try:
            self.shell.setStyleSheet("")
            self.shell.setPalette(self.palette())
            self.shell.setStyleSheet(workspace_style(self.palette()))
        finally:
            self.restyling = False
        align_form_labels(self.tabs)
        self.preview.render_sheet()
        if self.design is not None:
            self.design.canvas.redraw()

    def closeEvent(self, event):
        if self.busy:
            title, prompt, label = QUIT_BUSY
            if not self.confirm(title, prompt, confirm_label=label, destructive=True):
                event.ignore()
                return
            if self.design and not self.design.may_close():
                event.ignore()
                return
            if self.cut_control is not None:
                try:
                    self.cut_control.cancel()
                except Exception:  # noqa: BLE001 - quitting anyway; the cutter is left as it is
                    pass
            event.accept()
            return
        if self.design and not self.design.may_close():
            event.ignore()
        else:
            if self.update_setup is not None:
                from .qt_update import launch

                if self.busy or self.active_job is not None or (self.design and self.design.exporting_stickers):
                    self.message("Wait for the cutter operation or export to finish before updating.")
                    event.ignore()
                    return
                try:
                    launch(self.update_setup)
                except OSError as error:
                    self.message(f"Could not open Setup. {error}")
                    event.ignore()
                    return
            super().closeEvent(event)


def apply_saved_appearance(app):
    """The theme and text size saved last, as the app starts."""
    apply_theme(app, config.theme(), config.text_size())


def main(argv=None):
    debug_log.configure()
    _set_windows_app_id()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("Cutline")
    app.setDesktopFileName(APP_ID)
    icon = _app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    apply_saved_appearance(app)
    window = Window()
    window.show()
    return app.exec()
