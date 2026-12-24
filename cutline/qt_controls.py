"""Small shared Qt form helpers and a main-thread result dispatcher."""

import atexit
import threading
import time
from contextlib import nullcontext

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF, QWheelEvent
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSpinBox, QApplication, QBoxLayout, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLayout,
                               QLabel, QLineEdit, QMenu, QMenuBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QProxyStyle, QStyle,
                               QStyleOptionToolButton, QStylePainter, QToolButton, QVBoxLayout, QWidget,
                               QWidgetAction)
from shiboken6 import isValid

from . import config
from .design_tools import WORKSPACE_TOOL_GROUPS as TOOL_GROUPS, WORKSPACE_TOOL_NAMES as TOOL_NAMES, \
    WORKSPACE_TOOLS as TOOLS
from . import ui_tokens

# Shared sizing and spacing tokens (logical pixels; scaled by Qt HiDPI and OS fonts).
UI_TOKENS = {
    "spacing_xs": ui_tokens.SPACE_XS,
    "spacing_sm": ui_tokens.SPACE_SM,
    "spacing_md": ui_tokens.SPACE_MD,
    "spacing_lg": ui_tokens.SPACE_LG,
    "primary_tool": 38,
    "primary_icon": 22,
    "toolbar_btn": 34,
    "toolbar_icon": 19,
    "panel_tab": 36,
    "panel_icon": 20,
    "secondary_btn": 32,
    "secondary_icon": 17,
    "input_height": ui_tokens.CONTROL_HEIGHT,
    "object_row_height": 32,
    "tool_rail_width": 48,
    "panel_rail_width": 46,
}

_WORKSPACE_STYLE = """
QWidget#workspace { background: @panel; }
QLabel[role="title"] { font-size: @title_pt; font-weight: 650; }
QLabel[role="heading"] { font-weight: 650; }
QLabel[role="caption"] { font-size: @caption_pt; color: @muted_text; }
QLabel[role="fieldLabel"] { font-size: @field_label_pt; color: @muted_text; font-weight: 500; }
QLabel[role="metric"] { padding: 4px 8px; }
QFrame#workspaceBar {
    background: @chrome;
    border: 0;
    border-bottom: 1px solid @hairline;
    border-radius: 0;
}
QFrame#workspaceFooter {
    background: @chrome;
    border: 0;
    border-top: 1px solid @hairline;
    border-radius: 0;
}
QFrame#workspaceTools {
    background: @toolbar;
    border: 0;
    border-bottom: 1px solid @hairline;
    border-radius: 0;
}
QFrame#designCommands {
    background: @toolbar;
    border: 0;
    border-bottom: 1px solid @hairline;
    border-radius: 0;
}
QFrame#designRibbon, QFrame#designToolOptions {
    background: transparent;
    border: 0;
    border-radius: 0;
}
QSplitter#designSidebar {
    background: @panel;
    border: 0;
    border-radius: 0;
}
QFrame#designDock, QFrame#designObjectsPane {
    background: @panel;
    border: 0;
}
QFrame#designObjectsPane {
    border-top: 1px solid @hairline;
}
QFrame#designToolRail {
    background: @toolbar;
    border: 0;
    border-right: 1px solid @hairline;
}
QFrame#designPanelRail {
    background: @toolbar;
    border: 0;
    border-left: 1px solid @hairline;
}
QFrame[role="designDivider"] { background: @hairline; }
QToolButton[role="designRibbon"], QToolButton[role="designRibbonMenu"], QToolButton[role="compactMenu"] {
    background: @input_bg;
    border: 1px solid @hairline;
    border-radius: 4px;
    padding: 2px 8px;
    min-height: 24px;   /* as tall as the ribbon's icon buttons, so a selection never makes the ribbon taller */
}
QToolButton[role="designRibbonMenu"], QToolButton[role="compactMenu"] {
    padding: 2px 20px 2px 8px;
}
QToolButton[role="designRibbonMenu"]::menu-indicator, QToolButton[role="compactMenu"]::menu-indicator {
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 6px;
    width: 8px;
}
QToolButton[role="designRibbon"]:hover, QToolButton[role="designRibbonMenu"]:hover,
QToolButton[role="compactMenu"]:hover {
    border-color: @accent;
    background: @hover_surface;
}
QToolButton[role="designRibbon"]:focus, QToolButton[role="designRibbonMenu"]:focus,
QToolButton[role="compactMenu"]:focus {
    border: 2px solid @accent;
}
QToolButton[role="designRibbon"]:disabled, QToolButton[role="designRibbonMenu"]:disabled,
QToolButton[role="compactMenu"]:disabled {
    background: @disabled_button;
    color: @disabled_text;
}
QPushButton[role="compactTool"] {
    background: @input_bg;
    border: 1px solid @hairline;
    border-radius: 4px;
    min-height: 28px;
    padding: 4px 10px;
}
QPushButton[role="compactTool"]:hover { border-color: @accent; background: @hover_surface; }
QPushButton[role="compactTool"]:focus { border: 2px solid @accent; }
QLabel[role="saveBadge"] {
    padding: 2px 8px;
    border-radius: 4px;
    background: @hover_surface;
    color: palette(window-text);
}
QLabel[role="saveBadge"][dirty="true"] { font-weight: 600; color: @accent_label; }
QFrame#designNotice {
    background: @hover_surface;
    border: 0;
    border-bottom: 1px solid @accent;
    border-radius: 0;
}
QFrame#designNotice[level="warning"] { border-bottom-color: @destructive; }
QScrollArea[role="settings"], QWidget[role="settingsPage"] { background: @panel; }
QTabWidget[role="settings"]::pane { border: 0; border-top: 1px solid @hairline; }
QTabWidget[role="settings"] QTabBar::tab {
    padding: 8px 12px;
    margin: 0 2px;
    border-bottom: 2px solid transparent;
}
QTabWidget[role="settings"] QTabBar::tab:selected {
    background: @chrome;
    border-bottom-color: @accent;
    font-weight: 650;
}
QTabWidget[role="settings"] QTabBar::tab:hover:!selected { background: @hover_surface; }
QFrame[role="sectionBlock"] QAbstractSpinBox, QFrame[role="sectionBlock"] QComboBox,
QFrame[role="sectionBlock"] QLineEdit, QFrame[role="sectionBlock"] QPushButton { min-height: 28px; }
QFrame[role="sectionBlock"] {
    background: transparent;
    border: 0;
    border-bottom: 1px solid @hairline;
    border-radius: 0;
}
QFrame#sendStepBar {
    background: @toolbar;
    border: 0;
    border-bottom: 1px solid @hairline;
}
QPushButton[role="sendStepTab"] {
    background: transparent;
    border: 0;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 6px 8px;
    text-align: left;
}
QPushButton[role="sendStepTab"]:hover {
    background: @hover_surface;
}
QPushButton[role="sendStepTab"][active="true"] {
    background: @chrome;
    border-bottom: 2px solid @accent;
}
QPushButton[role="sendStepTab"]:focus {
    background: @hover_surface;
}
QCheckBox::indicator {
    /* One box in every state: the checked box is drawn by the platform style, and without a size of
       its own it sits a few pixels off the unchecked one, and its label with it. */
    width: 16px;
    height: 16px;
}
QCheckBox::indicator:unchecked {
    width: 14px;
    height: 14px;
    background: @input_bg;
    border: 1px solid @check_edge;
    border-radius: 3px;
}
QCheckBox::indicator:unchecked:hover { border-color: @accent; }
QPushButton[role="workspaceTab"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 5px 18px;
    min-height: 28px;
    font-weight: 650;
}
QPushButton[role="workspaceTab"]:hover {
    background: @hover_surface;
    border-color: @hairline;
}
QPushButton[role="workspaceTab"]:focus {
    border-color: @accent;
}
QPushButton[role="workspaceTab"][active="true"] {
    background: @accent;
    color: @accent_text;
    border-color: @accent;
}
QPushButton[role="workspaceTool"], QToolButton[role="workspaceTool"] {
    background: @input_bg;
    border: 1px solid @hairline;
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 18px;
}
QPushButton[role="workspaceTool"]:hover, QPushButton[role="workspaceTool"]:focus,
QToolButton[role="workspaceTool"]:hover, QToolButton[role="workspaceTool"]:focus {
    border-color: @accent;
    background: @hover_surface;
}
QPushButton[role="workspaceTool"]:checked {
    background: @accent;
    color: @accent_text;
    border-color: @accent;
}
QToolButton[role="workspaceTool"]:disabled { background: @disabled_button; color: @disabled_text; }
QToolButton[role="designTool"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
}
QToolButton[role="designTool"]:hover {
    background: @hover_surface;
    border-color: @hairline;
}
QToolButton[role="designTool"]:checked, QToolButton[role="designTool"]:pressed {
    background: @accent;
    border-color: @accent;
}
QToolButton[role="designTool"]:focus {
    border: 2px solid @accent;
}
QToolButton[role="designTool"]::menu-indicator { image: none; }
QToolButton[role="toolbarToggle"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
}
QToolButton[role="toolbarToggle"]:hover {
    background: @hover_surface;
    border-color: @hairline;
}
QToolButton[role="toolbarToggle"]:checked {
    background: @design_selection;
    border-color: @accent;
}
QToolButton[role="toolbarToggle"]:focus {
    border: 2px solid @accent;
}
QToolButton[role="panelAction"] {
    background: @input_bg;
    border: 1px solid @hairline;
    border-radius: 4px;
}
QToolButton[role="panelAction"]:hover {
    background: @hover_surface;
    border-color: @accent;
}
QToolButton[role="panelAction"]:checked, QToolButton[role="panelAction"]:pressed {
    background: @design_selection;
    border-color: @accent;
}
QToolButton[role="panelAction"]:focus {
    border: 2px solid @accent;
}
QToolButton[role="panelAction"]:disabled {
    background: @disabled_button;
    border-color: @hairline;
}
QToolButton[role="panelTab"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
}
QToolButton[role="panelTab"]:hover {
    background: @hover_surface;
    border-color: @hairline;
}
QToolButton[role="panelTab"]:checked, QToolButton[role="panelTab"]:pressed {
    background: @accent;
    border-color: @accent;
}
QToolButton[role="panelTab"]:focus {
    border: 2px solid @accent;
}
QToolButton[role="panelHeaderAction"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 2px 4px;
    font-size: @panel_title_pt;
    font-weight: 650;
}
QToolButton[role="panelHeaderAction"]:hover {
    background: @hover_surface;
    border-color: @hairline;
}
QToolButton[role="panelHeaderAction"]:focus {
    border-color: @accent;
}
QFrame#designDocument { border: 0; }
QTabBar#designTabs { background: @toolbar; }
QTabBar#designTabs::tab {
    padding: 6px 10px;
    border: 0;
    border-right: 1px solid @hairline;
    border-bottom: 2px solid transparent;
    background: @toolbar;
}
QTabBar#designTabs::tab:selected { background: @chrome; border-bottom-color: @accent; }
QTabBar#designTabs::tab:hover:!selected, QTabBar#designTabs::tab:focus { background: @hover_surface; }
QLabel[role="panelTitle"] { font-size: @panel_title_pt; font-weight: 650; padding: 2px 0; }
QToolButton[role="sendSection"] {
    font-size: @panel_title_pt;
    font-weight: 650;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 3px 4px;
    background: transparent;
    text-align: left;
}
QToolButton[role="sendSection"]:hover, QToolButton[role="sendSection"]:focus {
    border-color: @hairline;
    background: @hover_surface;
}
QLabel[role="dockSection"] { font-size: @section_pt; font-weight: 600; padding-top: 3px; padding-bottom: 1px; color: @muted_text; }
QToolButton[role="sectionHeader"] {
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 2px;
    background: transparent;
    color: @muted_text;
    font-size: @section_pt;
    font-weight: 600;
    text-align: left;
}
QToolButton[role="sectionHeader"]:hover, QToolButton[role="sectionHeader"]:focus {
    border-color: @hairline;
    background: @hover_surface;
    color: palette(window-text);
}
QWidget[role="dockBody"] QAbstractSpinBox, QWidget[role="dockBody"] QComboBox,
QWidget[role="dockBody"] QLineEdit, QWidget[role="dockBody"] QPushButton,
QFrame#designCommands QAbstractSpinBox, QFrame#designCommands QComboBox,
QFrame#designCommands QLineEdit {
    min-height: 28px;
}
QWidget[role="dockBody"] QLineEdit,
QFrame#designCommands QLineEdit {
    background: @input_bg;
    color: palette(text);
    border: 1px solid @hairline;
    border-radius: 4px;
    padding: 0 6px;
}
QAbstractSpinBox QLineEdit,
QWidget[role="dockBody"] QAbstractSpinBox QLineEdit,
QFrame#designCommands QAbstractSpinBox QLineEdit {
    background: transparent;
    color: palette(text);
    border: 0;
    padding: 0;
    min-height: 0;
}
QWidget[role="dockBody"] QLineEdit:focus,
QFrame#designCommands QLineEdit:focus {
    border-color: @accent;
}
QWidget[role="dockBody"] QPushButton {
    background: @input_bg;
    border: 1px solid @hairline;
    border-radius: 4px;
    padding: 4px 10px;
}
QWidget[role="dockBody"] QPushButton:hover {
    background: @hover_surface;
    border-color: @accent;
}
QWidget[role="dockBody"] QPushButton:checked {
    background: @accent;
    color: @accent_text;
    border-color: @accent;
}
QListWidget[role="designObjects"] {
    background: @panel;
    border: 0;
    border-radius: 0;
    outline: 0;
}
QListWidget[role="designObjects"]::item {
    border-radius: 4px;
    padding: 2px 4px;
}
QListWidget[role="designObjects"]::item:selected {
    background: @design_selection;
    color: palette(text);
}
QListWidget[role="designObjects"]::item:hover:!selected {
    background: @hover_surface;
}
QPushButton[role="holder"]:checked {
    /* A scope, not an action: the selection tint, so the filled accent stays
       reserved for the one primary action (Send to Cutter). */
    background: @design_selection;
    color: palette(button-text);
    border: 1px solid @accent;
    border-radius: 4px;
    font-weight: 600;
}
QPushButton:disabled { background: @disabled_button; color: @disabled_text; }
QComboBox:disabled { background: @disabled_button; color: @disabled_text; }
QPushButton[role="primary"] {
    background: @accent;
    color: @accent_text;
    font-weight: 650;
    border: 1px solid @accent;
    border-radius: 5px;
    padding: 6px 16px;
}
QPushButton[role="primary"]:hover, QPushButton[role="primary"]:focus {
    background: @accent_hover;
    border-color: @accent_text;
}
QPushButton[role="primary"]:pressed { padding-top: 7px; padding-bottom: 5px; }
QPushButton[role="primary"]:disabled {
    background: @disabled_button;
    color: @disabled_text;
    border-color: @hairline;
}
QPushButton[role="secondary"] {
    background: @input_bg;
    color: palette(button-text);
    border: 1px solid @hairline;
    border-radius: 5px;
    padding: 6px 14px;
}
QPushButton[role="secondary"]:hover, QPushButton[role="secondary"]:focus {
    background: @hover_surface;
    border-color: @accent;
}
QPushButton[role="secondary"][active="true"] {
    background: @design_selection;
    border-color: @accent;
    font-weight: 600;
}
QPushButton[role="secondary"]:pressed { padding-top: 7px; padding-bottom: 5px; }
QPushButton[role="secondary"]:disabled {
    background: @disabled_button;
    color: @disabled_text;
    border-color: @hairline;
}
QFrame[role="stageList"] {
    background: transparent;
    border: 0;
    border-top: 1px solid @hairline;
    border-bottom: 1px solid @hairline;
}
QPushButton[role="stageRow"] {
    background: transparent;
    border: 0;
    border-radius: 0;
    padding: 0;
    text-align: left;
}
QPushButton[role="stageRow"]:hover, QPushButton[role="stageRow"]:focus {
    background: @hover_surface;
}
QPushButton[role="stageRow"]:disabled {
    background: transparent;
}
QPushButton[role="stageRow"][divider="true"] {
    border-top: 1px solid @hairline;
}
QPushButton[role="stageToggle"] {
    background: transparent;
    border: 0;
    border-top: 1px solid @hairline;
    border-radius: 0;
    padding: 5px 8px 5px 34px;
    color: @muted_text;
    text-align: left;
}
QPushButton[role="stageToggle"]:hover, QPushButton[role="stageToggle"]:focus {
    background: @hover_surface;
    color: palette(text);
}
QLabel[role="stageIndex"] { color: @muted_text; font-weight: 600; }
QLabel[role="stagePasses"] { color: @muted_text; }
QPushButton[role="destructive"] {
    background: @destructive;
    color: @destructive_text;
    font-weight: 650;
    border: 1px solid @destructive_edge;
    border-radius: 5px;
    padding: 6px 14px;
}
QPushButton[role="destructive"]:hover, QPushButton[role="destructive"]:focus {
    background: @destructive_edge;
    border-color: @destructive_text;
}
QPushButton[role="destructive"]:pressed { padding-top: 7px; padding-bottom: 5px; }
QPushButton[role="destructive"]:disabled {
    background: @disabled_button;
    color: @disabled_text;
    border-color: @hairline;
}
QLabel[role="warning"] { color: @destructive; font-weight: 600; }
QPlainTextEdit[role="diagnostics"] { font-family: monospace; }
QToolButton[role="disclosure"] {
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 4px 6px;
    min-height: 28px;
    background: transparent;
    color: @muted_text;
    font-weight: 500;
}
QToolButton[role="disclosure"]:hover, QToolButton[role="disclosure"]:focus {
    border-color: @hairline;
    background: @hover_surface;
    color: palette(window-text);
}
QSlider[role="cutSlider"]::groove:horizontal {
    height: 4px;
    border-radius: 2px;
    background: @hairline;
}
QSlider[role="cutSlider"]::sub-page:horizontal { border-radius: 2px; background: @accent; }
QSlider[role="cutSlider"]::handle:horizontal {
    width: 12px;
    border: 1px solid @accent;
    border-radius: 7px;
    margin: -5px 0;
    background: @accent;
}
QSlider[role="cutSlider"]::handle:horizontal:focus,
QSlider[role="cutSlider"]::handle:horizontal:hover { border: 1px solid palette(window-text); }
QSlider[role="cutSlider"]::handle:horizontal:disabled,
QSlider[role="cutSlider"]::sub-page:horizontal:disabled { background: palette(mid); }
QMenuBar { padding: 2px 4px; }
QMenuBar::item { padding: 6px 10px; }
QMenuBar#workspaceMenu { background: transparent; padding: 0; }
QMenuBar#workspaceMenu::item {
    background: transparent;
    color: palette(window-text);
    border-radius: 4px;
    padding: 6px 10px;
}
QMenuBar#workspaceMenu::item:selected,
QMenuBar#workspaceMenu::item:pressed { background: @hover_surface; }
QSplitter::handle { background: @hairline; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:vertical { height: 1px; }
QSplitter::handle:hover { background: @accent; }
QFrame#toastBanner {
    background: @chrome;
    border: 1px solid @check_edge;
    border-radius: 6px;
}
"""


def _mix(first, second, ratio):
    return QColor.fromRgbF(*(a * (1 - ratio) + b * ratio
                             for a, b in zip(first.getRgbF()[:3], second.getRgbF()[:3])))


def accent_color(palette):
    """Restrained deeper slate-blue / blue-violet accent adapted to light or dark themes."""
    window = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window)
    return QColor(ui_tokens.ACCENT_LIGHT) if window.lightnessF() > 0.5 else QColor(ui_tokens.ACCENT_DARK)


def _contrast(first, second):
    def luminance(color):
        def linear(channel):
            return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

        return sum(weight * linear(value) for weight, value in zip((0.2126, 0.7152, 0.0722), color.getRgbF()))

    dark, light = sorted((luminance(first), luminance(second)))
    return (light + 0.05) / (dark + 0.05)


def _legible(preferred, background):
    if _contrast(preferred, background) >= 4.5:
        return preferred
    return max((QColor("black"), QColor("white")), key=lambda color: _contrast(color, background))


def _dimmest_legible(text, background, minimum=4.6):
    """The color nearest the background, on the line toward the text, that
    still reads at the minimum contrast. Disabled controls stay legible but
    look clearly different from enabled ones; a fixed mix toward the text
    left them nearly identical on a high-contrast theme."""
    if _contrast(text, background) <= minimum:
        return text
    low, high = 0.0, 1.0
    for _ in range(24):
        middle = (low + high) / 2
        if _contrast(_mix(background, text, middle), background) >= minimum:
            high = middle
        else:
            low = middle
    return _mix(background, text, high)


def _control_edge(surface, text, *around):
    """An outline between the surface and its text, just far enough toward
    the text to reach the 3:1 that a control's boundary needs, against the
    surface and against anything `around` it (the panel a box sits on). A
    theme's own `mid` color falls well short of that in many dark palettes."""
    for amount in (0.45, 0.55, 0.65, 0.8, 1.0):
        edge = QColor.fromRgbF(*(a + (b - a) * amount for a, b in zip(surface.getRgbF()[:3], text.getRgbF()[:3])))
        if all(_contrast(edge, behind) >= 3 for behind in (surface, *around)):
            return edge
    return text


def _card_surface(base, text):
    """A card a step off the field color, so fields drawn in `base` read as
    fields inside it in light and dark themes alike."""
    step = 0.035 if base.lightnessF() > 0.5 else 0.07
    return QColor.fromRgbF(*(a + (b - a) * step for a, b in zip(base.getRgbF()[:3], text.getRgbF()[:3])))


def _forced_palette(dark):
    """A light or dark palette for a desktop whose Qt theme cannot be switched."""
    window, base, button, text, muted, accent = (
        ("#2b2d31", "#1f2124", "#383b40", "#eceef1", "#9a9ea6", "#4c64ad") if dark else
        ("#f3f4f6", "#ffffff", "#ffffff", "#1b1e24", "#686d76", "#3d5599"))
    role = QPalette.ColorRole
    palette = QPalette(QColor(button), QColor(window))
    for which, color in ((role.Window, window), (role.WindowText, text), (role.Base, base), (role.AlternateBase, window),
                         (role.Text, text), (role.Button, button), (role.ButtonText, text),
                         (role.ToolTipBase, button), (role.ToolTipText, text), (role.PlaceholderText, muted),
                         (role.Highlight, accent), (role.HighlightedText, "#ffffff"),
                         (role.Link, "#9db0ea" if dark else accent)):
        palette.setColor(which, QColor(color))
    for which in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, which, QColor(muted))
    return palette


class IndicatorStyle(QProxyStyle):
    """Fusion with a check box edge that shows on any panel.

    Fusion outlines a check box a step darker than the window behind it, which is next to invisible
    on a dark panel: a ticked box showed its tick and no box. The stylesheet draws only the unticked
    box, as styling the ticked one would drop Fusion's tick. So Fusion is handed a window color
    whose darker step reaches 3:1 against the real panel."""

    def __init__(self):
        super().__init__("Fusion")

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PrimitiveElement.PE_IndicatorCheckBox:
            option = type(option)(option)
            palette = QPalette(option.palette)
            edge = _control_edge(palette.color(QPalette.ColorRole.Window), palette.color(QPalette.ColorRole.WindowText))
            # Fusion's outline is the window's value / 1.4, then x 1.1: undo that.
            palette.setColor(QPalette.ColorRole.Window, edge.lighter(127))
            option.palette = palette
        super().drawPrimitive(element, option, painter, widget)


def install_indicator_style(app):
    """Give Fusion's check boxes a visible edge. A desktop's own style draws its own and is left alone."""
    if app.style().name().casefold() == "fusion":
        app.setStyle(IndicatorStyle())


# The font the desktop gave, which every text size scales.
_DESKTOP = {}


def apply_appearance(app, theme, text_size):
    """Follow the system's light or dark theme or force one, and scale the interface font."""
    if not _DESKTOP:
        _DESKTOP["font"] = QFont(app.font())
    app.setPalette(QPalette())
    wanted = {"Light": Qt.ColorScheme.Light, "Dark": Qt.ColorScheme.Dark}.get(theme, Qt.ColorScheme.Unknown)
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8 and later; also switches title bars and native dialogs
        hints.setColorScheme(wanted)
    if wanted != Qt.ColorScheme.Unknown:
        dark = wanted == Qt.ColorScheme.Dark
        if (app.palette().color(QPalette.ColorRole.Window).lightnessF() <= 0.5) != dark:
            app.setPalette(_forced_palette(dark))
    font, scale = QFont(_DESKTOP["font"]), config.TEXT_SIZES[text_size]
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * scale)
    else:  # a desktop font given in pixels
        font.setPixelSize(max(1, round(font.pixelSize() * scale)))
    app.setFont(font)


def workspace_style(palette, base_pt=None):
    active, role = QPalette.ColorGroup.Active, QPalette.ColorRole
    window = palette.color(active, role.Window)
    base = palette.color(active, role.Base)
    text = palette.color(active, role.WindowText)
    button = palette.color(active, role.Button)
    dark = window.lightnessF() <= 0.5

    if base_pt is None:
        app = QApplication.instance()
        pt = app.font().pointSizeF() if app is not None else 10.0
    else:
        pt = float(base_pt)
    if pt <= 0:
        pt = 10.0
    pt = max(9.0, pt)

    label = _legible(palette.color(active, role.ButtonText), button)
    disabled = _dimmest_legible(label, button)

    accent = accent_color(palette)
    accent_hover = accent.lighter(114) if dark else accent.darker(110)
    accent_text = _legible(QColor("white"), accent)
    accent_label = _mix(accent, QColor("white"), 0.35) if dark else accent

    chrome = _mix(window, QColor("#000000"), 0.10) if dark else _mix(window, QColor("#ffffff"), 0.55)
    toolbar = _mix(window, QColor("#ffffff"), 0.03) if dark else _mix(window, QColor("#ffffff"), 0.25)
    panel = window
    input_bg = _mix(window, QColor("#000000"), 0.20) if dark else base
    hover_surface = _mix(window, text, 0.10 if dark else 0.06)
    hairline = _mix(window, text, 0.16 if dark else 0.18)
    muted_text = _mix(window, text, 0.68)
    selection = _mix(panel, accent, 0.34 if dark else 0.20)

    destructive = QColor(ui_tokens.DESTRUCTIVE_LIGHT) if not dark else QColor(ui_tokens.DESTRUCTIVE_DARK)
    destructive_text = _legible(QColor("white"), destructive)
    destructive_edge = destructive.darker(125) if not dark else destructive.lighter(115)

    return (_WORKSPACE_STYLE
            .replace("@title_pt", f"{pt * 1.25:.1f}pt")
            .replace("@panel_title_pt", f"{pt * 1.12:.1f}pt")
            .replace("@section_pt", f"{max(8.5, pt * 0.90):.1f}pt")
            .replace("@caption_pt", f"{max(8.5, pt * 0.90):.1f}pt")
            .replace("@field_label_pt", f"{max(8.5, pt * 0.95):.1f}pt")
            .replace("@accent_hover", accent_hover.name())
            .replace("@accent_text", accent_text.name())
            .replace("@accent_label", accent_label.name())
            .replace("@accent", accent.name())
            .replace("@chrome", chrome.name())
            .replace("@toolbar", toolbar.name())
            .replace("@panel", panel.name())
            .replace("@input_bg", input_bg.name())
            .replace("@hover_surface", hover_surface.name())
            .replace("@hairline", hairline.name())
            .replace("@muted_text", muted_text.name())
            .replace("@design_selection", selection.name())
            .replace("@destructive_text", destructive_text.name())
            .replace("@destructive_edge", destructive_edge.name())
            .replace("@destructive", destructive.name())
            .replace("@card", _card_surface(base, palette.color(active, role.Text)).name())
            .replace("@check_edge", _control_edge(input_bg, palette.color(active, role.Text), window).name())
            .replace("@disabled_button", button.name())
            .replace("@disabled_text", disabled.name()))


def dialog_footer(*, primary=None, cancel=None, left=(), spacing=None):
    """Standard dialog footer: [left utilities...] [stretch] [Cancel/Close] [Primary]."""
    row = QHBoxLayout()
    row.setSpacing(UI_TOKENS["spacing_sm"] if spacing is None else spacing)
    for widget in left:
        row.addWidget(widget)
    row.addStretch(1)
    if cancel is not None:
        row.addWidget(cancel)
    if primary is not None:
        row.addWidget(primary)
    return row


class SettingsWheel(QObject):
    """Route the wheel to the pane, including when a settings field has focus."""

    def __init__(self, window):
        super().__init__(window)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, widget, event):
        if event.type() != QEvent.Type.Wheel:
            return False
        if isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), QAbstractSpinBox):
            widget = widget.parentWidget()
        if not isinstance(widget, (QComboBox, QAbstractSpinBox, QSlider)) or not self.parent().isAncestorOf(widget):
            return False
        ancestor = widget.parentWidget()
        while ancestor is not None and not isinstance(ancestor, QAbstractScrollArea):
            ancestor = ancestor.parentWidget()
        if ancestor is not None:
            viewport = ancestor.viewport()
            position = viewport.mapFromGlobal(event.globalPosition())
            wheel = QWheelEvent(QPointF(position), event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                                event.buttons(), event.modifiers(), event.phase(), event.inverted(),
                                event.source(), event.pointingDevice())
            QApplication.sendEvent(viewport, wheel)
        return True


from . import debug_log

_log = debug_log.get_logger("qt")


class Results(QObject):
    """Carries results from worker threads to the window's thread. One object serves every window, because a
    thread that emits on an object being deleted crashes Cutline. PySide deletes this one as Cutline exits,
    while workers may still run, so `close` stops them from emitting first."""
    ready = Signal(object, object, object, object)

    def __init__(self):
        super().__init__()
        self.ready.connect(self.deliver)
        self.open, self.lock, self.window_thread = True, threading.Lock(), threading.get_ident()
        atexit.register(self.close)   # last in, first out: before PySide's handler, registered at its import

    def send(self, *result):
        # The window's thread also runs close(), so it needs no lock. Its callback runs inside emit and may
        # wait for a worker, which would never get a lock held here.
        with nullcontext() if threading.get_ident() == self.window_thread else self.lock:
            if self.open:
                self.ready.emit(*result)

    def close(self):
        with self.lock:   # waits for a worker that is emitting
            self.open = False

    @Slot(object, object, object, object)
    def deliver(self, tasks, callback, value, error):
        if isValid(tasks):   # else its window closed first
            callback(value, error)


class Tasks(QObject):
    results = None

    def __init__(self, parent):
        super().__init__(parent)
        if Tasks.results is None or not isValid(Tasks.results):
            Tasks.results = Results()

    def send(self, callback, value=None, error=None):
        """Call callback(value, error) in the window's thread, from any thread, unless the window has closed."""
        self.results.send(self, callback, value, error)

    def run(self, work, callback):
        def execute():
            try:
                value = work()
            except Exception as error:
                _log.exception("Background task failed: %s", error)
                self.send(callback, None, error)
            else:
                self.send(callback, value)

        threading.Thread(target=execute, daemon=True).start()


def button(label, callback, *, primary=False, role=None, icon=None):
    widget = QPushButton(label)
    if primary:
        widget.setProperty("role", "primary")
    elif role:
        widget.setProperty("role", role)
    widget.setMinimumHeight(32)
    if icon:
        widget.setIcon(themed_icon(widget, *icon))
    widget.clicked.connect(lambda: callback())
    return widget


def themed_icon(widget, name, fallback):
    return QIcon.fromTheme(name, widget.style().standardIcon(fallback))


def styled_label(text="", role="heading"):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("role", role)
    return label


def bar(parent, margins=(12, 8, 12, 8), *, name="workspaceBar"):
    surface = QFrame(parent)
    surface.setObjectName(name)
    layout = QHBoxLayout(surface)
    layout.setContentsMargins(*margins)
    layout.setSpacing(8)
    return surface, layout


def footer_bar_widget(parent, margins=(12, 6, 12, 6)):
    return bar(parent, margins, name="workspaceFooter")


def workspace_layout(parent):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    return layout


def workspace_tools(parent):
    surface, layout = bar(parent, (12, 6, 12, 6), name="workspaceTools")
    return surface, layout


def workspace_header(parent, design, send, *, active, document=None):
    header, top = bar(parent, (8, 6, 12, 6))
    menu = QMenuBar(header)
    menu.setObjectName("workspaceMenu")
    menu.setNativeMenuBar(False)
    menu.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    top.addWidget(menu)
    if document is None:
        top.addStretch(1)
    else:
        top.addWidget(document, 1)
    switch = QWidget(header)
    row = QHBoxLayout(switch)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    buttons = []
    for name, callback in (("Design", design), ("Send", send)):
        # Checkable, so assistive technology hears which workspace is current.
        # Each workspace has its own header, so its state never changes:
        # a click switches workspace and the check is put back afterwards.
        item = button(name, callback)
        item.setCheckable(True)
        item.setChecked(name == active)
        item.clicked.connect(lambda _checked=False, item=item, keep=name == active: item.setChecked(keep))
        item.setProperty("role", "workspaceTab")
        # Keyboard focus only: a click would leave the focus outline on the
        # tab just left, so the inactive tab looked different per workspace.
        item.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        item.setProperty("active", name == active)
        if name == active:
            item.setAccessibleDescription("Current workspace")
        row.addWidget(item)
        buttons.append(item)
    top.addWidget(switch)
    return header, menu, *buttons


def set_choices(widget, choices, selected=None):
    current = widget.currentData() if selected is None else selected
    blocked = widget.blockSignals(True)
    widget.clear()
    items = choices.items() if hasattr(choices, "items") else ((v, str(v)) for v in choices)
    for key, title in items:
        widget.addItem(title, key)
    widget.setCurrentIndex(max(0, widget.findData(current)))
    widget.blockSignals(blocked)


def scroll(content):
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setProperty("role", "settings")
    area.setWidgetResizable(True)
    # Panels wrap and stack instead: a horizontal scrollbar hides controls
    # at the compact widths this has to work at.
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area


class _SendStepButton(QPushButton):
    """One tab in Send's 3-step segmented bar: title + live 1-line summary."""

    def __init__(self, title):
        super().__init__()
        self.setCheckable(True)
        self.setProperty("role", "sendStepTab")
        self.setProperty("active", False)
        self.setAccessibleName(title)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(6, 5, 6, 5)
        box.setSpacing(1)
        self.title_label = styled_label(title, role="heading")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.summary_label = QLabel("")
        self.summary_label.setProperty("role", "caption")
        self.summary_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.summary_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        box.addWidget(self.title_label)
        box.addWidget(self.summary_label)
        self._summary_text = ""
        # Compatibility attributes for callers/tests inspecting a section header.
        self.heading = self
        self.summary = self.summary_label
        self.page = None

    def sizeHint(self):
        fm = self.fontMetrics()
        h = fm.height() * 2 + 16
        return QSize(max(96, fm.horizontalAdvance(self.title_label.text()) + 20), h)

    def minimumSizeHint(self):
        return QSize(84, self.sizeHint().height())

    def set_summary_text(self, text, attention=False):
        self._summary_text = text or ""
        role = "warning" if attention else "caption"
        if self.summary_label.property("role") != role:
            self.summary_label.setProperty("role", role)
            self.summary_label.style().unpolish(self.summary_label)
            self.summary_label.style().polish(self.summary_label)
        self._update_elided()
        self.setToolTip(f"{self.title_label.text()}: {self._summary_text}" if self._summary_text else self.title_label.text())
        self.setAccessibleDescription(self._summary_text)

    def _update_elided(self):
        avail = max(40, self.width() - 14)
        elided = self.summary_label.fontMetrics().elidedText(self._summary_text, Qt.TextElideMode.ElideRight, avail)
        self.summary_label.setText(elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elided()


class SectionColumn(QWidget):
    """Send's settings as a segmented 3-step inspector (Layout | Printed Sheet | Cut Job)
    with live 1-line summaries always visible in the top step strip."""

    currentChanged = Signal(int)
    collapsedChanged = Signal(int, bool)

    def __init__(self):
        super().__init__()
        self.setProperty("role", "settingsPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.step_bar = QFrame()
        self.step_bar.setObjectName("sendStepBar")
        self.step_bar.setFixedHeight(46)
        self.step_row = QHBoxLayout(self.step_bar)
        self.step_row.setContentsMargins(0, 0, 0, 0)
        self.step_row.setSpacing(0)
        outer.addWidget(self.step_bar)
        from PySide6.QtWidgets import QStackedWidget
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.sections, self.titles, self.keys, self._scrolls = [], [], [], []
        self._current = 0

    def addTab(self, page, title, key=None):
        index = len(self.sections)
        btn = _SendStepButton(title)
        btn.page = page
        btn.clicked.connect(lambda _checked=False, idx=index: self.setCurrentIndex(idx))
        self.step_row.addWidget(btn, 1)
        area = scroll(page)
        self.stack.addWidget(area)
        self.sections.append(btn)
        self._scrolls.append(area)
        self.titles.append(title)
        self.keys.append(key or title)
        if index == 0:
            self._apply_active(0)
        return index

    def _apply_active(self, index):
        self._current = index
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.sections):
            active = i == index
            btn.setChecked(active)
            if btn.property("active") != active:
                btn.setProperty("active", active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

    def set_step_bar_visible(self, visible):
        self.step_bar.setVisible(visible)

    def is_expanded(self, index):
        return 0 <= index < len(self.sections) and index == self._current

    def set_expanded(self, index, shown):
        if shown and 0 <= index < len(self.sections):
            self.setCurrentIndex(index)

    def collapsed_keys(self):
        return {key for index, key in enumerate(self.keys) if index != self._current}

    def set_summary(self, index, text, attention=False):
        if 0 <= index < len(self.sections):
            self.sections[index].set_summary_text(text, attention)

    def count(self):
        return len(self.sections)

    def tabText(self, index):
        return self.titles[index]

    def widget(self, index=None):
        """The scroll area for the requested (or active) step."""
        if index is None:
            return self.currentWidget()
        return self._scrolls[index] if 0 <= index < len(self._scrolls) else None

    def currentWidget(self):
        return self._scrolls[self._current] if self._scrolls else None

    def section(self, index):
        return self.sections[index]

    def currentIndex(self):
        return self._current

    def setCurrentIndex(self, index):
        if not 0 <= index < len(self.sections):
            return
        changed = index != self._current
        self._apply_active(index)
        if changed:
            self.currentChanged.emit(index)

    def verticalScrollBar(self):
        area = self.currentWidget()
        return area.verticalScrollBar() if area is not None else None


def align_form_labels(root):
    """Give every form label in one tier of ``root`` the same width, so the
    fields of stacked cards start at one x. The everyday cards are one tier;
    each Advanced Options section is its own, so its longer labels do not
    push the everyday fields right."""
    tiers = {}
    for form in root.findChildren(QFormLayout):
        tier = form.parentWidget()
        while tier is not None and tier is not root and getattr(tier, "disclosure", None) is None:
            tier = tier.parentWidget()
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            label = item.widget() if item is not None else None
            if isinstance(label, QLabel):
                label.ensurePolished()  # the card stylesheet sets the label's font
                label.setMinimumWidth(0)
                tiers.setdefault(id(tier), []).append(label)
    for labels in tiers.values():
        width = max(label.sizeHint().width() for label in labels)
        for label in labels:
            label.setMinimumWidth(width)


class SectionBlock(QFrame):
    """Flat typographic settings group with a crisp hairline separator and an
    optional inline header action button (never overlapping a box border)."""

    def __init__(self, title, action=None):
        super().__init__()
        self.setProperty("role", "sectionBlock")
        self._title = title
        self.action = action

    def title(self):
        return self._title


class ActionCard(SectionBlock):
    """Compatibility alias for a SectionBlock with an inline header action."""

    def __init__(self, title, action):
        super().__init__(title, action)


class Page(QWidget):
    def __init__(self):
        super().__init__()
        self.setProperty("role", "settingsPage")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 4, 0, 12)
        self.body.setSpacing(0)

    def group(self, title, *, action=None):
        box = SectionBlock(title, action) if action is None else ActionCard(title, action)
        self.body.addWidget(box)
        form = Form(box)
        form.setContentsMargins(14, 10, 14, 12)
        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(8)
        heading = styled_label(title, role="heading")
        row.addWidget(heading, 1)
        if action is not None:
            row.addWidget(action)
        form.addRow(header)
        return form

    def section(self):
        section = Page()
        section.body.setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(section)
        return section

    def advanced(self, title="Advanced Options"):
        toggle = QToolButton(text=title, checkable=True, arrowType=Qt.ArrowType.RightArrow,
                             toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setProperty("role", "disclosure")
        holder = QWidget()
        holder_row = QHBoxLayout(holder)
        holder_row.setContentsMargins(10, 8, 10, 4)
        holder_row.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
        holder_row.addStretch(1)
        self.body.addWidget(holder)
        section = self.section()
        section.disclosure = toggle
        section.disclosure_holder = holder
        section.hide()
        toggle.toggled.connect(section.setVisible)
        toggle.toggled.connect(lambda shown: toggle.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow))
        return section

    def finish(self):
        self.body.addStretch(1)
        return scroll(self)

    def finish_section(self):
        """Add trailing stretch so controls stay top-aligned inside a step scroll area."""
        self.body.addStretch(1)
        return self


def draw_check_badge(painter, center, radius, good, colorblind=False, ring=None):
    """A disc with a tick for a passed check or an exclamation mark for a failed one."""
    fill = QColor(ui_tokens.check_color(good, colorblind))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(ring), 2) if ring else Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawEllipse(center, radius, radius)
    line = QPen(QColor("white"), radius * 0.24)
    line.setCapStyle(Qt.PenCapStyle.RoundCap)
    line.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(line)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def at(point):
        return center + QPointF(*point) * radius
    if good:
        painter.drawPolyline(QPolygonF([at(point) for point in ui_tokens.BADGE_TICK]))
    else:
        painter.drawLine(*(at(point) for point in ui_tokens.BADGE_BANG))
        painter.drawPoint(at(ui_tokens.BADGE_BANG_DOT))
    painter.restore()


class CheckResult(QFrame):
    """The outcome of a check: a badge, a title and its details, tinted by the result."""

    BADGE = 11

    def __init__(self, title):
        super().__init__()
        self.good, self.colorblind = None, False
        self.rows = QVBoxLayout(self)
        self.rows.setSpacing(3)
        self.title, self.detail = Note(title), Note("")
        self.title.setProperty("role", "heading")
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.rows.addWidget(self.title)
        self.rows.addWidget(self.detail)
        self.show_result(None, title)

    def show_result(self, good, title, detail=""):
        """`good` is True or False for a result, and None before there is one."""
        self.good = good
        self.rows.setContentsMargins(*((0, 0, 0, 0) if good is None else (24 + 2 * self.BADGE, 10, 12, 10)))
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.updateGeometry()
        self.update()

    def set_colorblind(self, enabled):
        self.colorblind = enabled
        self.update()

    def text(self):
        return "\n".join(filter(None, (self.title.text(), self.detail.text())))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.good is None:
            return
        edge = QColor(ui_tokens.check_color(self.good, self.colorblind))
        tint = QColor(edge)
        tint.setAlpha(46)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(edge, 1))
        painter.setBrush(tint)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        first_line = self.title.y() + self.title.fontMetrics().height() / 2
        draw_check_badge(painter, QPointF(12 + self.BADGE, first_line + 1), self.BADGE, self.good, self.colorblind)


class Note(QLabel):
    """A wrapping label that reserves room for every line inside a scrolling form."""

    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

    def setText(self, text):
        super().setText(text)
        self.resize_contents()

    def showEvent(self, event):
        super().showEvent(event)
        self.resize_contents()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_contents()

    def resize_contents(self):
        if self.width() <= 0:
            return
        needed = max(0, self.heightForWidth(self.width()))
        if needed != self.minimumHeight():
            self.setMinimumHeight(needed)
            widget = self
            while widget is not None:
                layout = widget.layout()
                if layout is not None:
                    layout.invalidate()
                widget.updateGeometry()
                if isinstance(widget, QScrollArea):
                    break
                widget = widget.parentWidget()


class AdaptiveActions(QWidget):
    """Keep action labels intact when a settings pane gets narrow."""

    def __init__(self, buttons):
        super().__init__()
        self.buttons = buttons
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(6)
        for item in buttons:
            self.row.addWidget(item, 1)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(max(item.minimumSizeHint().width() for item in self.buttons))
        return hint

    def event(self, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            shown = [item for item in self.buttons if not item.isHidden()]
            needed = sum(item.minimumSizeHint().width() for item in shown)
            needed += self.row.spacing() * max(0, len(shown) - 1)
            direction = (QBoxLayout.Direction.TopToBottom if self.width() < needed
                         else QBoxLayout.Direction.LeftToRight)
            if self.row.direction() != direction:
                self.row.setDirection(direction)
                self.updateGeometry()
        return super().event(event)


def add_hint(form, field, text):
    """A dimmed line under a setting's row saying what it does; shown and hidden with the row."""
    target = field if form.indexOf(field) >= 0 else field.parentWidget()
    row, _role = form.getWidgetPosition(target)
    hint = Note(text)
    hint.setProperty("role", "caption")
    form.insertRow(row + 1, hint)
    field.hint = hint
    return hint


def describe(field, text):
    """Give a setting its tooltip everywhere it can be pointed at: the control, its slider, the caption
    beside a check, and the label of its form row."""
    targets = [field, getattr(field, "slider", None), getattr(field, "caption", None)]
    parent = field.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            for candidate in (field, field.parentWidget()):
                label = layout.labelForField(candidate)
                if label is not None:
                    targets.append(label)
                    break
            break
        parent = parent.parentWidget()
    for target in targets:
        if target is not None:
            target.setToolTip(text)


class CheckCaption(QLabel):
    def __init__(self, label, checkbox):
        super().__init__(label)
        self.checkbox = checkbox
        self.setWordWrap(True)
        self.setBuddy(checkbox)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setEnabled(checkbox.isEnabled())
        checkbox.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.checkbox and event.type() == QEvent.Type.EnabledChange:
            self.setEnabled(self.checkbox.isEnabled())
        return super().eventFilter(watched, event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.checkbox.setFocus(Qt.FocusReason.MouseFocusReason)
            self.checkbox.click()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class FormSlider(QSlider):
    """The slider beside a number. While it is dragged the number follows, and with it whatever the number
    changes. A step that takes long is left until the handle rests, so a drag never waits for each one."""

    SLOW, REST_MS = 0.1, 200      # seconds a step may take; milliseconds without a move

    def __init__(self, field):
        super().__init__(Qt.Orientation.Horizontal)
        self.field, self.slow = field, False
        self.setTracking(False)
        self.follow = QTimer(self, singleShot=True, timeout=self.apply)
        self.sliderPressed.connect(lambda: setattr(self, "slow", False))
        self.sliderMoved.connect(lambda _value: self.follow.start(self.REST_MS if self.slow else 0))
        self.sliderReleased.connect(self.apply)     # first, so what else runs on release sees the final number

    def apply(self):
        self.follow.stop()
        started = time.monotonic()
        self.field.setValue(self.sliderPosition())
        self.slow = time.monotonic() - started > self.SLOW


class Form(QFormLayout):
    def __init__(self, widget):
        super().__init__(widget)
        self.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.setHorizontalSpacing(10)
        self.setVerticalSpacing(7)

    def choice(self, label, choices, selected=None, changed=None):
        field = QComboBox()
        field.setMinimumContentsLength(11)
        field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        set_choices(field, choices, selected)
        if changed:
            field.currentIndexChanged.connect(lambda: changed())
        self.addRow(label, field)
        return field

    def number(self, label, value, minimum, maximum, step=1, decimals=0, changed=None, *,
               slider=False, special_text=""):
        field = QDoubleSpinBox() if decimals else QSpinBox()
        if decimals:
            field.setDecimals(decimals)
        field.setRange(minimum, maximum)
        field.setSingleStep(step)
        field.setValue(value)
        field.setKeyboardTracking(False)
        if special_text:
            field.setSpecialValueText(special_text)
        if slider:
            row = QWidget()
            content = QHBoxLayout(row)
            content.setContentsMargins(0, 0, 0, 0)
            content.setSpacing(9)
            track = FormSlider(field)
            track.setProperty("role", "cutSlider")
            track.setMinimumWidth(84)
            track.setAccessibleName(label)
            field.setAccessibleName(f"{label} value")
            track.setRange(minimum, maximum)
            track.setSingleStep(step)
            track.setValue(value)
            track.valueChanged.connect(field.setValue)
            field.valueChanged.connect(track.setValue)
            content.addWidget(track, 1)
            field.setMinimumWidth(76)
            field.setSizePolicy(QSizePolicy.Policy.Fixed, field.sizePolicy().verticalPolicy())
            content.addWidget(field)
            field.slider = track
            self.addRow(label, row)
        else:
            self.addRow(label, field)
        # Connected last, so the slider agrees with the field by then. When *changed* corrects the
        # value, a slider still to be told the old one would set it again, without end.
        if changed:
            field.valueChanged.connect(lambda: changed())
        return field

    def check(self, label, value=False, changed=None):
        """A checkbox with its label as a separate wrapping caption: QCheckBox text never wraps, so a long
        one is clipped at the widths the inspector has to work at. Every check is built this way, so their
        boxes and labels line up."""
        field = QCheckBox(label)
        field.setChecked(value)
        if changed:
            field.toggled.connect(lambda: changed())
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        field.setText("")
        field.setAccessibleName(label)
        caption = CheckCaption(label, field)
        layout.addWidget(field)
        layout.addWidget(caption, 1)
        field.caption = caption
        self.addRow(row)
        return field

    def holders(self, changed):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        field = QSpinBox(row)
        field.setRange(1, 2)
        field.hide()
        picker = QButtonGroup(row)
        for slot in (1, 2):
            tab = QPushButton(f"Tool Holder {slot}", checkable=True)
            tab.setProperty("role", "holder")
            tab.setMinimumHeight(28)
            picker.addButton(tab, slot)
            layout.addWidget(tab, 1)
        picker.button(1).setChecked(True)
        picker.idClicked.connect(field.setValue)
        field.valueChanged.connect(lambda slot: picker.button(slot).setChecked(True))
        field.valueChanged.connect(lambda: changed())
        field.holders = picker
        self.addRow(row)
        return field

    def text(self, label, value="", changed=None):
        field = QLineEdit(value)
        if changed:
            field.editingFinished.connect(changed)
        self.addRow(label, field)
        return field

    def check_result(self, title):
        field = CheckResult(title)
        self.addRow(field)
        return field

    def note(self, text=""):
        field = Note(text)
        self.addRow(field)
        return field

    def push(self, label, callback):
        field = button(label, callback)
        self.addRow(field)
        return field

    def actions(self, *buttons):
        row = QHBoxLayout()
        row.setSpacing(6)
        for widget in buttons:
            row.addWidget(widget, 1)
        self.addRow(row)


def design_divider(*, vertical=False):
    divider = QFrame()
    divider.setProperty("role", "designDivider")
    if vertical:
        divider.setFixedSize(1, 24)
    else:
        divider.setFixedHeight(1)
    return divider


def icon_outline(strokes):
    outline = QPainterPath()
    for first, *rest in strokes:
        outline.moveTo(*first)
        for point in rest:
            outline.lineTo(*point)
    return outline


def design_icon(tool, color, size=18):
    dpr = 3
    pixmap = QPixmap(size * dpr, size * dpr)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(QPen(color, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(icon_outline(tool.strokes))
    painter.end()
    return QIcon(pixmap)


class RibbonButton(QToolButton):
    """Icon+text button whose icon follows light/dark palette changes."""

    def __init__(self, tool, icon_size=18):
        super().__init__()
        self._tool = tool
        self._icon_size = icon_size
        self.setIconSize(QSize(icon_size, icon_size))
        self.refresh_icon()

    def refresh_icon(self):
        self.setIcon(design_icon(self._tool, self.palette().buttonText().color(), size=self._icon_size))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationPaletteChange):
            self.refresh_icon()


def ribbon_button(tool, callback=None, *, label=None, menu=None, tip=""):
    """Icon+text button for the Design command and options bar."""
    widget = RibbonButton(tool, icon_size=18)
    widget.setProperty("role", "designRibbonMenu" if menu is not None else "designRibbon")
    widget.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    widget.setText(label or tool.label)
    widget.setAccessibleName(tool.label)
    widget.setToolTip(tip or tool.tooltip)
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    if menu is not None:
        widget.setMenu(menu)
        widget.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    elif callback is not None:
        widget.clicked.connect(lambda _checked=False: callback())
    return widget


class DesignIconButton(QToolButton):
    def __init__(self, tool, *, checkable=False, action=None, size=36, icon_size=None, role="designTool"):
        super().__init__()
        if action is not None:
            self.setDefaultAction(action)
        self.setCheckable(checkable)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty("role", role)
        self.setFixedSize(size, size)
        self._icon_size = icon_size if icon_size is not None else max(16, min(22, size - 14))
        self.flyout = False
        self.set_tool(tool)
        if action is not None:
            self.setToolTip(action.toolTip())

    def set_tool(self, tool):
        self.setText(tool.label)
        self.setAccessibleName(tool.label)
        self.setAccessibleDescription(tool.hint)
        self.setToolTip(tool.tooltip)
        self.outline = icon_outline(tool.strokes)
        self.update()

    def paintEvent(self, _event):
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        palette = option.palette
        if not self.isEnabled():
            color = _mix(palette.button().color(), palette.buttonText().color(), 0.45)
        elif (self.isChecked() or self.isDown()) and self.property("role") not in ("toolbarToggle", "panelAction"):
            color = _legible(QColor("white"), accent_color(palette))
        else:
            color = palette.buttonText().color()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        icon_px = min(self._icon_size, self.width() - 8, self.height() - 8)
        scale = icon_px / 24
        painter.translate((self.width() - 24 * scale) / 2, (self.height() - 24 * scale) / 2)
        painter.scale(scale, scale)
        painter.setPen(QPen(color, 1.75, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(self.outline)
        if self.flyout:
            # Small filled triangle in the bottom-right corner indicating a tool flyout.
            painter.resetTransform()
            w, h = self.width(), self.height()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(w - 3, h - 3), QPointF(w - 3, h - 8), QPointF(w - 8, h - 3)]))
        painter.end()


def rail_scroll(widget, width):
    """Wrap a vertical icon rail so compact windows can shrink below its full height."""
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFixedWidth(width)
    area.setMinimumHeight(0)
    area.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
    area.setWidget(widget)
    return area


class ToolStrip(QFrame):
    """A left drawing toolbox with grouped tools and flyout sub-menus."""

    def __init__(self, *, changed):
        super().__init__()
        self.setAccessibleName("Design toolbox")
        self.setObjectName("designToolRail")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 8)
        layout.setSpacing(4)
        self.group = QButtonGroup(self)
        self.slots = {}
        self.menus = {}
        self.show_group = {}
        self.choices = {}
        self._buttons_by_tool = {}
        self._last_choice = {}
        self._index = 0
        self._changed = changed
        for title, tools in TOOL_GROUPS:
            if title in ("Shape tools", "Cut tools", "View tools"):
                divider = design_divider()
                divider.setContentsMargins(4, 2, 4, 2)
                layout.addWidget(divider)
            primary = DesignIconButton(tools[0], checkable=True, size=38, icon_size=22)
            self.group.addButton(primary)
            self.slots[title] = primary
            self._last_choice[primary] = TOOL_NAMES.index(tools[0].name)
            primary.clicked.connect(lambda _checked, button=primary: self.setCurrentIndex(self._last_choice[button]))
            for tool in tools:
                self._buttons_by_tool[tool.name] = primary
            if len(tools) > 1:
                self.add_flyout(title, primary, tools)
            layout.addWidget(primary)
        layout.addStretch(1)
        self.slots["Select"].setChecked(True)

    def add_flyout(self, title, primary, tools):
        """Right-click, the menu key or a held press opens the group."""
        menu = QMenu(primary)
        menu.setAccessibleName(title)
        self.menus[title] = menu
        for tool in tools:
            name = f"{tool.label}\t{tool.shortcut}" if tool.shortcut else tool.label
            command = menu.addAction(name)
            command.setCheckable(True)
            command.setChecked(tool is tools[0])
            command.triggered.connect(lambda _checked, name=tool.name: self.setCurrentText(name))
            self.choices[tool.name] = command
        menu.aboutToShow.connect(lambda: self.color_menu_icons(tools, menu.palette().text().color()))
        primary.flyout = True
        primary.setAccessibleDescription(f"{primary.accessibleDescription()} Right-click for more {title.lower()}.")
        self.show_group[title] = show_menu = lambda: menu.popup(primary.mapToGlobal(QPoint(primary.width(), 0)))
        primary.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        primary.customContextMenuRequested.connect(lambda _point: show_menu())
        hold = QTimer(primary)
        hold.setSingleShot(True)
        hold.setInterval(450)
        primary.pressed.connect(hold.start)
        primary.released.connect(hold.stop)

        def show_on_hold():
            primary.setDown(False)
            show_menu()

        hold.timeout.connect(show_on_hold)

    def color_menu_icons(self, tools, color):
        for tool in tools:
            self.choices[tool.name].setIcon(design_icon(tool, color, size=18))

    def button_for(self, tool):
        return self._buttons_by_tool[tool]

    def currentData(self):
        return TOOL_NAMES[self.currentIndex()]

    def currentIndex(self):
        return self._index

    def setCurrentIndex(self, index):
        if 0 <= index < len(TOOLS):
            tool = TOOLS[index]
            primary = self.button_for(tool.name)
            last = self._last_choice[primary]
            if last != index:
                self.choices[TOOLS[last].name].setChecked(False)
                primary.set_tool(tool)
                self._last_choice[primary] = index
            if tool.name in self.choices:
                self.choices[tool.name].setChecked(True)
            self._index = index
            primary.setChecked(True)
            self._changed()

    def setCurrentText(self, text):
        idx = self.findData(text)
        if idx >= 0:
            self.setCurrentIndex(idx)

    def findData(self, text):
        try:
            return TOOL_NAMES.index(text)
        except ValueError:
            return -1


# Whether each section is open, by (panel title, section title). It lasts until
# Cutline closes, so a new window starts with the sections as they were left.
SECTION_STATE = {}


class Section(QWidget):
    """A heading that folds the controls under it away."""

    def __init__(self, title, body, *, owner, inset=0):
        super().__init__()
        self.body = body
        self.header = QToolButton(text=title, checkable=True,
                                  toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setProperty("role", "sectionHeader")
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.setIconSize(QSize(10, 10))
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        row = QHBoxLayout()
        row.setContentsMargins(inset, 0, inset, 0)
        row.addWidget(self.header)
        column.addLayout(row)
        column.addWidget(body)

        def show(expanded):
            SECTION_STATE[owner, title] = expanded
            self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
            body.setVisible(expanded)

        self.header.setChecked(SECTION_STATE.get((owner, title), True))
        show(self.header.isChecked())
        self.header.toggled.connect(show)


class DockPanel(QFrame):
    """One inspector page whose heading sits in the dock header. After
    section(), new controls go in that section until end_section()."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.title = title
        self.setAccessibleName(title)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.body = QWidget()
        self.body.setProperty("role", "dockBody")
        self.layout_ = QVBoxLayout(self.body)
        self.layout_.setContentsMargins(12, 4, 12, 10)
        self.layout_.setSpacing(8)
        self.root = self.layout_
        outer.addWidget(self.body)

    def section(self, title):
        body = QWidget()
        self.layout_ = QVBoxLayout(body)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(self.root.spacing())
        self.root.addWidget(Section(title, body, owner=self.title))

    def end_section(self):
        self.layout_ = self.root

    def form(self, title=None):
        """A well-spaced form, in its own section when titled."""
        if title:
            self.section(title)
        holder = QWidget()
        form = Form(holder)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(12)
        self.layout_.addWidget(holder)
        return form

    def row(self, *widgets, stretch=True):
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for widget in widgets:
            row.addWidget(widget)
        if stretch:
            row.addStretch()
        self.layout_.addWidget(holder)
        return holder


class ToggleSwitch(QCheckBox):
    """Restrained native-styled pill switch with full QCheckBox keyboard/a11y behavior."""

    def __init__(self, label="", parent=None):
        super().__init__(parent)
        if label:
            self.setAccessibleName(label)
            self.setToolTip(label)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        window = pal.window().color()
        text = pal.windowText().color()
        dark = window.lightnessF() <= 0.5
        accent = accent_color(pal)
        track = QRectF(2, 2, self.width() - 4, self.height() - 4)
        radius = track.height() / 2.0
        if not self.isEnabled():
            bg = _mix(window, text, 0.14)
            knob = _mix(window, text, 0.42)
        elif self.isChecked():
            bg = accent
            knob = QColor("white")
        else:
            bg = _mix(window, text, 0.28 if dark else 0.26)
            knob = _mix(window, text, 0.88) if dark else QColor("white")
        edge = _control_edge(window, text)
        if self.hasFocus():
            pen = QPen(accent, 1.5)
        elif not self.isChecked():
            pen = QPen(edge, 1.0)
        else:
            pen = Qt.PenStyle.NoPen
        painter.setPen(pen)
        painter.setBrush(bg)
        painter.drawRoundedRect(track, radius, radius)
        knob_d = track.height() - 4
        knob_x = track.right() - knob_d - 2 if self.isChecked() else track.left() + 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob)
        painter.drawEllipse(QRectF(knob_x, track.top() + 2, knob_d, knob_d))
        painter.end()


class _AnchorPointButton(QToolButton):
    """One selectable anchor node inside OriginGrid with a generous hit target."""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(20, 20)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        window = pal.window().color()
        text = pal.windowText().color()
        dark = window.lightnessF() <= 0.5
        accent = accent_color(pal)
        active = self.isChecked()
        hovered = self.underMouse() and self.isEnabled()
        if active:
            fill = accent
            edge = accent.lighter(120) if dark else accent.darker(115)
            side = 9.0
        elif hovered:
            fill = _mix(window, accent, 0.6)
            edge = accent
            side = 8.5
        else:
            fill = _mix(window, text, 0.52 if dark else 0.45)
            edge = _mix(window, text, 0.30 if dark else 0.35)
            side = 7.5
        if not self.isEnabled():
            fill = _mix(window, text, 0.24)
            edge = fill
        cx, cy = self.width() / 2.0, self.height() / 2.0
        box = QRectF(cx - side / 2.0, cy - side / 2.0, side, side)
        if self.hasFocus():
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(-2.5, -2.5, 2.5, 2.5), 2, 2)
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(fill)
        painter.drawRect(box)
        painter.end()


class OriginGrid(QWidget):
    """Conventional 9-point bounding-box reference point selector."""

    picked = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Reference point")
        self.setToolTip("Reference point for rotation and transforms")
        self._active = (0.5, 0.5)
        self.buttons = {}
        self.setFixedSize(64, 64)
        grid = QGridLayout(self)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(1)
        for row, vertical in enumerate(("Top", "Middle", "Bottom")):
            for col, horizontal in enumerate(("left", "center", "right")):
                key = (col / 2, row / 2)
                label = f"{vertical} {horizontal}"
                cell = _AnchorPointButton(label, self)
                cell.clicked.connect(lambda _checked=False, point=key: self.select(*point, emit=True))
                grid.addWidget(cell, row, col, Qt.AlignmentFlag.AlignCenter)
                self.buttons[key] = cell
        self.select(0.5, 0.5, emit=False)

    def select(self, x, y, *, emit=False):
        self._active = (x, y)
        for point, cell in self.buttons.items():
            cell.setChecked(point == self._active)
            cell.update()
        self.update()
        if emit:
            self.picked.emit(x, y)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tl = self.buttons[(0.0, 0.0)].geometry().center()
        br = self.buttons[(1.0, 1.0)].geometry().center()
        pal = self.palette()
        line = _mix(pal.window().color(), pal.windowText().color(), 0.34)
        if not self.isEnabled():
            line.setAlphaF(0.35)
        painter.setPen(QPen(line, 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(tl.x(), tl.y(), br.x() - tl.x(), br.y() - tl.y()))
        painter.end()


class FittedScrollArea(QScrollArea):
    """A scroll area that asks for its content's whole size, so a window holding it opens
    as large as its content and scrolls only when the screen is too small for it."""

    def __init__(self):
        super().__init__(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def sizeHint(self):
        content = self.widget().sizeHint() if self.widget() is not None else QSize()
        return QSize(content.width() + self.verticalScrollBar().sizeHint().width(), content.height())


class _DockedPanelPage(QScrollArea):
    """Scrollable docked panel container inside Design's right inspector.
    Exposes reject()/close() to return cleanly to Properties."""

    def __init__(self, panel, on_close):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(panel)
        self._on_close = on_close

    def reject(self):
        self._on_close()

    def close(self):
        self._on_close()
        return True


class Inspector(QFrame):
    """Design's unified right inspector: contextual Properties by default, or
    any tool panel (Page Setup, Transform, Offset, Replicate, Path Operations,
    Trace, Nest, Grid and Guides) docked in place without blocking the canvas."""

    changed = Signal()
    sidebar_toggled = Signal(bool)

    def __init__(self, window):
        super().__init__()
        self.setObjectName("designDock")
        self.window_parent = window
        self.panels, self._titles, self._sections, self._dialogs = {}, {}, {}, {}
        self._rail_buttons = {}
        self._context, self._pinned, self._current_key = frozenset(), None, "properties"
        self._active_mode = "properties"
        self._sidebar_open = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header_frame = QFrame()
        header = QHBoxLayout(header_frame)
        header.setContentsMargins(12, 6, 8, 6)
        header.setSpacing(6)
        self.heading = styled_label("Properties", role="panelTitle")
        header.addWidget(self.heading, 1)
        self.back_button = QToolButton()
        self.back_button.setText("×")
        self.back_button.setAccessibleName("Back to Properties")
        self.back_button.setToolTip("Back to Properties")
        self.back_button.setProperty("role", "toolbarToggle")
        self.back_button.setFixedSize(26, 26)
        self.back_button.clicked.connect(lambda: self.open("properties"))
        self.back_button.hide()
        header.addWidget(self.back_button)
        self._header_frame = header_frame
        layout.addWidget(header_frame)
        layout.addWidget(design_divider())

        from PySide6.QtWidgets import QStackedWidget
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.pages = QScrollArea()
        self.pages.setFrameShape(QFrame.Shape.NoFrame)
        self.pages.setWidgetResizable(True)
        self.pages.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.column = QVBoxLayout(content)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.empty = QWidget()
        self.empty_layout = QVBoxLayout(self.empty)
        self.empty_layout.setContentsMargins(12, 10, 12, 10)
        self.empty_layout.setSpacing(8)
        hint = styled_label("Select an object to view its properties.", role="caption")
        hint.setWordWrap(True)
        self.empty_layout.addWidget(hint)
        self.column.addWidget(self.empty)
        self.column.addStretch(1)
        self.pages.setWidget(content)
        self.stack.addWidget(self.pages)

    def build_panel_rail(self, icons, order):
        """Slim vertical icon strip on the right edge for 1-click docked panel access."""
        rail = QFrame()
        rail.setObjectName("designPanelRail")
        rail.setFixedWidth(UI_TOKENS["panel_rail_width"])
        col = QVBoxLayout(rail)
        col.setContentsMargins(4, 4, 4, 4)
        col.setSpacing(2)
        self._rail_buttons.clear()
        for idx, key in enumerate(order):
            if idx == 1:
                col.addWidget(design_divider())
            icon = icons[key]
            btn = DesignIconButton(icon, checkable=True, size=30,
                                   icon_size=17, role="panelTab")
            btn.setToolTip(f"{icon.name}\n{icon.hint}" if icon.hint else icon.name)
            btn.setAccessibleName(icon.name)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_rail_clicked(k))
            col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            self._rail_buttons[key] = btn
        col.addStretch(1)
        self._sync_rail()
        return rail

    def _on_rail_clicked(self, key):
        if self._sidebar_open and self._active_mode == key:
            if key != "properties":
                self.open("properties")
            else:
                self._sidebar_open = False
                self.sidebar_toggled.emit(False)
                self._sync_rail()
        else:
            self.open(key)

    def _sync_rail(self):
        for key, btn in self._rail_buttons.items():
            btn.setChecked(self._sidebar_open and self._active_mode == key)

    def add(self, key, title, _icon=None, *, window=False):
        panel = DockPanel(title)
        self.panels[key] = panel
        self._titles[key] = title
        if window:
            page = _DockedPanelPage(panel, lambda: self.open("properties"))
            self.stack.addWidget(page)
            self._dialogs[key] = page
        else:
            section = QWidget()
            column = QVBoxLayout(section)
            column.setContentsMargins(0, 8, 0, 0)
            column.setSpacing(0)
            section.fold = Section(title, panel, owner="Properties", inset=8)
            column.addWidget(section.fold)
            column.addWidget(design_divider())
            section.hide()
            self.column.insertWidget(self.column.count() - 1, section)
            self._sections[key] = section
        return panel

    def finish(self):
        """Called once every panel is built."""
        self._sync_rail()

    @staticmethod
    def fit_window(_dialog):
        """No-op for docked panels: sizing is handled by the sidebar splitter."""
        return

    def set_context(self, keys):
        """Show the sections that apply now. A section opened by hand stays
        until the selection changes what applies."""
        keys = frozenset(keys)
        if keys != self._context:
            self._pinned = None
        self._context = keys
        self._update()

    def _update(self):
        shown = set(self._context)
        if self._pinned in self._sections:
            shown.add(self._pinned)
        for key, section in self._sections.items():
            section.setVisible(key in shown)
        self.empty.setVisible(not shown)

    def open(self, key):
        if key == "properties":
            self._active_mode = "properties"
            self._current_key = "properties"
            self.stack.setCurrentWidget(self.pages)
            self.heading.setText("Properties")
            self.back_button.hide()
            if not self._sidebar_open:
                self._sidebar_open = True
                self.sidebar_toggled.emit(True)
            self._sync_rail()
            self.changed.emit()
            return
        if key not in self.panels:
            return
        self._current_key = key
        if not self._sidebar_open:
            self._sidebar_open = True
            self.sidebar_toggled.emit(True)
        if key in self._dialogs:
            self._active_mode = key
            self.stack.setCurrentWidget(self._dialogs[key])
            self.heading.setText(self._titles[key])
            self.back_button.show()
        else:
            self._active_mode = "properties"
            self.stack.setCurrentWidget(self.pages)
            self.heading.setText("Properties")
            self.back_button.hide()
            self._pinned = key
            self._update()
            section = self._sections[key]
            section.fold.header.setChecked(True)
            QTimer.singleShot(0, self, lambda: self.pages.ensureWidgetVisible(section, 0, 0))
        self._sync_rail()
        self.changed.emit()

    def window(self, key):
        return self._dialogs.get(key)

    def close_windows(self):
        if self._active_mode != "properties":
            self.open("properties")

    def set_sidebar_open(self, open_):
        self._sidebar_open = bool(open_)
        self._sync_rail()

    def current_key(self):
        return self._current_key

    def active_tool_panel(self):
        if not self._sidebar_open:
            return None
        return self._active_mode if self._active_mode in self._dialogs else None

    def current_title(self):
        return "Properties" if self._active_mode == "properties" else self._titles.get(self._active_mode, "")

    def shown(self):
        if self._active_mode in self._dialogs:
            return [self._active_mode]
        return [key for key in self.panels
                if key in self._sections and self._sections[key].isVisibleTo(self)]

    def preferred_content_height(self):
        header = max(40, self._header_frame.sizeHint().height()) + 2
        current = self.stack.currentWidget()
        inner = current.widget() if isinstance(current, QScrollArea) else current
        if inner is not None and inner.layout() is not None:
            inner.layout().activate()
            return header + inner.sizeHint().height() + 6
        return header + 240


# Studio's basic color menu, a plain palette that reads on screen and in print.
BASIC_COLORS = ("#000000", "#595959", "#a6a6a6", "#ffffff", "#d0202e", "#f26b1d", "#f7c600", "#3fa34d",
                "#1f6f3a", "#1f8fd1", "#244b9a", "#6b3fa0", "#d23c8f", "#8b5a2b", "#00a99d", "#e0313f")


class ToastBanner(QFrame):
    """Floating notification banner at the bottom center of a workspace,
    matching GTK's Adw.ToastOverlay without creating a native QStatusBar."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("toastBanner")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(8)
        self.label = styled_label("", role="body")
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        close = QToolButton()
        close.setText("×")
        close.setAccessibleName("Dismiss message")
        close.setProperty("role", "toolbarToggle")
        close.setFixedSize(22, 22)
        close.clicked.connect(self.hide)
        row.addWidget(close)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._message = ""
        self.hide()
        parent.installEventFilter(self)

    def current_message(self):
        return self._message if self.isVisible() else ""

    def show_message(self, text, timeout_ms=7000):
        self._message = text or ""
        if not self._message:
            self.hide()
            return
        self.label.setText(self._message)
        self._reposition()
        self.show()
        self.raise_()
        self._timer.start(timeout_ms)

    def _reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        max_w = max(240, min(560, parent.width() - 48))
        self.label.setMaximumWidth(max_w - 50)
        self.adjustSize()
        w = min(max_w, max(180, self.sizeHint().width()))
        h = self.sizeHint().height()
        x = max(12, (parent.width() - w) // 2)
        y = max(12, parent.height() - h - 54)
        self.setGeometry(x, y, w, h)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self._reposition()
        return super().eventFilter(watched, event)


class ColorSwatch(QToolButton):
    """A color well: the current color (hatched when clear) with Studio's
    basic colors, Clear, Pick from Canvas and More Colors in its menu."""

    picked = Signal(str)
    pick_from_canvas = Signal()

    def __init__(self, label, *, allow_pick=True):
        super().__init__()
        self.label = label
        self.color, self.mixed = "", False
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFixedSize(52, 24)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        grid_holder = QWidget()
        grid = QVBoxLayout(grid_holder)
        grid.setContentsMargins(6, 6, 6, 6)
        grid.setSpacing(4)
        # Clear + all 16 basic colors in two clean rows (Clear + 8, then 8).
        rows = [QHBoxLayout() for _ in range(2)]
        for row_layout in rows:
            row_layout.setSpacing(3)
            grid.addLayout(row_layout)
        self.swatches = {}
        border_color = _control_edge(self.palette().window().color(), self.palette().windowText().color()).name()
        for i, value in enumerate(("", *BASIC_COLORS)):
            swatch = QToolButton()
            swatch.setFixedSize(20, 20)
            swatch.setAccessibleName(value or "Clear")
            swatch.setToolTip(value or "Clear")
            swatch.setStyleSheet(f"background: {value}; border: 1px solid {border_color};" if value else
                                 "background: qlineargradient(x1:0, y1:1, x2:1, y2:0, stop:0.45 white, "
                                 f"stop:0.5 #d0202e, stop:0.55 white); border: 1px solid {border_color};")
            swatch.clicked.connect(lambda _checked=False, value=value: (menu.close(), self.choose(value)))
            self.swatches[value] = swatch
            rows[0 if i < 9 else 1].addWidget(swatch)
        rows[1].addStretch(1)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(grid_holder)
        menu.addAction(holder)
        menu.addSeparator()
        if allow_pick:
            menu.addAction("Pick from Canvas", self.pick_from_canvas.emit)
        menu.addAction("More Colors…", self.more)
        self.setMenu(menu)

    def choose(self, value):
        self.set_color(value)
        self.picked.emit(value)

    def more(self):
        from PySide6.QtWidgets import QColorDialog

        chosen = QColorDialog.getColor(QColor(self.color or "#313945"), self, self.label)
        if chosen.isValid():
            self.choose(chosen.name())

    def set_color(self, value, mixed=False):
        self.color, self.mixed = value or "", mixed
        self.setAccessibleDescription("Mixed" if mixed else value or "Clear")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        well = QRectF(5, 5, self.width() - 18, self.height() - 10)
        pal = self.palette()
        edge = _control_edge(pal.window().color(), pal.windowText().color())
        painter.setPen(QPen(edge, 1))
        if self.mixed:
            painter.setBrush(pal.base())
            painter.drawRect(well)
            painter.drawText(well, Qt.AlignmentFlag.AlignCenter, "…")
        elif self.color:
            painter.setBrush(QColor(self.color))
            painter.drawRect(well)
        else:
            painter.setBrush(QColor("white"))
            painter.drawRect(well)
            painter.setPen(QPen(QColor("#d0202e"), 1.4))
            painter.drawLine(well.bottomLeft(), well.topRight())
        painter.end()


class CommandPaletteDialog(QDialog):
    """Searchable keyboard command palette (Ctrl+K) for Design and Send."""

    def __init__(self, parent, commands):
        super().__init__(parent)
        from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem
        from . import command_palette

        self._palette_mod = command_palette
        self._commands = tuple(commands)
        self._visible = []
        self._invoked = False
        self.setWindowTitle("Command Palette")
        self.setModal(True)
        self.resize(520, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Type a command, panel, shape, or material…")
        self.search.setAccessibleName("Search commands")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)

        self.results = QListWidget()
        self.results.setAccessibleName("Matching commands")
        self.results.setUniformItemSizes(True)
        layout.addWidget(self.results, 1)

        self.empty_label = styled_label("No matching commands.", role="caption")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        layout.addWidget(self.empty_label)

        self.search.textChanged.connect(self._refresh)
        self.search.returnPressed.connect(self._run_selected)
        self.results.itemActivated.connect(lambda _item: self._run_selected())
        self.results.itemClicked.connect(lambda _item: self._run_selected())
        self.search.installEventFilter(self)
        self._refresh("")
        self.search.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            count = self.results.count()
            if key == Qt.Key.Key_Down and count:
                self.results.setCurrentRow((self.results.currentRow() + 1) % count)
                return True
            if key == Qt.Key.Key_Up and count:
                self.results.setCurrentRow((self.results.currentRow() - 1) % count)
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(watched, event)

    def _refresh(self, query):
        from PySide6.QtWidgets import QListWidgetItem

        self._visible = self._palette_mod.filter_commands(query, self._commands)
        self.results.clear()
        for cmd in self._visible:
            meta = f"{cmd.category} · {cmd.shortcut}" if cmd.shortcut else cmd.category
            item = QListWidgetItem(f"{cmd.label} ({meta})")
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(8, 4, 8, 4)
            row_layout.setSpacing(12)
            name_lbl = QLabel(cmd.label)
            meta_lbl = styled_label(meta, "caption")
            meta_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row_layout.addWidget(name_lbl, 1)
            row_layout.addWidget(meta_lbl)
            item.setSizeHint(row.sizeHint())
            self.results.addItem(item)
            self.results.setItemWidget(item, row)
        has_items = bool(self._visible)
        self.results.setVisible(has_items)
        self.empty_label.setVisible(not has_items)
        if has_items:
            self.results.setCurrentRow(0)

    def _run_selected(self):
        if self._invoked:
            return
        row = self.results.currentRow()
        if not (0 <= row < len(self._visible)):
            return
        self._invoked = True
        cmd = self._visible[row]
        self.accept()
        cmd.callback()
