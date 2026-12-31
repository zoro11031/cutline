"""Qt Design editor for the existing versioned Design projects."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import base64
import math
from math import dist
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QFont, QIcon, QImage, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QSyntaxHighlighter, QTextCharFormat, QTransform)
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QToolButton, QVBoxLayout, QWidget)

from . import (appearance, canvas_hud, config, design_text, design_tools, editor_model as model, geometry, graphtec, importer, new_document, path_edit,
               perforation, pixscan, presets, regmarks,
               transforms,
               sources, sticker_assets,
               sticker_print, sticker_trace, text_box, text_runs, twomf)
from .desktop_help import CONTROL_HELP, DESIGN_HELP, LAYER_HELP
from .design_tools import (ALIGNMENT_ROWS, CLICK_PATH_TOOLS, COMMAND_ICONS, DRAWING_TOOLS, NOTICE_LINES, OBJECT_ICONS, PREVIEW_COLOR,
                           UNSENT_OUTLINE_COLOR, IMAGE_EFFECTS, TRANSFORM_FIELDS, TRANSFORM_ICONS, TURN_RIGHT, WORKSPACE_KEYS, WORKSPACE_TOOLS, contextual_hint,
                           grid_lines, guide_at, place_guide, radius_at, radius_handle, rotation_handle, ruler_scale,
                           scale_from_corner, segment_measurement, status_line, stretch_factor)
from .qt_canvas import (SheetView, ZoomControls, draw_contours, draw_feed_arrow, draw_guides, draw_marks, draw_paper, shape_pen,
                        draw_path, pen, rect)
from . import qt_emboss
from . import open_designs, qt_regmarks, qt_rhinestone, qt_stencilcraft, sketch, stipple
from . import sketch_edge
from . import warp
from .open_designs import Document, OpenDesigns, document_field
from .qt_controls import (ColorSwatch, DesignIconButton, DockPanel, Inspector, NoticeText, OriginGrid, Section, StatusLine, Tasks,
                          ToggleSwitch, ToolStrip, UI_TOKENS, accent_color, align_form_labels, bar, button, design_divider, design_icon,
                          footer_bar_widget, icon_outline, paint_icon, rail_scroll, ribbon_button, set_choices, styled_label,
                          workspace_header, workspace_layout)

FILL_KINDS = {"color": "Color", "gradient": "Gradient", "pattern": "Pattern"}
DESIGN_FILTER = ("Designs (*.scc-template *.2mf *.2MF);;"
                 "Artwork (*.svg *.SVG *.dxf *.DXF *.gsd *.GSD *.studio3 *.STUDIO3 *.pdf *.PDF *.ai *.AI *.eps *.EPS "
                 f"*.stencilcraft *.STENCILCRAFT {' '.join(sources.EMBROIDERY_PATTERNS)})")
ACTION_LABELS = {"Cut": "Cut", "Score": "Score", "None": "None (not cut)"}
# One clipboard for every Design document, so an outline traced on one page
# can be pasted into a new one, as in Studio's template workflow.
_clipboard = open_designs.Clipboard()

OBJECT_META_ROLE = Qt.ItemDataRole.UserRole + 1
OBJECT_RENAME_ROLE = Qt.ItemDataRole.UserRole + 2


class ObjectRowDelegate(QStyledItemDelegate):
    """Render each Objects row with Eye, Lock, object-type icon, clean name, and cut-action cue."""

    ROW_HEIGHT = UI_TOKENS["object_row_height"]
    EYE_WIDTH = 26
    LOCK_WIDTH = 26
    ICON_WIDTH = 22
    INDENT_WIDTH = 16
    DISCLOSURE_WIDTH = 16
    STRIPE_WIDTH = 4   # the layer's color, down the left of its row and its objects' rows

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        height = max(self.ROW_HEIGHT, option.fontMetrics.height() + 12)
        return QSize(hint.width(), height)

    @classmethod
    def hit_rects(cls, row_rect: QRect, meta: dict):
        x = row_rect.left() + 6 + cls.STRIPE_WIDTH
        cy = row_rect.top()
        h = row_rect.height()
        # As in Illustrator, eye and lock keep their columns and the rest indents under its layer.
        eye = QRect(x, cy, cls.EYE_WIDTH, h)
        x += cls.EYE_WIDTH + 2
        lock = QRect(x, cy, cls.LOCK_WIDTH, h)
        x += cls.LOCK_WIDTH + 4 + cls.INDENT_WIDTH * int(meta.get("indent") or 0)
        disclosure = QRect(x, cy, cls.DISCLOSURE_WIDTH, h) if meta.get("is_group") else QRect()
        x += cls.DISCLOSURE_WIDTH
        icon = QRect(x, cy, cls.ICON_WIDTH, h)
        x += cls.ICON_WIDTH + 4
        text = QRect(x, cy, max(20, row_rect.right() - x - 6), h)
        return disclosure, eye, lock, icon, text

    @staticmethod
    def _draw_tool_glyph(painter, area: QRect, tool, color: QColor, size: int = 16):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = size / 24.0
        painter.translate(area.center().x() - 12 * scale, area.center().y() - 12 * scale)
        painter.scale(scale, scale)
        paint_icon(painter, tool, color)
        painter.restore()

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        meta = index.data(OBJECT_META_ROLE) or {}
        painter.save()
        # Draw background / selection / hover via style without default checkbox/text
        opt.text = ""
        opt.icon = opt.icon.__class__()
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDisplay
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if meta.get("color"):
            painter.fillRect(QRect(opt.rect.left() + 2, opt.rect.top() + 1, self.STRIPE_WIDTH,
                                   opt.rect.height() - 2), QColor(meta["color"]))

        disclosure, eye, lock, icon_rect, text_rect = self.hit_rects(opt.rect, meta)
        palette = opt.palette
        base_ink = palette.text().color()
        dim_ink = QColor(base_ink)
        dim_ink.setAlphaF(0.42)
        accent = accent_color(palette)

        visible = meta.get("visible", True)
        locked = meta.get("locked", False)
        action = meta.get("action", "Cut")

        if meta.get("is_group"):
            painter.setPen(base_ink)
            chevron = "▸" if meta.get("collapsed") else "▾"
            painter.drawText(disclosure, Qt.AlignmentFlag.AlignCenter, chevron)

        eye_tool = COMMAND_ICONS["visibility"] if visible else COMMAND_ICONS["visibility_off"]
        self._draw_tool_glyph(painter, eye, eye_tool, base_ink if visible else dim_ink, size=16)

        lock_tool = COMMAND_ICONS["lock"] if locked else COMMAND_ICONS["unlock"]
        lock_color = accent if locked else QColor(base_ink.red(), base_ink.green(), base_ink.blue(), 68)
        if not locked and (opt.state & QStyle.StateFlag.State_MouseOver or opt.state & QStyle.StateFlag.State_Selected):
            lock_color = dim_ink
        self._draw_tool_glyph(painter, lock, lock_tool, lock_color, size=15)

        kind = meta.get("kind", "Path")
        type_tool = (COMMAND_ICONS["layer"] if meta.get("is_layer") else COMMAND_ICONS["group"] if meta.get("is_group")
                     else OBJECT_ICONS.get(kind, COMMAND_ICONS["path"]))
        self._draw_tool_glyph(painter, icon_rect, type_tool, base_ink if visible else dim_ink, size=15)

        # Keep Visibility, Locking, and Cut-action states semantically distinct
        tag = "No cut" if action == "None" else ("Score" if action == "Score" else "")
        if meta.get("is_layer"):
            tag = meta.get("tag", "")
            # Illustrator marks the current layer, the one new objects go on, at the row's right.
            if getattr(opt.widget, "current_layer", None) == meta.get("layer"):
                mark = QRect(opt.rect.right() - 14, opt.rect.top(), 10, opt.rect.height())
                cy = mark.center().y()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent)
                painter.drawPolygon(QPolygonF([QPointF(mark.right(), cy - 5), QPointF(mark.left(), cy),
                                               QPointF(mark.right(), cy + 5)]))
                text_rect = QRect(text_rect.left(), text_rect.top(), text_rect.width() - 16, text_rect.height())
        if tag and (meta.get("is_layer") or not meta.get("is_group")):
            # A copy: setting the size on opt.font itself shrank the row's own label.
            tag_font = QFont(opt.font)
            tag_font.setPointSizeF(max(7.5, tag_font.pointSizeF() * 0.85))
            painter.setFont(tag_font)
            tag_w = painter.fontMetrics().horizontalAdvance(tag) + 10
            if text_rect.width() > tag_w + 40:
                tag_rect = QRect(text_rect.right() - tag_w, opt.rect.top() + 6, tag_w, opt.rect.height() - 12)
                text_rect = QRect(text_rect.left(), text_rect.top(), text_rect.width() - tag_w - 6, text_rect.height())
                pill_bg = QColor(base_ink)
                pill_bg.setAlphaF(0.10)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(pill_bg)
                painter.drawRoundedRect(tag_rect, 3, 3)
                painter.setPen(dim_ink)
                painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)

        label = index.data(Qt.ItemDataRole.DisplayRole) or ""
        text_color = base_ink if visible else dim_ink
        painter.setPen(text_color)
        font = QFont(opt.font)
        if meta.get("is_group"):
            font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        elided = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        painter.restore()

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setFrame(True)
        return editor

    def setEditorData(self, editor, index):
        current = index.data(OBJECT_RENAME_ROLE)
        if current is None:
            current = index.data(Qt.ItemDataRole.EditRole) or ""
        editor.setText(str(current))
        editor.selectAll()

    def updateEditorGeometry(self, editor, option, index):
        meta = index.data(OBJECT_META_ROLE) or {}
        _, _, _, _, text_rect = self.hit_rects(option.rect, meta)
        editor.setGeometry(text_rect.adjusted(-2, 2, 2, -2))

    def setModelData(self, editor, model_obj, index):
        model_obj.setData(index, editor.text(), OBJECT_RENAME_ROLE)


class ObjectsList(QListWidget):
    reordered = Signal(int)
    layer_dropped = Signal(object)
    eye_clicked = Signal(object)
    lock_clicked = Signal(object)
    disclosure_clicked = Signal(object)
    inline_renamed = Signal(object, str)

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setMouseTracking(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._delegate = ObjectRowDelegate(self)
        self.setItemDelegate(self._delegate)
        self._delegate.commitData.connect(self._on_inline_commit)
        self.current_layer = None   # the Design's current layer, marked on its row

    def _on_inline_commit(self, editor):
        item = self.currentItem()
        if item is not None:
            self.inline_renamed.emit(item, editor.text())

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            from PySide6.QtWidgets import QToolTip
            pos = event.pos()
            item = self.itemAt(pos)
            if item is not None:
                meta = item.data(OBJECT_META_ROLE) or {}
                row_rect = self.visualItemRect(item)
                _, eye, lock, _, _ = ObjectRowDelegate.hit_rects(row_rect, meta)
                if eye.contains(pos):
                    vis = meta.get("visible", True)
                    tip = "Visible in cut. Click to hide." if vis else "Hidden from cut. Click to show."
                    QToolTip.showText(event.globalPos(), tip, self.viewport())
                    return True
                if lock.contains(pos):
                    locked = meta.get("locked", False)
                    tip = "Locked. Click to unlock." if locked else "Unlocked. Click to lock."
                    QToolTip.showText(event.globalPos(), tip, self.viewport())
                    return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if item is not None:
                meta = item.data(OBJECT_META_ROLE) or {}
                row_rect = self.visualItemRect(item)
                disclosure, eye, lock, _, _ = ObjectRowDelegate.hit_rects(row_rect, meta)
                if meta.get("is_group") and disclosure.contains(pos):
                    self.disclosure_clicked.emit(item)
                    event.accept()
                    return
                if eye.contains(pos):
                    self.eye_clicked.emit(item)
                    event.accept()
                    return
                if lock.contains(pos):
                    self.lock_clicked.emit(item)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        if event.source() is self:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()

    def dropEvent(self, event):
        # Both drops below report IgnoreAction: the panel rebuilds itself from the project on
        # their signals, and a MoveAction makes startDrag remove the selected rows (the moved objects) too.
        if event.source() is not self:
            event.ignore()
            return
        where = event.position().toPoint()
        item = self.itemAt(where)
        meta = item.data(OBJECT_META_ROLE) or {} if item is not None else {}
        dragging_layers = any((it.data(OBJECT_META_ROLE) or {}).get("is_layer") for it in self.selectedItems())
        rect = self.visualItemRect(item) if item is not None else None
        # Objects dropped on the middle of a layer's row join that layer, as in Illustrator.
        if (meta.get("is_layer") and not dragging_layers
                and rect.top() + rect.height() / 4 <= where.y() <= rect.bottom() - rect.height() / 4):
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.accept()
            self.layer_dropped.emit(item)
            return
        if item is None:
            destination = self.count()
        else:
            destination = self.row(item) + (where.y() >= self.visualItemRect(item).center().y())
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        self.reordered.emit(destination)


class CommandStrip(QFrame):
    """Keep document and contextual actions together whenever both fit."""

    def __init__(self, document, options):
        super().__init__()
        self.document, self.options = document, options
        for bar_widget in (document, options):
            bar_widget.setParent(self)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def side_by_side(self, width):
        # The options' fields shrink toward their minimum before they need a row of their own, so a
        # selection only stacks the strip, pushing every panel down, when even that cannot fit.
        return self.document.sizeHint().width() + self.options.minimumSizeHint().width() <= width

    def settle(self):
        """Update the options' size hints now. Qt does it a level at a time as events arrive, and until it is
        done a control hidden a moment ago still takes room, so the strip could stack for a moment."""
        for layout in reversed(self.options.findChildren(QLayout)):   # inner layouts first
            layout.activate()

    def heightForWidth(self, width):
        first, second = self.document.sizeHint(), self.options.sizeHint()
        if self.side_by_side(width):
            return max(first.height(), second.height())
        return first.height() + second.height()

    def sizeHint(self):
        return QSize(self.minimumSizeHint().width(), self.heightForWidth(self.width()))

    def minimumSizeHint(self):
        return self.document.minimumSizeHint().expandedTo(self.options.minimumSizeHint())

    def arrange(self):
        width = self.width()
        first, second = self.document.sizeHint(), self.options.sizeHint()
        if self.side_by_side(width):
            self.document.setGeometry(0, 0, first.width(), self.height())
            self.options.setGeometry(first.width(), 0, width - first.width(), self.height())
        else:
            self.document.setGeometry(0, 0, min(width, first.width()), first.height())
            self.options.setGeometry(0, first.height(), width, second.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, 'options'):
            self.updateGeometry()
            self.arrange()
        return super().event(event)


class ElidedLabel(QLabel):
    """A label that elides in the middle. With ``center_on`` set, the text is
    centered on that widget (the header) rather than on the label, and moves
    only as far as the label's own space allows."""

    center_on = None

    def shown_text(self):
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, self.width())

    def text_rect(self):
        """Where centered text is drawn, in the label's coordinates."""
        width = self.fontMetrics().horizontalAdvance(self.shown_text())
        center = self.mapFrom(self.center_on, QPoint(self.center_on.width() // 2, 0)).x()
        left = max(0, min(self.width() - width, center - width // 2))
        return QRect(left, 0, width, self.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        if self.center_on is None:
            painter.drawText(self.rect(), self.alignment(), self.shown_text())
        else:
            painter.drawText(self.text_rect(), Qt.AlignmentFlag.AlignCenter, self.shown_text())


class AdaptiveCommands(QWidget):
    """Allocate the inline commands when they fit, with a menu as the minimum."""
    def __init__(self, inline, overflow):
        super().__init__()
        self.inline, self.overflow = inline, overflow
        self.row = QHBoxLayout(self)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.addWidget(inline)
        self.row.addWidget(overflow, alignment=Qt.AlignmentFlag.AlignLeft)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        overflow.hide()

    def sizeHint(self):
        return self.inline.layout().sizeHint().expandedTo(self.overflow.sizeHint())

    def minimumSizeHint(self):
        inline_min = self.inline.layout().sizeHint()
        overflow_min = self.overflow.minimumSizeHint()
        return inline_min if inline_min.width() < overflow_min.width() else overflow_min

    def settle(self):
        """Hide a part that Qt left visible after a switch made during show."""
        for part in (self.inline, self.overflow):
            if part.isHidden() and part.isVisible():
                part.show()
                part.hide()

    def event(self, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self.settle()
            inline_w = self.inline.layout().sizeHint().width()
            overflow_w = self.overflow.minimumSizeHint().width()
            inline = self.width() >= inline_w or inline_w <= overflow_w
            focus = QApplication.focusWidget()
            if inline != self.overflow.isHidden():
                self.inline.setVisible(inline)
                self.overflow.setVisible(not inline)
                QTimer.singleShot(0, self, self.settle)
                if focus and self.isAncestorOf(focus) and not focus.isVisible():
                    target = next((child for child in self.inline.findChildren(QAbstractButton)
                                   if child.isVisible() and child.isEnabled()), None) if inline else self.overflow
                    if target:
                        target.setFocus()
        return super().event(event)


class TextBox(QPlainTextEdit):
    """Studio's text box: typing goes straight onto the page inside a green
    dashed frame. Escape or a click elsewhere finishes it."""

    finished = Signal()
    style_key = Signal(str)

    def __init__(self, parent, style_controls=()):
        super().__init__(parent)
        self.style_controls = style_controls
        self.highlighter = TextStyles(self.document())
        self.setAccessibleName("Text")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QPlainTextEdit { background: rgba(255, 255, 255, 232); color: #1b1f26; "
                           "border: 1px dashed #2e9b4f; border-radius: 2px; }")

    @staticmethod
    def style_for(event):
        """The style Ctrl+B, Ctrl+I or Ctrl+U stands for, or None."""
        return next((name for sequence, name in ((QKeySequence.StandardKey.Bold, "bold"),
                                                 (QKeySequence.StandardKey.Italic, "italic"),
                                                 (QKeySequence.StandardKey.Underline, "underline"))
                     if event.matches(sequence)), None)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and self.style_for(event):
            event.accept()  # while typing, Ctrl+I is Italic and not Import
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.finished.emit()
        elif name := self.style_for(event):
            self.style_key.emit(name)
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self.keeps_open(QApplication.focusWidget()):
            self.finished.emit()

    def keeps_open(self, widget):
        """Whether `widget` sets the style of the text, so that the box and its selected letters stay."""
        while widget is not None and widget not in self.style_controls:
            widget = widget.parentWidget()
        return widget is not None

    def letters(self):
        """The selected letters as (start, end), or None. Qt counts in UTF-16 units."""
        cursor, text = self.textCursor(), self.toPlainText()
        if not cursor.hasSelection():
            return None
        return tuple(from_utf16(text, at) for at in (cursor.selectionStart(), cursor.selectionEnd()))

    def caret(self):
        return from_utf16(self.toPlainText(), self.textCursor().position())

    def show_styles(self, spec):
        """Draw each letter in its style, without touching the text or its undo history."""
        with QSignalBlocker(self):
            self.highlighter.spec = spec
            self.highlighter.rehighlight()


class TextStyles(QSyntaxHighlighter):
    """The font, bold, italic and underline of each letter in the text box."""

    spec = None

    def highlightBlock(self, text):
        if self.spec is None:
            return
        value, block = self.spec.value, self.currentBlock().position()
        for start, end, (family, _, bold, italic, underline) in text_runs.sections(self.spec):
            first, last = (len(value[:at].encode("utf-16-le")) // 2 - block for at in (start, end))
            first, last = max(first, 0), min(last, len(text.encode("utf-16-le")) // 2)
            if first < last:
                shown = QTextCharFormat()
                shown.setFontFamilies([family])
                shown.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
                shown.setFontItalic(italic)
                shown.setFontUnderline(underline)
                self.setFormat(first, last - first, shown)


def from_utf16(text, position):
    return len(text.encode("utf-16-le")[:2 * position].decode("utf-16-le", "ignore"))


@lru_cache(maxsize=8)
def _trace_preview(sticker, area, threshold, high_pass, smoothing):
    """Studio paints what Trace will outline in yellow; cached per setting."""
    pixmap = QPixmap()
    pixmap.loadFromData(sticker_trace.preview_png(sticker, area, threshold, high_pass, smoothing), "PNG")
    return pixmap


@lru_cache(maxsize=8)
def _pattern_pixmap(encoded):
    return QPixmap.fromImage(QImage.fromData(base64.b64decode(encoded), "PNG"))


def fill_brush(shape):
    """The fill as it prints: a color, Studio's linear gradient (0° runs left
    to right), or a pattern tiled from the shape's top-left corner."""
    box = model.bounds((shape,))
    if shape.pattern:
        encoded, tile_mm = shape.pattern
        pixmap = _pattern_pixmap(encoded)
        brush = QBrush(pixmap)
        scale = tile_mm / pixmap.width()
        brush.setTransform(QTransform(scale, 0, 0, scale, box.x, box.y))
        return brush
    if shape.gradient:
        color, angle = shape.gradient
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        corners = [(x * cos + y * sin, (x, y)) for x in (box.x, box.x2) for y in (box.y, box.y2)]
        low, high = min(corners)[0], max(corners)[0]
        center_x, center_y = box.x + box.w / 2, box.y + box.h / 2
        offset = (high - low) / 2
        gradient = QLinearGradient(center_x - cos * offset, center_y - sin * offset,
                                   center_x + cos * offset, center_y + sin * offset)
        gradient.setColorAt(0, QColor(shape.fill))
        gradient.setColorAt(1, QColor(color))
        return QBrush(gradient)
    return QBrush(QColor(shape.fill))


@lru_cache(maxsize=8)
def _shadow_pixmap(png, color):
    """A placed image's coverage in one color: its shadow on the canvas."""
    image = QImage.fromData(png, "PNG").convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor(color))
    painter.end()
    return QPixmap.fromImage(image)


@lru_cache(maxsize=4)
def _sticker_pixmap(png):
    pixmap = QPixmap()
    pixmap.loadFromData(png, "PNG")
    return pixmap


class Canvas(SheetView):
    """The page and the tools that act on it, as Silhouette Studio's Design area."""

    def __init__(self, design):
        super().__init__()
        self.design = design
        self.cover = QRectF()   # the sheet of a view lying over this canvas: see set_cover
        self.setDragMode(self.DragMode.NoDrag)
        self.setViewportUpdateMode(self.ViewportUpdateMode.FullViewportUpdate)
        self.setAccessibleName("Design canvas")
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.start = self.edit = self.anchor = self.pan = None
        self.polygon = []
        self.freehand = []
        self.stroke = []
        self.knife = None
        self.measure = None
        self.marquee = None
        self.draft = None
        self.active = ()
        self.rotation = None
        self.scale_anchor = None
        self.angle = 0
        self.node_point = None      # the selected point in Point Edit
        self.node_selection = ()
        self.node_drag = None       # (base nodes, kind, index, side) while dragging a point or handle
        self.space = False
        self.dragging = False
        self.sampling = None        # "stroke" or "fill" while Pick from Canvas waits for a click
        self.rotation_center = None  # Studio's center of rotation (O), in page mm
        self.guide_drag = None       # (guide index or None for a new one, "h" or "v")
        self.guide_preview = None    # (orient, position) while a guide is dragged
        self.snap_guides = ((), ())  # (vertical, horizontal) smart-snap alignment segments
        self.last_selected = None
        self.trace_area = None       # (left, top, right, bottom) in 0..1 of the selected image
        self.tracing_area = False
        self.pointer = None          # last pointer position, for crosshairs
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.rotation_icon = icon_outline(TURN_RIGHT)

    # ---- painting -----------------------------------------------------------
    def px(self, pixels):
        """A length in scene millimeters that looks `pixels` wide on screen."""
        return pixels / max(0.02, self.transform().m11())

    def rotation_handle(self):
        return rotation_handle(self.design.project.shapes, self.design.selection(), self.transform().m11())

    def radius_handle(self):
        """Studio's red control point on a selected rounded rectangle."""
        return radius_handle(self.design.project.shapes, self.design.selection())

    def wrap_handle(self):
        """The handle that sets where a selected text's lines wrap."""
        return text_box.wrap_handle(self.design.project.shapes, self.design.selection(), self.transform().m11())

    def drawForeground(self, painter, area):
        super().drawForeground(painter, area)
        self.paint_guides(painter)
        tool = self.design.tool.currentData()
        if tool == "Point Edit":
            self.paint_nodes(painter)
        elif tool == "Select" and self.edit != "marquee":
            handle = self.rotation_handle()
            if handle is not None:
                scale = self.transform().m11()
                outline = (model.selection_color(self.design.project, self.design.selection())
                           or accent_color(self.palette()).name())
                painter.save()
                painter.setPen(pen(outline, 1.3 / scale, dashed=True))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect(handle.box))
                half = 3.5 / scale
                painter.setPen(pen(outline, 1.3 / scale))
                painter.setBrush(QColor("white"))
                for x, y in (*handle.corners(), *handle.sides()):
                    painter.drawRect(QRectF(x - half, y - half, 2 * half, 2 * half))
                self.paint_rotation(painter, self.rotation or handle, scale, outline)
                radius = self.radius_handle()
                if radius:
                    painter.setPen(pen("#be1e2d", 1.2 / scale))
                    painter.setBrush(QColor("#e0313f"))
                    painter.drawEllipse(QPointF(*radius), 3.2 / scale, 3.2 / scale)
                wrap = self.wrap_handle()
                if wrap:
                    if wrap.frame:
                        painter.setPen(pen(text_box.COLOR, 1.2 / scale, dashed=True))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawPolygon(QPolygonF([QPointF(*corner) for corner in wrap.frame]))
                    painter.setPen(pen("#ffffff", 1.2 / scale))
                    painter.setBrush(QColor(text_box.COLOR))
                    painter.drawEllipse(QPointF(*wrap.point), 5 / scale, 5 / scale)
                painter.restore()
        self.paint_hud(painter)

    def paint_snap_guides(self, painter):
        """Crisp alignment guide lines shown while smart snapping locks a move."""
        vertical, horizontal = self.snap_guides
        if not vertical and not horizontal:
            return
        scale = max(0.02, self.transform().m11())
        overshoot = 4.0 / scale
        painter.save()
        guide_pen = pen("#d63384", 1.15 / scale, dashed=True)
        guide_pen.setDashPattern([4.0, 2.5])
        painter.setPen(guide_pen)
        for x, y1, y2 in vertical:
            painter.drawLine(QPointF(x, y1 - overshoot), QPointF(x, y2 + overshoot))
        for y, x1, x2 in horizontal:
            painter.drawLine(QPointF(x1 - overshoot, y), QPointF(x2 + overshoot, y))
        painter.restore()

    def hud_text_and_anchor(self):
        """Return (label, scene_anchor) for the live drag HUD, or None when idle."""
        if not self.dragging or self.draft is None:
            return None
        unit = self.design.unit
        base = self.design.history.current.shapes
        if self.edit == "move" and self.active:
            dx = self.draft[self.active[0]].x - base[self.active[0]].x
            dy = self.draft[self.active[0]].y - base[self.active[0]].y
            text = canvas_hud.format_delta(dx, dy, unit)
            box = model.bounds(self.draft[i] for i in self.active)
            fallback = QPointF(box.x2, box.y)
        elif self.edit in ("scale", "stretch") and self.active:
            box = model.bounds(self.draft[i] for i in self.active)
            text = canvas_hud.format_size(box.w, box.h, unit)
            fallback = QPointF(box.x2, box.y)
        elif self.edit == "rotate":
            text = canvas_hud.format_angle(self.angle)
            fallback = QPointF(*self.rotation.center) if self.rotation else QPointF(0, 0)
        elif self.edit == "radius" and self.active:
            shape = self.draft[self.active[0]]
            text = canvas_hud.format_radius(shape.radius, unit)
            fallback = QPointF(shape.x + shape.radius, shape.y)
        elif self.edit == "wrap" and self.active:
            shape = self.draft[self.active[0]]
            text = canvas_hud.format_box_width(shape.text.wrap_mm, unit)
            fallback = QPointF(shape.x + shape.width, shape.y)
        elif self.edit == "draw" and len(self.draft) > len(base):
            box = model.bounds((self.draft[-1],))
            text = canvas_hud.format_size(box.w, box.h, unit)
            fallback = QPointF(box.x2, box.y)
        else:
            return None
        return text, (self.pointer if self.pointer is not None else fallback)

    def paint_hud(self, painter):
        """Draw the high-contrast rounded precision HUD pill during interactive drags."""
        hud = self.hud_text_and_anchor()
        if hud is None:
            return
        text, scene_anchor = hud
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = QFont(painter.font())
        font.setPointSizeF(max(9.0, font.pointSizeF() * 0.92))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        pad_x, pad_y = 9, 4
        pill_w = metrics.horizontalAdvance(text) + 2 * pad_x
        pill_h = metrics.height() + 2 * pad_y
        view = self.viewport().rect()
        anchor = self.mapFromScene(scene_anchor)
        band = self.RULER_BAND if self.design.rulers.isChecked() else 0
        px, py = canvas_hud.hud_position(anchor.x(), anchor.y(), pill_w, pill_h,
                                         view.width(), view.height(),
                                         inset_left=band, inset_top=band)
        dark = self.palette().window().color().lightnessF() <= 0.5
        bg = QColor(34, 40, 49, 240) if dark else QColor(28, 33, 40, 236)
        border = QColor(255, 255, 255, 78) if dark else QColor(255, 255, 255, 38)
        ink = QColor(245, 247, 250)
        pill = QRectF(px, py, pill_w, pill_h)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(pill, 6.0, 6.0)
        painter.setPen(ink)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def paint_guides(self, painter):
        """Center of rotation, crosshairs, smart-snap guides and edge rulers."""
        scale = self.transform().m11()
        self.paint_snap_guides(painter)
        if self.guide_preview is not None:
            orient, position = self.guide_preview
            project = self.design.project
            painter.save()
            dashed = pen("#4c64ad", 1.2 / scale)
            dashed.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(dashed)
            if orient == "h":
                painter.drawLine(QPointF(0, position), QPointF(project.width, position))
            else:
                painter.drawLine(QPointF(position, 0), QPointF(position, project.height))
            painter.restore()
        if self.rotation_center:
            x, y = self.rotation_center
            painter.save()
            painter.setPen(pen("#1f8a4c", 1.4 / scale))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(x, y), 5 / scale, 5 / scale)
            painter.drawLine(QPointF(x - 9 / scale, y), QPointF(x + 9 / scale, y))
            painter.drawLine(QPointF(x, y - 9 / scale), QPointF(x, y + 9 / scale))
            painter.restore()
        if self.design.crosshairs.isChecked() and self.pointer is not None:
            rect_ = self.sceneRect()
            painter.save()
            painter.setPen(pen(accent_color(self.palette()).name(), 1 / scale, dashed=True))
            painter.drawLine(QPointF(rect_.left(), self.pointer.y()), QPointF(rect_.right(), self.pointer.y()))
            painter.drawLine(QPointF(self.pointer.x(), rect_.top()), QPointF(self.pointer.x(), rect_.bottom()))
            painter.restore()
        if self.design.rulers.isChecked():
            self.paint_rulers(painter)

    RULER_BAND = 24

    def paint_rulers(self, painter, on=None):
        """Edge rulers in the project's selected measurement units (mm or in), painted on this
        canvas or on `on`, a view lying over it (Send's preview)."""
        on = on or self
        pointer = self.pointer if on is self else None
        painter.save()
        painter.resetTransform()
        view = on.viewport().rect()
        band = self.RULER_BAND
        window = on.palette().window().color()
        dark = window.lightnessF() <= 0.5
        background = window.lighter(108) if dark else window.lighter(103)
        page_band = window.lighter(124) if dark else window.darker(104)
        ink = on.palette().windowText().color()
        major_ink = QColor(ink)
        major_ink.setAlphaF(0.76)
        half_ink = QColor(ink)
        half_ink.setAlphaF(0.46)
        minor_ink = QColor(ink)
        minor_ink.setAlphaF(0.26)
        label_ink = QColor(ink)
        label_ink.setAlphaF(0.88)
        hairline = QColor(ink)
        hairline.setAlphaF(0.22)

        painter.fillRect(0, 0, view.width(), band, background)
        painter.fillRect(0, 0, band, view.height(), background)

        # Highlight the physical page span along both rulers so (0, 0) reads immediately.
        project = self.design.project
        px0 = max(band, round(on.mapFromScene(QPointF(0, 0)).x()))
        px1 = min(view.width(), round(on.mapFromScene(QPointF(project.width, 0)).x()))
        if px1 > px0:
            painter.fillRect(px0, 0, px1 - px0, band, page_band)
        py0 = max(band, round(on.mapFromScene(QPointF(0, 0)).y()))
        py1 = min(view.height(), round(on.mapFromScene(QPointF(0, project.height)).y()))
        if py1 > py0:
            painter.fillRect(0, py0, band, py1 - py0, page_band)

        scale = on.transform().m11()
        unit = self.design.unit
        unit_mm, step, label_every = ruler_scale(unit, scale)
        left = on.mapToScene(band, 0).x() / unit_mm
        top = on.mapToScene(0, band).y() / unit_mm
        right = on.mapToScene(view.width(), view.height()).x() / unit_mm
        bottom = on.mapToScene(view.width(), view.height()).y() / unit_mm

        font = painter.font()
        font.setPointSizeF(max(8.0, font.pointSizeF() * 0.82))
        painter.setFont(font)

        start_x = int(math.floor(left / step))
        end_x = int(math.ceil(right / step))
        ratio = max(1, round(label_every / step))
        for idx in range(start_x, end_x + 1):
            value = idx * step
            x = round(on.mapFromScene(QPointF(value * unit_mm, 0)).x())
            if x < band:
                continue
            major = idx % ratio == 0
            half = ratio % 2 == 0 and idx % (ratio // 2) == 0
            painter.setPen(major_ink if major else half_ink if half else minor_ink)
            painter.drawLine(x, band, x, band - (10 if major else 6 if half else 3))
            if major:
                painter.setPen(label_ink)
                painter.drawText(x + 3, 12, f"{value:g}")

        start_y = int(math.floor(top / step))
        end_y = int(math.ceil(bottom / step))
        for idx in range(start_y, end_y + 1):
            value = idx * step
            y = round(on.mapFromScene(QPointF(0, value * unit_mm)).y())
            if y < band:
                continue
            major = idx % ratio == 0
            half = ratio % 2 == 0 and idx % (ratio // 2) == 0
            painter.setPen(major_ink if major else half_ink if half else minor_ink)
            painter.drawLine(band, y, band - (10 if major else 6 if half else 3), y)
            if major:
                painter.save()
                painter.setPen(label_ink)
                painter.translate(12, y - 3)
                painter.rotate(-90)
                painter.drawText(0, 0, f"{value:g}")
                painter.restore()

        if pointer is not None:
            painter.setPen(accent_color(on.palette()))
            at = on.mapFromScene(pointer)
            if at.x() >= band:
                painter.drawLine(round(at.x()), 0, round(at.x()), band)
            if at.y() >= band:
                painter.drawLine(0, round(at.y()), band, round(at.y()))

        painter.fillRect(0, 0, band, band, background)
        painter.setPen(label_ink)
        painter.drawText(QRect(0, 0, band, band), Qt.AlignmentFlag.AlignCenter, unit)
        painter.setPen(hairline)
        painter.drawLine(0, band, view.width(), band)
        painter.drawLine(band, 0, band, view.height())
        painter.restore()

    def paint_rotation(self, painter, handle, scale, outline):
        edge, grip = (QPointF(*point) for point in handle.positions(self.angle))
        center = QPointF(*handle.center)
        painter.setPen(pen(outline, 1.5 / scale))
        painter.drawLine(edge, grip)
        for dx, dy in ((4 / scale, 0), (0, 4 / scale)):
            delta = QPointF(dx, dy)
            painter.drawLine(center - delta, center + delta)
        painter.setBrush(QColor("white"))
        painter.drawEllipse(grip, 10 / scale, 10 / scale)
        painter.save()
        painter.translate(grip)
        painter.scale(0.75 / scale, 0.75 / scale)
        painter.translate(-12, -12)
        painter.setPen(pen(outline, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.rotation_icon)
        painter.restore()

    def edited_nodes(self):
        """(index, nodes) of the shape in Point Edit, or None."""
        selection = self.design.selection()
        if len(selection) != 1:
            return None
        shape = self.design.project.shapes[selection[0]]
        if not path_edit.editable(shape):
            return None
        return selection[0], path_edit.nodes(shape)

    def paint_nodes(self, painter):
        """Studio's Point Editing view: gray points, the chosen one white, its
        segment in bold red, and blue handles on curved segments."""
        found = self.edited_nodes()
        if not found:
            return
        _, nodes = found
        scale = self.transform().m11()
        painter.save()
        chosen = self.node_point if self.node_point is not None and self.node_point < len(nodes.points) else None
        if chosen is not None and chosen in nodes.segments():
            a, c1, c2, b = nodes.curve(chosen)
            outline = QPainterPath(QPointF(*a))
            outline.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*b))
            painter.setPen(pen("#d0202e", 2.4 / scale))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(outline)
        accent = accent_color(self.palette()).name()
        for i in path_edit.adjacent_points(nodes, chosen):
            if not nodes.handles or not nodes.handles[i]:
                continue
            p = nodes.points[i]
            for q in nodes.handles[i][:2]:
                if q != p:
                    painter.setPen(pen(accent, 1 / scale))
                    painter.drawLine(QPointF(*p), QPointF(*q))
                    painter.setBrush(QColor(accent))
                    painter.drawEllipse(QPointF(*q), 3 / scale, 3 / scale)
        half = 3.2 / scale
        for i, (x, y) in enumerate(nodes.points):
            painter.setPen(pen("#2a2f36", 1 / scale))
            painter.setBrush(QColor("white" if i == chosen else "#5b636c"))
            painter.drawRect(QRectF(x - half, y - half, 2 * half, 2 * half))
        painter.restore()

    def drawBackground(self, painter, exposed):
        # The pasteboard follows the theme; the page, design and cut lines do not.
        dark = self.palette().window().color().lightnessF() <= 0.5
        painter.fillRect(exposed, QColor(appearance.canvas_colors(dark)["pasteboard"]))

    def _fit_target(self, target: QRectF, *, mark_fitted=False):
        if target.isEmpty():
            return
        view = self.viewport().rect()
        band = self.RULER_BAND if self.design.rulers.isChecked() else 0
        avail_w = max(40, view.width() - band)
        avail_h = max(40, view.height() - band)
        if band and avail_w > 0 and avail_h > 0:
            # Expand the fit rectangle toward top-left so the content centers
            # cleanly inside the open area beside the horizontal and vertical rulers.
            extra_left = target.width() * (band / avail_w)
            extra_top = target.height() * (band / avail_h)
            target = target.adjusted(-extra_left, -extra_top, 0, 0)
        self.setSceneRect(self.scroll_bounds())     # look_at may have widened it
        self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        scale = self.transform().m11()
        if mark_fitted:
            self.fitted = True
            self.fit_scale = max(0.01, scale)
        else:
            self.fitted = False
        self.zoom_changed.emit(self.actual_percent())

    def fit(self):
        if not self.page_bounds.isEmpty():
            self._fit_target(self.page_bounds, mark_fitted=True)

    def look_at(self, point):
        """Center the view on a point, scrolling past the sheet's edge where that takes it."""
        view = self.mapToScene(self.viewport().rect()).boundingRect()
        view.moveCenter(point)
        room = 2 / self.transform().m11()       # two pixels to scroll in, for the last step below
        self.setSceneRect(self.scroll_bounds().united(view.adjusted(-room, -room, room, room)))
        self.centerOn(point)
        # centerOn drops the fraction of a pixel, which added up over design tab switches.
        off = self.viewportTransform().map(point) - QRectF(self.viewport().rect()).center()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + round(off.x()))
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + round(off.y()))

    def center_page(self):
        """Keep the zoom; bring the page to the middle of the area beside the rulers."""
        project = self.design.project
        band = self.RULER_BAND if self.design.rulers.isChecked() else 0
        offset = band / 2 / self.transform().m11()
        self.look_at(QPointF(project.width / 2 - offset, project.height / 2 - offset))
        self.fitted = False

    def fit_rect(self, target):
        """Fit a rectangle of the page's millimeters in the view."""
        self._fit_target(QRectF(target), mark_fitted=False)

    def set_cover(self, sheet):
        """The sheet a view lying over this canvas shows (Send's preview). Where it is larger than
        the design's page and mat, the view scrolls over all of it, so its far edge can be reached.
        A sheet inside them, as the design's own is, changes nothing."""
        if sheet != self.cover:
            self.cover = QRectF(sheet)
            self.setSceneRect(self.scroll_bounds())

    def scroll_bounds(self):
        bounds = super().scroll_bounds()
        if self.cover.isEmpty():
            return bounds
        return bounds.united(self.cover.adjusted(-12, -16, 12, 12))   # the page's own margins, as redraw gives them

    def fit_page(self):
        project = self.design.project
        page = QRectF(0, 0, project.width, project.height)
        pad = max(6.0, min(page.width(), page.height()) * 0.05)
        self._fit_target(page.adjusted(-pad, -pad, pad, pad), mark_fitted=False)

    def fit_mat(self):
        mat = self.design.mat_bounds()
        if mat is None:
            self.fit_page()
            return
        self._fit_target(mat.adjusted(-12, -16, 12, 12), mark_fitted=False)

    def fit_selection(self):
        shapes = [self.design.project.shapes[i] for i in self.design.selection()]
        if not shapes:
            return
        box = rect(model.bounds(shapes))
        margin = max(4.0, box.width() * 0.08, box.height() * 0.08)
        self._fit_target(box.adjusted(-margin, -margin, margin, margin), mark_fitted=False)

    def draw_sheet(self, scene, page):
        """The blank page, on the cutting mat when the mat is shown. Send's preview draws its sheet
        with this too, so what lies under a cut preview is what lies under the design. Returns
        whether the mat, which carries the feed arrow, was drawn."""
        editor = self.design
        mat = editor.mat_bounds()
        mat_visible = editor.show_mat.isChecked() and mat is not None
        colors = appearance.canvas_colors(self.palette().window().color().lightnessF() <= 0.5)
        if mat_visible:
            # The mat as the Craft apps draw it: a rounded light-gray board, its feed arrow in the top rim.
            board = QPainterPath()
            radius = appearance.METRICS["mat_radius"]
            board.addRoundedRect(mat.adjusted(-8, -13, 8, 8), radius, radius)
            scene.addPath(board, QPen(Qt.PenStyle.NoPen), QBrush(QColor(colors["mat"])))
            scene.addRect(mat, pen(colors["mat_edge"]))
            if editor.show_mat_grid.isChecked():
                self.grid(scene, mat, 25.4, colors["mat_grid"])
            draw_feed_arrow(scene, mat.width(), "#535e68")
        draw_paper(scene, page, shadow=not mat_visible, border=colors["page_border"],
                   reveal=editor.reveal_mat.value() if mat_visible and hasattr(editor, "reveal_mat") else 0)
        return mat_visible

    def redraw(self):
        editor, scene = self.design, self.scene()
        project = editor.project
        page = QRectF(0, 0, project.width, project.height)
        mat = editor.mat_bounds()
        mat_visible = editor.show_mat.isChecked() and mat is not None
        sizes = page.united(mat) if mat_visible else page
        bounds = sizes.adjusted(-11, -15, 11, 11)
        refit = self.set_page_bounds(bounds)
        scene.clear()
        self.draw_sheet(scene, page)
        if editor.print_border.isChecked():
            margin = editor.print_margin.value()
            print_area = page.adjusted(margin, margin, -margin, -margin)
            if not print_area.isEmpty():
                scene.addRect(print_area, pen("#4273a1", dashed=True))
        if editor.show_grid.isChecked():
            self.page_grid(scene, page)
        if editor.show_guides.isChecked() and project.guides:
            draw_guides(scene, page, project.guides)
        marks = project.registration.on_page(project.width, project.height) if project.registration else None
        if marks:
            draw_marks(scene, marks)
        if editor.cut_border.isChecked():
            width = min(project.width, editor.device.width_mm, mat.width() if mat else project.width)
            height = min(project.height, editor.device.length_mm, mat.height() if mat else project.height)
            border = QRectF(0, 0, width, height)
            if marks:
                border = border.intersected(QRectF(*marks.origin_mm, marks.reg_width_mm, marks.reg_length_mm))
            if not border.isEmpty():
                scene.addRect(border, pen("#be404a"))
        selection = [] if self.edit == "draw" else list(editor.selection())
        point_edit = editor.tool.currentData() == "Point Edit"
        colors = model.object_colors(project) if selection else ()
        for index, shape in enumerate(project.shapes):
            if not model.shown(project, shape):
                continue
            if shape.shadow:
                self.draw_shadow(scene, shape)
            if shape.sticker:
                pixmap = _sticker_pixmap(shape.sticker.png_bytes())
                (x, y), (rx, ry), _, (bx, by) = shape.frame().points
                item = scene.addPixmap(pixmap)
                item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                item.setTransform(QTransform((rx - x) / pixmap.width(), (ry - y) / pixmap.width(),
                                             (bx - x) / pixmap.height(), (by - y) / pixmap.height(), x, y))
                if index in selection:
                    draw_path(scene, shape.frame(), pen(colors[index], dashed=True))
                    if self.trace_preview_wanted(selection):
                        try:
                            overlay = _trace_preview(shape.sticker, self.trace_area, editor.trace_threshold.value(),
                                                     editor.trace_high_pass.isChecked(),
                                                     editor.trace_smoothing.value())
                        except ValueError:
                            overlay = None
                        if overlay is not None:
                            tint = scene.addPixmap(overlay)
                            tint.setTransform(QTransform((rx - x) / overlay.width(), (ry - y) / overlay.width(),
                                                         (bx - x) / overlay.height(), (by - y) / overlay.height(),
                                                         x, y))
            selected = index in selection and not (point_edit and path_edit.editable(shape))
            color = (colors[index] if selected
                     else sticker_print.line_color(shape) if sticker_print.prints_line(shape)
                     else shape.stroke or {1: "#b2323a", 2: "#244b9a"}.get(shape.holder, "#313945"))
            fill = fill_brush(shape) if shape.closed and (shape.fill or shape.pattern) else Qt.BrushStyle.NoBrush
            line = shape_pen(shape, color, dashed=shape.action == "Score" and not sticker_print.prints_line(shape))
            if shape.sketch or shape.edge:
                try:
                    sketched = model.sketch_lines(shape, wait=self.edit is None)
                except ValueError:      # too dense: Send says so
                    sketched = ()
                if fill != Qt.BrushStyle.NoBrush:
                    draw_contours(scene, shape.paths(), QPen(Qt.PenStyle.NoPen), fill)
                    fill = Qt.BrushStyle.NoBrush
                draw_contours(scene, sketched or (), line)
                if shape.edge and sketched and not model.outline_cut(shape):
                    continue        # the edge stands in for it, selected or not
                if not model.outline_cut(shape) and not selected:
                    draw_contours(scene, shape.paths(), pen(UNSENT_OUTLINE_COLOR, dashed=True))
                    continue
            if perforation.pattern(shape.line_style):
                # Draw the dashes that are cut, not a screen dash pattern.
                if fill != Qt.BrushStyle.NoBrush:
                    draw_contours(scene, shape.paths(), QPen(Qt.PenStyle.NoPen), fill)
                draw_contours(scene, model.drawn_paths(shape), shape_pen(shape, color))
            else:
                draw_contours(scene, shape.paths(), line, fill)
        for shape in editor.preview():
            draw_contours(scene, model.preview_paths(shape), pen(PREVIEW_COLOR, self.px(1.5), dashed=True))
        if self.polygon:
            tool = editor.tool.currentData()
            preview = (self.preview_nodes() if tool == "Curve" else
                       path_edit.Nodes(tuple(self.polygon), (), False))
            if len(preview.points) >= 2:
                draw_path(scene, path_edit.to_shape(preview, model.Shape("Path")).path(), pen("#2264aa", dashed=True))
            dot = min(2.5, self.px(4))
            for x, y in self.polygon:
                scene.addEllipse(x - dot / 2, y - dot / 2, dot, dot, pen("#2264aa"), QBrush(Qt.GlobalColor.white))
        if self.knife:
            (x1, y1), (x2, y2) = self.knife
            scene.addLine(x1, y1, x2, y2, pen("#d0202e", self.px(1.6), dashed=True))
        if len(self.stroke) > 1:
            size = editor.eraser_size.value()
            brush = pen("#d0202e", size)
            brush.setCapStyle(Qt.PenCapStyle.RoundCap)
            brush.setColor(QColor(208, 32, 46, 70))
            outline = QPainterPath(QPointF(*self.stroke[0]))
            for point in self.stroke[1:]:
                outline.lineTo(QPointF(*point))
            scene.addPath(outline, brush)
        if self.measure:
            (x1, y1), (x2, y2) = self.measure
            line = pen("#c2410c", self.px(1.6))
            scene.addLine(x1, y1, x2, y2, line)
            tick = self.px(3)
            for x, y in self.measure:
                scene.addEllipse(x - tick / 2, y - tick / 2, tick, tick, line, QBrush(Qt.GlobalColor.white))
        if self.marquee:
            scene.addRect(self.marquee, pen("#3c70c5", dashed=True), QBrush(QColor(70, 140, 225, 45)))
        if refit:
            self.fit()

    def trace_preview_wanted(self, selection):
        editor = self.design
        return (len(selection) == 1 and hasattr(editor, "trace_preview") and editor.trace_preview.isChecked()
                and "trace" in editor.dock.shown() and editor.dock.panels["trace"].body.isVisible())

    def preview_nodes(self):
        return path_edit.from_clicks(self.polygon, closed=False)

    @staticmethod
    def grid(scene, box, spacing, color):
        brush = pen(color)
        for tick in range(1, int(box.width() / spacing) + 1):
            x = tick * spacing
            scene.addLine(x, 0, x, box.height(), brush)
        for tick in range(1, int(box.height() / spacing) + 1):
            y = tick * spacing
            scene.addLine(0, y, box.width(), y, brush)

    def draw_shadow(self, scene, shape):
        """Studio's Shadow, as it prints: the object's coverage, offset, in
        the shadow color and opacity. Only printed objects cast one."""
        dx, dy, color, opacity = shape.shadow
        if shape.sticker:
            pixmap = _shadow_pixmap(shape.sticker.png_bytes(), color)
            (x, y), (rx, ry), _, (bx, by) = shape.frame().points
            item = scene.addPixmap(pixmap)
            item.setTransform(QTransform((rx - x) / pixmap.width(), (ry - y) / pixmap.width(),
                                         (bx - x) / pixmap.height(), (by - y) / pixmap.height(), x + dx, y + dy))
        elif sticker_print.prints_fill(shape):
            outline = QPainterPath()
            outline.setFillRule(Qt.FillRule.OddEvenFill)
            for path in shape.paths():
                outline.moveTo(path.points[0][0] + dx, path.points[0][1] + dy)
                for px, py in path.points[1:]:
                    outline.lineTo(px + dx, py + dy)
                outline.closeSubpath()
            item = scene.addPath(outline, QPen(Qt.PenStyle.NoPen), QBrush(QColor(color)))
        else:
            return
        item.setOpacity(opacity / 100)

    def page_grid(self, scene, page):
        """Studio's grid: spacing, divisions, square or isometric, in a chosen color."""
        editor = self.design
        spacing, divisions = editor.spacing.value(), editor.grid_divisions.value()
        major = QColor(editor.grid_color.color or "#dce1e5")
        minor = QColor(major)
        minor.setAlpha(90)
        for (x1, y1), (x2, y2), is_major in grid_lines(page.width(), page.height(), spacing, divisions,
                                                         editor.grid_style.currentData()):
            scene.addLine(x1, y1, x2, y2, pen(major if is_major else minor))

    # ---- pointer helpers ------------------------------------------------------
    def point(self, point):
        x, y = point.x(), point.y()
        if self.design.snap.isChecked():
            step = self.design.spacing.value()
            x, y = round(x / step) * step, round(y / step) * step
        return round(x, 4), round(y, 4)

    def shape_at(self, position, *, group=True):
        shapes = self.design.project.shapes
        tolerance = self.px(5)
        for index in range(len(shapes) - 1, -1, -1):
            shape = shapes[index]
            if model.shown(self.design.project, shape) and model.hit(shape, (position.x(), position.y()), tolerance):
                return index
        return None

    def select_at(self, position, shift=False, group=True):
        shapes = self.design.project.shapes
        index = self.shape_at(position)
        if index is not None:
            self.last_selected = index
        if index is not None and (group or path_edit.editable(shapes[index])):
            members = set(model.group_members(shapes, index)) if group else {index}
            selected = set(self.design.selection())
            if shift:
                self.design.select(selected - members if members <= selected else selected | members)
            elif not members <= selected or not group:
                self.design.select(members)
            return True
        if not shift:
            self.design.select(())
        return False

    @staticmethod
    def constrain(start, end):
        """Shift: the nearest 45° direction from `start`."""
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
        return round(start[0] + length * math.cos(angle), 4), round(start[1] + length * math.sin(angle), 4)

    # ---- mouse --------------------------------------------------------------
    def set_rotation_center(self, on):
        if on:
            selection = self.design.selection()
            if selection:
                box = model.bounds(self.design.project.shapes[i] for i in selection)
                self.rotation_center = (box.x + box.w / 2, box.y + box.h / 2)
            else:
                project = self.design.project
                self.rotation_center = (project.width / 2, project.height / 2)
        else:
            self.rotation_center = None
        self.viewport().update()

    def begin_trace_area(self):
        self.tracing_area = True
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.design.message("Drag over the part of the image to trace.")

    def sample_color(self, channel):
        self.sampling = channel
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.design.message("Click an object to sample its color.")

    def mousePressEvent(self, event):
        editor = self.design
        tool = editor.tool.currentData()
        if (editor.rulers.isChecked() and event.button() == Qt.MouseButton.LeftButton
                and event.position().x() <= self.RULER_BAND and event.position().y() <= self.RULER_BAND):
            editor.set_unit("in" if editor.unit == "mm" else "mm")
            event.accept()
            return
        if qt_rhinestone.pressed(editor, event):
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.begin_guide(event.position()):
            event.accept()
            return
        if self.tracing_area and event.button() == Qt.MouseButton.LeftButton:
            self.start = self.mapToScene(event.position().toPoint())
            self.anchor = event.position().toPoint()
            self.edit = "trace-area"
            event.accept()
            return
        if self.sampling and event.button() == Qt.MouseButton.LeftButton:
            channel, self.sampling = self.sampling, None
            editor.change_cursor()
            index = self.shape_at(self.mapToScene(event.position().toPoint()))
            if index is None:
                editor.message("No object at that point; color was not changed.")
            else:
                source = editor.project.shapes[index]
                if callable(channel):
                    picked = source.fill or source.stroke
                    if picked:
                        channel(picked)
                    else:
                        editor.message("Selected object has no color; color was not changed.")
                else:
                    editor.change_selected(**{channel: getattr(source, channel)})
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and (self.space or tool == "Hand")):
            self.pan = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        self.start = self.mapToScene(event.position().toPoint())
        self.anchor = event.position().toPoint()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if tool in CLICK_PATH_TOOLS:
            point = self.point(self.start)
            if shift and self.polygon and tool == "Polygon":
                point = self.constrain(self.polygon[-1], point)
            if len(self.polygon) >= 3 and dist(point, self.polygon[0]) <= self.px(6):
                self.finish_polygon(closed=True)
            elif not self.polygon or self.polygon[-1] != point:
                self.polygon.append(point)
            self.start = None
            self.redraw()
        elif tool == "Point Edit":
            self.begin_node_edit()
        elif tool == "Select":
            self.begin_selection(shift)
        elif tool == "Type":
            point, self.start = self.start, None
            editor.type_at(point)
        elif tool == "Measure":
            self.edit = "measure"
            self.measure = None
        elif tool == "Eyedropper":
            index = self.shape_at(self.start)
            self.start = None
            editor.transfer_properties(index)
        elif tool == "Zoom":
            self.start = None
            target = self.mapToScene(event.position().toPoint())
            self.zoom_by(0.8 if alt else 1.25)
            self.centerOn(target)
        elif tool == "Knife":
            self.edit = "knife"
            self.knife = None
        elif tool == "Eraser":
            self.edit = "erase"
            self.stroke = [(self.start.x(), self.start.y())]
        else:
            self.edit = "draw"
            self.freehand = [self.point(self.start)]
        event.accept()

    def begin_selection(self, shift):
        """Studio's selection box: the round grip rotates, a corner scales
        proportionally, a side stretches, the red point sets corner radius,
        and inside moves."""
        point = (self.start.x(), self.start.y())
        handle = None if shift else self.rotation_handle()
        radius = None if shift else self.radius_handle()
        wrap = None if shift else self.wrap_handle()
        scale_anchor = handle.opposite_corner(point) if handle else None
        side = handle.side_at(point) if handle else None
        if self.rotation_center and math.dist(self.rotation_center, point) <= self.px(7):
            self.edit = "center"
        elif radius and math.dist(radius, point) <= self.px(6):
            self.edit = "radius"
        elif wrap and math.dist(wrap.point, point) <= self.px(8):
            self.edit = "wrap"
        elif handle and handle.hit(point):
            self.edit, self.rotation = "rotate", handle
        elif scale_anchor is not None:
            self.edit, self.scale_anchor = "scale", scale_anchor
        elif side is not None:
            self.edit, self.scale_anchor = "stretch", side
        elif not self.select_at(self.start, shift):
            self.edit = "marquee"
        else:
            self.edit = "move"
        self.active = self.design.selection()
        if self.edit in ("rotate", "scale", "stretch", "radius", "wrap", "move") and model.has_locked(
                self.design.project.shapes, self.active, self.design.project.layers):
            self.edit = self.rotation = self.scale_anchor = None
            self.design.message(model.LOCKED_MESSAGE, level="warning")
            return
        if self.edit in ("rotate", "scale", "stretch", "radius", "wrap", "center"):
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def begin_node_edit(self):
        """Studio's Point Editing: grab a point or a handle, click the outline
        to add a point, or click another shape to edit that one."""
        editor = self.design
        position = (self.start.x(), self.start.y())
        found = self.edited_nodes()
        if found:
            index, nodes = found
            if model.locked(editor.project, editor.project.shapes[index]):
                editor.message(model.LOCKED_MESSAGE, level="warning")
                self.start = None
                return
            distance, kind, i, side = path_edit.nearest_node(nodes, position)
            if distance <= self.px(7):
                self.node_point = i
                self.node_drag = (nodes, kind, i, side)
                self.edit = "node"
                self.active = (index,)
                self.redraw()
                editor.refresh_tool_hint()
                return
            try:
                added, i = path_edit.insert_point(nodes, position, self.px(5))
            except ValueError:
                pass
            else:
                editor.commit_shapes(self.replaced(index, path_edit.to_shape(added, editor.project.shapes[index])),
                                     (index,))
                self.node_point = i
                self.node_drag = (added, "point", i, None)
                self.edit = "node"
                self.active = (index,)
                return
        self.node_point = None
        self.select_at(self.start, group=False)
        self.start = None

    def replaced(self, index, shape, shapes=None):
        shapes = self.design.project.shapes if shapes is None else shapes
        return shapes[:index] + (shape,) + shapes[index + 1:]

    def begin_guide(self, position):
        """Studio's guides: press in a ruler and drag one out, or grab one
        on the page where no object is under the pointer."""
        editor = self.design
        band = self.RULER_BAND if editor.rulers.isChecked() else 0
        if band and (position.y() <= band) != (position.x() <= band):
            self.guide_drag = (None, "h" if position.y() <= band else "v")
            return True
        if editor.tool.currentData() != "Select" or not editor.show_guides.isChecked():
            return False
        point = self.mapToScene(position.toPoint())
        index = guide_at(editor.project.guides, (point.x(), point.y()), self.px(4))
        if index is None or self.shape_at(point) is not None:
            return False
        self.guide_drag = (index, editor.project.guides[index][0])
        return True

    def guide_position(self, position, orient):
        point = self.mapToScene(position.toPoint())
        return point.y() if orient == "h" else point.x()

    def mouseMoveEvent(self, event):
        self.pointer = self.mapToScene(event.position().toPoint())
        if self.design.crosshairs.isChecked() or self.design.rulers.isChecked():
            self.viewport().update()
        if self.guide_drag is not None:
            orient = self.guide_drag[1]
            self.guide_preview = (orient, self.guide_position(event.position(), orient))
            self.viewport().update()
            return
        if self.pan is not None:
            delta = event.position() - self.pan
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(delta.y()))
            self.pan = event.position()
            return
        if self.start is not None:
            self.update_from_pointer(event)

    def update_from_pointer(self, event):
        position = event.position().toPoint()
        # The 2-pixel threshold only decides when a drag begins; after that
        # every movement counts, including a return to the starting point.
        if self.dragging or (self.anchor - position).manhattanLength() >= 2 or (
                self.edit in ("rotate", "scale", "stretch") and self.draft is not None):
            self.dragging = True
            modifiers = event.modifiers()
            self.update_drag(self.mapToScene(position), snap=bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
                             alt=bool(modifiers & Qt.KeyboardModifier.AltModifier))

    def update_drag(self, point, *, snap=False, alt=False):
        base = self.design.history.current.shapes
        delta = point - self.start
        self.snap_guides = ((), ())
        if self.edit == "center":
            self.rotation_center = self.point(point)
            self.viewport().update()
            return
        if self.edit == "trace-area":
            self.marquee = QRectF(self.start, point).normalized()
            self.redraw()
            return
        if self.edit == "rotate" and self.rotation:
            center = self.rotation_center or self.rotation.center
            if self.rotation_center:
                angle = design_tools.turn_angle(center, (self.start.x(), self.start.y()), (point.x(), point.y()),
                                                snap=snap)
            else:
                angle = self.rotation.angle((self.start.x(), self.start.y()), (point.x(), point.y()), snap=snap)
            if angle is not None:
                try:
                    self.draft = model.rotate_selection(base, self.active, angle, center=center)
                except ValueError:
                    self.draft, self.angle = None, 0
                else:
                    self.angle = angle
        elif self.edit == "scale":
            factor = scale_from_corner((self.start.x(), self.start.y()), (point.x(), point.y()), self.scale_anchor)
            try:
                self.draft = model.scale_selection(base, self.active, self.scale_anchor, factor)
            except ValueError:
                self.draft = None
        elif self.edit == "stretch":
            anchor, axis = self.scale_anchor
            factor = stretch_factor((self.start.x(), self.start.y()), (point.x(), point.y()), anchor, axis)
            try:
                self.draft = path_edit.stretch_selection(base, self.active, anchor, axis, factor)
            except ValueError:
                self.draft = None
        elif self.edit == "radius":
            index = self.active[0]
            shape = base[index]
            self.draft = self.replaced(index, replace(shape, radius=radius_at(shape, (point.x(), point.y()))), base)
        elif self.edit == "wrap":
            index = self.active[0]
            try:
                wrapped = text_box.dragged(base[index], (self.start.x(), self.start.y()), (point.x(), point.y()))
            except ValueError:
                self.draft = None
            else:
                self.draft = self.replaced(index, wrapped, base)
        elif self.edit == "move" and self.active:
            anchor = base[self.active[0]]
            x, y = self.point(QPointF(anchor.x + delta.x(), anchor.y + delta.y()))
            dx, dy = x - anchor.x, y - anchor.y
            if self.design.smart_snap.isChecked():
                project = self.design.project
                hidden = model.hidden_layers(project)
                moving = model.bounds(base[i] for i in self.active)
                shifted = geometry.Rect(moving.x + dx, moving.y + dy, moving.w, moving.h)
                others = [model.bounds((shape,)) for i, shape in enumerate(base)
                          if shape.visible and shape.layer.strip() not in hidden and i not in self.active]
                snapped = canvas_hud.smart_snap_guides(
                    shifted, others, self.px(6),
                    page_size=(project.width, project.height),
                    guides=project.guides if self.design.show_guides.isChecked() else (),
                )
                dx += snapped.dx
                dy += snapped.dy
                self.snap_guides = (snapped.vertical, snapped.horizontal)
            self.draft = model.move(base, self.active, dx, dy)
        elif self.edit == "marquee":
            self.marquee = QRectF(self.start, point).normalized()
        elif self.edit == "measure":
            self.measure = ((self.start.x(), self.start.y()), (point.x(), point.y()))
            self.design.measured()
        elif self.edit == "knife":
            end = (point.x(), point.y())
            start = (self.start.x(), self.start.y())
            self.knife = (start, self.constrain(start, end) if snap else end)
        elif self.edit == "erase":
            self.stroke.append((point.x(), point.y()))
        elif self.edit == "node":
            nodes, kind, i, side = self.node_drag
            target = self.point(point)
            moved = (path_edit.move_point(nodes, i, target) if kind == "point"
                     else path_edit.move_handle(nodes, i, side, target))
            index = self.active[0]
            try:
                self.draft = self.replaced(index, path_edit.to_shape(moved, base[index]), base)
            except ValueError:
                self.draft = None
        elif self.edit == "draw":
            try:
                shape = self.shape_between(self.point(self.start), self.point(point), shift=snap, alt=alt)
            except ValueError:
                shape = None
            self.draft = base + (self.design.styled(shape),) if shape else None
        self.redraw()

    def shape_between(self, start, end, *, shift=False, alt=False, final=False):
        tool = self.design.tool.currentData()
        if tool in ("Freehand", "Smooth Freehand"):
            if end != self.freehand[-1]:
                self.freehand.append(end)
            if len(self.freehand) < 2:
                return None
            points = tuple(self.freehand)
            closed = final and len(points) > 3 and dist(points[0], points[-1]) <= self.px(8)
            if closed:
                points = points[:-1]
            if tool == "Smooth Freehand":
                return path_edit.smooth_freehand(self.freehand, max(0.02, self.transform().m11()), final=final)
            nodes = path_edit.Nodes(points, (), closed and len(set(points)) >= 3)
            return path_edit.to_shape(nodes, model.Shape("Path"))
        if tool == "Line" and shift:
            end = self.constrain(start, end)
        dx, dy = end[0] - start[0], end[1] - start[1]
        if tool in ("Rectangle", "Rounded rectangle", "Ellipse") and shift:
            side = max(abs(dx), abs(dy))
            dx, dy = math.copysign(side, dx or 1), math.copysign(side, dy or 1)
        if max(map(abs, (*start, *end, dx, dy))) > model.SHAPE_LIMIT:
            return None
        if tool == "Line":
            return model.Shape(tool, *start, dx, dy) if dx or dy else None
        if tool == "Arc":
            if min(abs(dx), abs(dy)) < 0.1:
                return None
            return path_edit.to_shape(path_edit.arc(start, (start[0] + dx, start[1] + dy)), model.Shape("Path"))
        if tool == "Regular Polygon":
            return path_edit.draw_regular_polygon(start, end, self.design.sides.value(), shift=shift, alt=alt)
        if alt:
            left, top, width, height = start[0] - abs(dx), start[1] - abs(dy), 2 * abs(dx), 2 * abs(dy)
        else:
            left, top, width, height = min(start[0], start[0] + dx), min(start[1], start[1] + dy), abs(dx), abs(dy)
        if min(width, height) < 0.1:
            return None
        return model.Shape(tool, left, top, width, height)

    @staticmethod
    def dropped_paths(event):
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else ()
        return [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]

    def dragEnterEvent(self, event):
        if self.dropped_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.dropped_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self.dropped_paths(event)
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        # Finish the drop before a dialog (a page choice, Save Design?) can open.
        QTimer.singleShot(0, self, lambda: self.design.open_dropped(paths))

    def mouseReleaseEvent(self, event):
        if self.guide_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            (index, orient), self.guide_drag, self.guide_preview = self.guide_drag, None, None
            editor = self.design
            band = self.RULER_BAND if editor.rulers.isChecked() else 0
            on_ruler = band and (event.position().y() <= band if orient == "h" else event.position().x() <= band)
            position = -1.0 if on_ruler else self.guide_position(event.position(), orient)
            project = editor.project
            guides = place_guide(project.guides, index, orient, position, project.width, project.height)
            if guides != project.guides:
                editor.show_guides.setChecked(True)
                editor.history.commit(replace(project, guides=guides))
                editor.refresh(editor.selection())
            self.viewport().update()
            return
        if self.pan is not None and event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton):
            self.pan = None
            if self.space or self.design.tool.currentData() == "Hand":
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.start is None:
            return super().mouseReleaseEvent(event)
        self.update_from_pointer(event)
        editor = self.design
        tool = editor.tool.currentData()
        if self.edit == "draw" and tool in ("Freehand", "Smooth Freehand") and self.draft:
            final = self.shape_between(self.point(self.start), self.freehand[-1], final=True)
            if final:
                self.draft = editor.history.current.shapes + (editor.styled(final),)
        if self.edit == "trace-area":
            self.finish_trace_area()
            return
        if self.edit == "center":
            self.cancel()
            self.viewport().update()
            return
        if self.marquee is not None:
            region = self.marquee
            selected = set(self.active)
            for index, shape in enumerate(editor.project.shapes):
                # Skip hidden or locked objects and layers so a marquee drag does not lock selection edits.
                if not model.shown(editor.project, shape) or model.locked(editor.project, shape):
                    continue
                if model.touched(shape, region.left(), region.top(), region.right(), region.bottom()):
                    selected.update(model.group_members(editor.project.shapes, index))
            editor.select(selected)
        if self.edit == "knife" and self.knife:
            line = self.knife
            self.cancel()
            editor.knife(*line)
            return
        if self.edit == "erase":
            stroke = list(self.stroke)
            self.cancel()
            editor.erase_stroke(stroke)
            return
        shapes = self.draft
        if self.edit == "node" and shapes is not None:
            index = self.active[0]
            nodes = path_edit.nodes(shapes[index])
            joined = path_edit.join_ends(nodes, self.px(6)) if self.node_drag[1] == "point" and \
                self.node_drag[2] in (0, len(self.node_drag[0].points) - 1) else None
            if joined:
                shapes = self.replaced(index, path_edit.to_shape(joined, shapes[index]), shapes)
                self.node_point = 0
        selection = (len(shapes) - 1,) if shapes and self.edit == "draw" else editor.selection()
        self.cancel()
        if shapes is not None:
            editor.commit_shapes(shapes, selection)
        else:
            self.redraw()

    def mouseDoubleClickEvent(self, event):
        editor = self.design
        tool = editor.tool.currentData()
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        if qt_rhinestone.pressed(editor, event, double=True):
            return
        position = self.mapToScene(event.position().toPoint())
        if tool in CLICK_PATH_TOOLS:
            # Studio: double-clicking stops drawing, leaving the path open.
            if len(self.polygon) >= 2:
                self.finish_polygon(closed=False)
        elif tool == "Select":
            index = self.shape_at(position)
            shape = editor.project.shapes[index] if index is not None else None
            if shape is not None and shape.text:
                self.cancel()
                editor.select((index,))
                editor.begin_text(index=index)
            elif shape is not None and path_edit.editable(shape):
                self.cancel()
                editor.select((index,))
                editor.tool.setCurrentText("Point Edit")
        elif tool == "Point Edit":
            if self.shape_at(position) is None:
                self.cancel()
                editor.tool.setCurrentText("Select")
        else:
            super().mouseDoubleClickEvent(event)

    def finish_trace_area(self):
        box, self.marquee = self.marquee, None
        self.tracing_area = False
        self.cancel()
        self.design.change_cursor()
        selection = self.design.selection()
        shape = self.design.project.shapes[selection[0]] if len(selection) == 1 else None
        if not shape or not shape.sticker or box is None:
            self.design.message("Select one placed image, then drag over the part to trace.")
            self.redraw()
            return
        self.trace_area = sticker_trace.area_from_box(shape, (box.left(), box.top(), box.right(), box.bottom()))
        self.redraw()

    def finish_polygon(self, closed=False):
        points = tuple(self.polygon)
        if len(set(points)) < (3 if closed else 2):
            self.design.message("Place three or more points to close the outline." if closed
                                else "Place two or more points to draw a line.")
            return
        curve = self.design.tool.currentData() == "Curve"
        nodes = path_edit.from_clicks(points, closed=closed) if curve else path_edit.Nodes(points, (), closed)
        try:
            shape = path_edit.to_shape(nodes, model.Shape("Path"))
        except ValueError as error:
            self.design.message(str(error))
            return
        self.polygon.clear()
        self.design.add_shape(shape)

    def cancel(self):
        if self.edit in ("rotate", "scale", "stretch", "radius", "wrap", "center"):
            self.unsetCursor()
        self.rotation, self.angle = None, 0
        self.scale_anchor = None
        self.start = self.edit = self.anchor = self.marquee = self.draft = self.knife = None
        self.snap_guides = ((), ())
        self.node_drag = None
        self.dragging = False
        self.freehand.clear()
        self.stroke = []

    # ---- keys and menus ---------------------------------------------------------
    def point_key(self, key, arrows):
        if key not in arrows and key not in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
            return False
        found = self.edited_nodes()
        if not found:
            return False
        index, outline = found
        if key in arrows:
            if self.node_point is None or self.node_point >= len(outline.points):
                return True
            editor = self.design
            if editor.refuse_locked((index,)):
                return True
            x, y = arrows[key]
            step = editor.spacing.value() if editor.snap.isChecked() else editor.nudge_step()
            shapes = editor.project.shapes
            try:
                edited = path_edit.nudge_point(shapes[index], outline, self.node_point, x * step, y * step)
            except ValueError as error:
                editor.message(str(error), level="warning")
                return True
            editor.commit_shapes(self.replaced(index, edited, shapes), (index,))
            outline = path_edit.nodes(edited)
        else:
            direction = 1 if key == Qt.Key.Key_BracketRight else -1
            self.node_point = path_edit.step_point(self.node_point, len(outline.points), direction)
        x, y = outline.points[self.node_point]
        self.ensureVisible(QRectF(x, y, 0.1, 0.1), 24, 24)
        self.design.refresh_tool_hint()
        self.redraw()
        return True

    def keyPressEvent(self, event):
        editor = self.design
        tool = editor.tool.currentData()
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.space = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if event.key() == Qt.Key.Key_Escape and qt_rhinestone.stop(editor):
            return
        if event.key() == Qt.Key.Key_Escape:
            in_progress = bool(self.edit or self.polygon)
            self.cancel()
            self.polygon.clear()
            if self.measure:
                self.measure = None
                self.design.measured()
                self.redraw()
                return
            if in_progress:
                self.redraw()
            elif tool == "Point Edit":
                editor.tool.setCurrentText("Select")
            else:
                editor.select(())
            return
        if self.edit in ("rotate", "scale", "stretch", "radius", "wrap", "node"):
            return
        if tool in CLICK_PATH_TOOLS and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_polygon(closed=False)
            return
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                  Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if tool == "Point Edit" and event.modifiers() == Qt.KeyboardModifier.NoModifier and self.point_key(
                event.key(), arrows):
            return
        if event.key() in arrows and editor.selection():
            if editor.refuse_locked():
                return
            x, y = arrows[event.key()]
            distance = editor.spacing.value() if editor.snap.isChecked() else editor.nudge_step()
            editor.commit_shapes(model.move(editor.project.shapes, editor.selection(),
                                            x * distance, y * distance), editor.selection())
            return
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() == Qt.Key.Key_O:
            editor.center_check.toggle()
            return
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in WORKSPACE_KEYS:
            editor.tool.setCurrentIndex(WORKSPACE_KEYS[event.key()])
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.space = False
            if self.design.tool.currentData() == "Hand":
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.design.change_cursor()
            return
        super().keyReleaseEvent(event)

    def contextMenuEvent(self, event):
        """Studio's right-click menus: point actions in Point Edit, object actions elsewhere."""
        editor = self.design
        position = self.mapToScene(event.pos())
        menu = QMenu(self)
        found = self.edited_nodes() if editor.tool.currentData() == "Point Edit" else None
        if found:
            _, nodes = found
            distance, kind, i, _side = path_edit.nearest_node(nodes, (position.x(), position.y()))
            if kind == "point" and distance <= self.px(7):
                self.node_point = i
                self.redraw()
                for label in editor.POINT_ACTIONS:
                    menu.addAction(label, lambda name=label: editor.point_action(name))
                menu.exec(event.globalPos())
                return
        index = self.shape_at(position)
        if index is not None and index not in editor.selection():
            editor.select(set(model.group_members(editor.project.shapes, index)))
        editor.fill_context_menu(menu)
        menu.exec(event.globalPos())


class Design(QWidget):
    # What belongs to the design in the open tab, not to the window.
    history = document_field("history")
    saved = document_field("saved")
    path = document_field("path")
    source = document_field("source")
    collapsed_groups = document_field("collapsed_groups")
    collapsed_layers = document_field("collapsed_layers")
    current_layer = document_field("current_layer")
    last_marks = document_field("last_marks")

    def __init__(self, project, device, open_send, review):
        super().__init__()
        self.designs = OpenDesigns(Document(project))
        self.on_tab_chosen = None   # set by the window: the person went to another open design
        # Align To and the reference point (the Transform panel grid) are session-only state.
        self.align_to = model.ALIGN_TO[0]
        self.align_to_actions = []
        self.center_on_page_actions = []
        self.reference = model.CENTER_REFERENCE
        self.refreshing_effects = False  # true while the Image Effects fields follow the selection
        self._effect_drag = None         # during an Image Effects drag: (the design it last made, the selection)
        self.device = device
        self.loading = False
        self._restoring_ui = True
        self._ui_state = config.load_design_ui()
        self.unit = self._ui_state["units"]
        self._saved_sidebar_width = self._ui_state["sidebar_width"]
        self._user_sidebar_width = self._ui_state["sidebar_width_user"]
        self._user_split = self._ui_state["sidebar_split_user"]
        self._saved_split_ratio = self._ui_state["properties_ratio"]
        self.on_review = review
        self.setWindowTitle("Design")
        self.setObjectName("workspace")

        body = workspace_layout(self)
        document = QWidget()
        title_row = QHBoxLayout(document)
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self.document_title = ElidedLabel("Untitled")
        self.document_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.document_title.setProperty("role", "heading")
        self.document_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title_row.addWidget(self.document_title, 1)
        self.save_state = styled_label("", role="saveBadge")
        self.save_state.hide()
        title_row.addWidget(self.save_state)
        # Send is a tab of the dock, beside Properties and Layers: `open_send` chooses it.
        self.open_send = open_send
        self.palette_callback = self.open_command_palette   # the window routes this to Send while its tab is open
        self.on_changed = None   # set by the window: called after the document is shown again
        self.open_for_send = None   # set by the window: Send's Open…, which File › Open… is while Send is on view
        self.keep_dock = lambda: False   # set by the window: whether a cut is running, whose Pause and Cancel are in the dock
        header, self.menu_bar = workspace_header(self, document)
        # On the window's center, not the center of the gap between the menus and the document.
        self.document_title.center_on = header
        body.addWidget(header)
        new = self.command("New", self.new_project, QKeySequence.StandardKey.New)
        open_file = self.command("Open…", self.open_from_menu, QKeySequence.StandardKey.Open)
        self.save_action = self.command("Save", self.save, QKeySequence.StandardKey.Save, tip="Save (Ctrl+S)")
        save_as = self.command("Save As…", lambda: self.save(as_new=True), QKeySequence.StandardKey.SaveAs)
        close_tab = self.command("Close Design", self.close_design, "Ctrl+W")
        import_art = self.command("Import…", self.import_art, "Ctrl+Shift+O", tip="Import… (Ctrl+Shift+O)")
        self.undo_action = self.command("Undo", self.undo, QKeySequence.StandardKey.Undo, tip="Undo (Ctrl+Z)")
        self.redo_action = self.command("Redo", self.redo, "Ctrl+Shift+Z")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        redo_key = self.redo_action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        self.redo_action.setToolTip(f"Redo ({redo_key})" if redo_key else "Redo")

        self.tool = ToolStrip(changed=self.change_tool)
        # Studio's basic shapes, where people look for shapes: under the shape tools.
        shapes_menu = self.tool.menus["Shape tools"]
        shapes_menu.addSection("Add a shape")
        for name in design_tools.BASIC_SHAPES:
            shapes_menu.addAction(name, lambda name=name: self.add_shape(
                design_tools.basic_shape(name, self.project.width, self.project.height)))
        self.canvas = Canvas(self)
        self.canvas.setMinimumWidth(240)
        self.view_options()
        self.tools_bar = self.command_ribbon(new, open_file)
        self.options_bar = self.tool_options_bar()
        self.commands = CommandStrip(self.tools_bar, self.options_bar)
        self.commands.setObjectName("designCommands")
        body.addWidget(self.commands)

        workspace = QHBoxLayout()
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(0)
        self.tool_scroll = rail_scroll(self.tool, appearance.METRICS["rail"])
        workspace.addWidget(self.tool_scroll)
        panes = self.panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.setHandleWidth(3)
        workspace.addWidget(panes, 1)
        self.export_tasks = Tasks(self)
        self.tile_options = None   # what Tile Design last saved with
        self.exporting_stickers = False
        # Set by the window: loads a finished Print & Cut export into Send.
        self.on_exported = None
        panes.addWidget(self.document_frame())

        # The right dock: Properties | Layers over the panel tabs, the split between them draggable.
        self.sidebar = self.build_dock()
        self.sidebar.setMinimumWidth(260)
        ratio = self._saved_split_ratio
        self.sidebar.splitter.setSizes([round(600 * ratio), round(600 * (1 - ratio))])
        # With both Line and Fill and Objects collapsed the splitter is only
        # two headers tall; the stretch below takes the rest, so the sidebar
        # never caps the height of the canvas beside it.
        self.sidebar_holder = QWidget()
        holder = QVBoxLayout(self.sidebar_holder)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.setSpacing(0)
        holder.addWidget(self.sidebar, 1)
        panes.addWidget(self.sidebar_holder)
        panes.setStretchFactor(0, 1)
        panes.setStretchFactor(1, 0)
        panes.setSizes([900, self._saved_sidebar_width])
        self.panel_rail = rail_scroll(self.dock.build_panel_rail(design_tools.PANEL_ICONS, design_tools.PANEL_ORDER),
                                      UI_TOKENS["panel_rail_width"])
        workspace.addWidget(self.panel_rail)
        body.addLayout(workspace, 1)

        self.panes.splitterMoved.connect(self._on_panes_resized)
        self.sidebar.splitter.splitterMoved.connect(self._on_sidebar_split)
        self.dock.sidebar_toggled.connect(self.set_sidebar_visible)
        self.dock.changed.connect(self._on_panel_changed)
        self.build_design_menus((new, open_file, self.save_action, save_as, import_art, close_tab))

        footer_bar, footer_body = footer_bar_widget(self)
        footer_column = QVBoxLayout()
        footer_column.setContentsMargins(0, 0, 0, 0)
        footer_column.setSpacing(4)
        footer_body.addLayout(footer_column)
        self.export_requirement = styled_label(role="caption")
        self.export_requirement.setWordWrap(True)
        footer_column.addWidget(self.export_requirement)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(appearance.METRICS["spacing"])
        footer_column.addLayout(footer)
        footer.addWidget(self.tool_hint, 1)
        self.status = StatusLine(role="body")   # one line: long messages are in the notice over the canvas
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        footer.addWidget(self.status, 1)
        # View state people change while working: labeled, in the status
        # bar, as in Inkscape and Affinity. The rest is under View → Show.
        self.option_snap = QCheckBox("Snap")
        self.option_snap.setToolTip("Snap to the grid")
        self.option_snap.setChecked(self.snap.isChecked())
        self.option_snap.toggled.connect(self.snap.setChecked)
        self.snap.toggled.connect(self.option_snap.setChecked)
        self.option_grid = QCheckBox("Grid")
        self.option_grid.setToolTip("Show the grid")
        self.option_grid.setChecked(self.show_grid.isChecked())
        self.option_grid.toggled.connect(self.show_grid.setChecked)
        self.show_grid.toggled.connect(self.option_grid.setChecked)
        self.unit_button = QComboBox()
        self.unit_button.setAccessibleName("Units")
        self.unit_button.addItem("mm", "mm")
        self.unit_button.addItem("in", "in")
        self.unit_button.setCurrentIndex(self.unit_button.findData(self.unit))
        self.unit_button.activated.connect(lambda _index: self.set_unit(self.unit_button.currentData()))
        for widget in (self.option_snap, self.option_grid, self.unit_button):
            footer.addWidget(widget)
        self.fit_button = DesignIconButton(COMMAND_ICONS["fit"], size=28, icon_size=16, role="workspaceTool")
        self.fit_button.setToolTip("Fit view (Page, Mat, or Selection)")
        self.fit_menu = QMenu(self.fit_button)
        self.fit_menu.addAction("Fit to Page\tCtrl+0", self.canvas.fit_page)
        self.fit_menu.addAction("Fit to Mat\tCtrl+Alt+0", self.canvas.fit_mat)
        self.fit_menu.addAction("Fit to Selection\tCtrl+Shift+0", self.canvas.fit_selection)
        self.fit_menu.addSeparator()
        self.fit_menu.addAction(self.page_focus)
        self.fit_menu.addAction("Fit All", self.canvas.fit)
        self.fit_button.setMenu(self.fit_menu)
        self.zoom = ZoomControls(self.canvas, fit_button=self.fit_button)
        footer.addWidget(self.zoom)
        self.trace_next_button = button("Trace and Bleed…", self.trace_next_sticker, primary=True)
        footer.addWidget(self.trace_next_button)
        # As in Silhouette Studio, choosing Send sends the design; only a
        # sticker sheet has a step of its own, its Print & Cut export.
        self.review_button = button("Export Print && Cut…", self.export_stickers, primary=True)
        footer.addWidget(self.review_button)
        # A design with nothing to print goes straight to Send for review.
        self.cut_button = button("Review in Send", lambda: self.open_send(), primary=True)
        self.cut_button.setToolTip("Open in the Send tab for material and cut settings (Ctrl+F2).")
        footer.addWidget(self.cut_button)
        body.addWidget(footer_bar)


        # Restore persisted panel/collapsed state after widgets exist
        if self._ui_state["sidebar_collapsed"]:
            self.set_sidebar_visible(False, persist=False)

        self.change_tool()
        self.refresh((0,) if project.shapes else ())
        self._restoring_ui = False

    def _persist_ui(self, **updates):
        if self._restoring_ui:
            return
        try:
            config.save_design_ui(updates)
        except OSError:
            pass

    def _default_sidebar_width(self):
        width = self.width() or 1280
        if width >= 1500:
            return 320
        if width >= 1050:
            return 300
        return max(260, min(286, int(width * 0.30)))

    def _apply_default_sidebar_split(self):
        """Place the panel tabs neatly beneath Properties unless the user dragged the split."""
        if self._user_split or not hasattr(self, "sidebar") or not self.sidebar.isVisible():
            return
        total = self.sidebar.height()
        if total < 220:
            total = max(480, (self.height() or 800) - 140)
        wanted = self.dock.preferred_content_height()
        # Never below what Layers and Objects need to show their rows and buttons unclipped.
        split = self.sidebar.splitter
        below = split.widget(1).minimumSizeHint().height() if split.count() > 1 else 0
        min_objects = max(below, min(220, max(130, int(total * 0.34))))
        max_top = max(180, total - min_objects)
        top = max(120, min(wanted, max_top))
        self.sidebar.splitter.setSizes([top, max(120, total - top)])

    def _fit_sidebar_to(self, section):
        """A folded section gives its height to Layers. The panel reports its
        new height only once every layout around the section has settled."""
        widget = section
        while widget is not self.dock:
            if widget.layout() is not None:
                widget.layout().activate()
            widget = widget.parentWidget()
        self._apply_default_sidebar_split()

    def _apply_sidebar_width(self):
        if not hasattr(self, "panes") or not self.sidebar.isVisible():
            return
        sizes = self.panes.sizes()
        total = sum(sizes) or max(600, self.width() - UI_TOKENS["tool_rail_width"] - UI_TOKENS["panel_rail_width"])
        if self._user_sidebar_width:
            target = min(self._saved_sidebar_width, max(260, total - 340))
        else:
            target = min(self._default_sidebar_width(), max(260, total - 340))
        if self.width() <= 850:
            target = min(target, 268)
        self.panes.setSizes([max(240, total - target), max(260, target)])

    def _on_panes_resized(self, _pos=0, _index=0):
        sizes = self.panes.sizes()
        if len(sizes) == 2 and self.sidebar.isVisible() and sizes[1] >= 220:
            self._saved_sidebar_width = sizes[1]
            self._user_sidebar_width = True
            self._persist_ui(sidebar_width=sizes[1], sidebar_width_user=True)

    def _on_sidebar_split(self, _pos=0, _index=0):
        sizes = self.sidebar.splitter.sizes()
        total = sum(sizes)
        # A drag while the properties are collapsed is not a chosen split.
        if len(sizes) == 2 and total > 0:
            self._user_split = True
            self._saved_split_ratio = sizes[0] / total
            self._persist_ui(properties_ratio=self._saved_split_ratio, sidebar_split_user=True)

    def _on_panel_changed(self):
        key = self.dock.current_key()
        if key:
            self._persist_ui(active_panel=key)
        self._apply_default_sidebar_split()

    def set_sidebar_visible(self, visible, *, persist=True):
        visible = bool(visible)
        if not visible and self.keep_dock():
            self.message("The cutter is running: Pause Cut and Cancel Cut are in the Send tab, so the dock stays open.")
            return False
        if not visible and self.sidebar.isVisible():
            sizes = self.panes.sizes()
            if len(sizes) == 2 and sizes[1] >= 220:
                self._saved_sidebar_width = sizes[1]
        self.sidebar_holder.setVisible(visible)
        self.dock.set_sidebar_open(visible)
        if visible:
            self._apply_sidebar_width()
            self._apply_default_sidebar_split()
        if persist:
            self._persist_ui(sidebar_collapsed=not visible)
        return True

    def set_unit(self, unit: str, *, persist=True):
        if unit not in ("mm", "in"):
            return
        previous_unit = getattr(self, "unit", "mm")
        self.unit = unit
        if hasattr(self, "unit_button"):
            with QSignalBlocker(self.unit_button):
                self.unit_button.setCurrentIndex(self.unit_button.findData(unit))
        if hasattr(self, "unit_choice"):
            with QSignalBlocker(self.unit_choice):
                self.unit_choice.setCurrentIndex(self.unit_choice.findData(unit))
        if hasattr(self, "unit_actions"):
            for key, action in self.unit_actions.items():
                with QSignalBlocker(action):
                    action.setChecked(key == unit)
        self._update_context_field_widths()
        if hasattr(self, "fields"):
            for key, label in (("x", "X"), ("y", "Y"), ("width", "Width"), ("height", "Height"), ("radius", "Corner radius")):
                if key in self.fields:
                    self.fields[key].setToolTip(f"{label} ({unit})")
        if hasattr(self, "new_radius"):
            self._convert_unit_spin(self.new_radius, previous_unit, unit)
        if hasattr(self, "eraser_size"):
            self._convert_unit_spin(self.eraser_size, previous_unit, unit)
        if hasattr(self, "objects"):
            self.refresh(self.selection())
        if persist:
            self._persist_ui(units=unit)

    def _convert_unit_spin(self, spin, old_unit, new_unit):
        if old_unit == new_unit:
            return
        mm_val = spin.value() * design_tools.mm_per_unit(old_unit)
        mm_min = spin.minimum() * design_tools.mm_per_unit(old_unit)
        mm_max = spin.maximum() * design_tools.mm_per_unit(old_unit)
        mm_step = spin.singleStep() * design_tools.mm_per_unit(old_unit)
        factor = design_tools.mm_per_unit(new_unit)
        with QSignalBlocker(spin):
            spin.setDecimals(3 if new_unit == "in" else (1 if spin is getattr(self, "eraser_size", None) else 2))
            spin.setRange(mm_min / factor, mm_max / factor)
            spin.setSingleStep(max(0.01, mm_step / factor))
            spin.setValue(mm_val / factor)
            spin.setSuffix(f" {new_unit}")

    def _to_unit(self, mm: float) -> float:
        return mm / design_tools.mm_per_unit(self.unit)

    def _from_unit(self, value: float) -> float:
        return value * design_tools.mm_per_unit(self.unit)

    def _update_context_field_widths(self):
        if not hasattr(self, "context_fields"):
            return
        for field, spin in self.context_fields.items():
            sample = "-180.000°" if field == "rotation" else "279.400"
            ideal = max(78, spin.fontMetrics().horizontalAdvance(sample) + 18)
            spin.setMinimumWidth(min(58, ideal))
            spin.setMaximumWidth(min(108, ideal))
            spin.updateGeometry()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_context_field_widths()
        self._apply_sidebar_width()
        self._apply_default_sidebar_split()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationPaletteChange):
            if hasattr(self, "objects"):
                self.refresh(self.selection())
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange, QEvent.Type.StyleChange):
            self._update_context_field_widths()
            self._apply_default_sidebar_split()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_context_field_widths()
        self._update_footer_compact()
        if hasattr(self, "panes") and self.sidebar.isVisible():
            self._apply_sidebar_width()
            self._apply_default_sidebar_split()

    def _update_footer_compact(self):
        if not hasattr(self, "tool_hint") or not hasattr(self, "status"):
            return
        point_edit = WORKSPACE_TOOLS[self.tool.currentIndex()].name == "Point Edit"
        narrow = 0 < self.width() < 1040
        compact = narrow and not point_edit
        self.zoom.slider.setVisible(not narrow)
        self.zoom.center_button.setVisible(not narrow)
        self.tool_hint.setVisible(not compact)
        align = Qt.AlignmentFlag.AlignLeft if compact else Qt.AlignmentFlag.AlignRight
        self.status.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)

    @staticmethod
    def icon_button(icon, callback, *, size=32, icon_size=18):
        widget = DesignIconButton(COMMAND_ICONS[icon] if isinstance(icon, str) else icon,
                                  size=size, icon_size=icon_size)
        widget.clicked.connect(lambda _checked: callback())
        return widget

    def view_options(self):
        """Independent canvas overlay and snapping controls."""
        state = self._ui_state

        def toggle(label, state_key, tip="", *, refit=False):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(state[state_key])
            action.setToolTip(tip or label)

            def on_toggle(checked):
                self._persist_ui(**{state_key: bool(checked)})
                self.canvas.redraw()
                if refit and self.canvas.fitted:
                    self.canvas.fit()

            action.toggled.connect(on_toggle)
            return action

        self.show_grid = toggle("Paper Grid", "grid")
        self.show_mat_grid = toggle("Mat Grid", "mat_grid")
        self.rulers = toggle("Rulers", "rulers", "Show rulers. Drag from a ruler to add a guide; drag a guide back onto it to remove it.", refit=True)
        self.show_guides = toggle("Guides", "guides", "Show alignment guides on the page.")
        self.crosshairs = QAction("Crosshairs", self)
        self.crosshairs.setCheckable(True)
        self.crosshairs.setChecked(False)
        self.crosshairs.setToolTip("Guide lines through the pointer across the page.")
        self.crosshairs.toggled.connect(lambda _on: self.canvas.redraw())
        self.show_mat = toggle("Cutting Mat", "mat", refit=True)
        self.page_focus = QAction("Page Focus", self)
        self.page_focus.setCheckable(True)
        self.page_focus.setChecked(not state["mat"])
        self.page_focus.setToolTip("Hide the cutting mat and center the page.")
        self.page_focus.toggled.connect(self._on_page_focus_toggled)
        self.show_mat.toggled.connect(self._sync_page_focus_from_mat)
        self.cut_border = toggle("Cut Border", "cut_border")
        self.print_border = toggle("Print Border", "print_border", "Show the margin your printer cannot reach.")
        self.snap = toggle("Snap to Grid", "snap", "Snap drawn points and object moves to the grid spacing.")
        self.smart_snap = toggle("Smart Snapping", "smart_snap", "Line up moving shapes with nearby edges or centers.")

    def _on_page_focus_toggled(self, focused):
        if self.show_mat.isChecked() == focused:
            self.show_mat.setChecked(not focused)
        self.canvas.redraw()
        self.canvas.fit()

    def _sync_page_focus_from_mat(self, show_mat):
        with QSignalBlocker(self.page_focus):
            self.page_focus.setChecked(not show_mat)

    def command_ribbon(self, new, open_file):
        ribbon, row = bar(self, (8, 4, 6, 4), name="designRibbon")
        ribbon.setAccessibleName("Design commands")
        row.setSpacing(4)
        btn_sz, ico_sz = UI_TOKENS["toolbar_btn"], UI_TOKENS["toolbar_icon"]

        # Save, Import and New. Open lives in the File menu (Ctrl+O), and Page Setup is a dock tab
        # reached from File > Page Setup… (Ctrl+F1).
        self.save_button = DesignIconButton(COMMAND_ICONS["save"], action=self.save_action, size=btn_sz, icon_size=ico_sz)
        row.addWidget(self.save_button)
        self.import_button = DesignIconButton(COMMAND_ICONS["import"], size=btn_sz, icon_size=ico_sz)
        self.import_button.setToolTip("Import… (Ctrl+Shift+O)")
        self.import_button.clicked.connect(lambda _checked=False: self.import_art())
        row.addWidget(self.import_button)
        # A page with a folded corner reads as "new page", so that is what the button beside Import does.
        # Bound to File > New's own action, as Save is to its: what disables one disables the other.
        self.new_button = DesignIconButton(COMMAND_ICONS["new"], action=new, size=btn_sz, icon_size=ico_sz)
        self.new_button.setAccessibleName("New Design")
        self.new_button.setToolTip("New Design (Ctrl+N)\nStart a blank design.")
        row.addWidget(self.new_button)

        self.add_shape_button = DesignIconButton(COMMAND_ICONS["plus"], size=btn_sz, icon_size=ico_sz)
        self.add_shape_button.setToolTip(model.ADD_SHAPE_TIP)
        self.add_shape_button.clicked.connect(lambda _checked=False: self.add_default_shape())
        row.addWidget(self.add_shape_button)

        row.addWidget(design_divider(vertical=True))

        # Global Edit actions: Undo / Redo | Duplicate / Delete
        self.undo_button = DesignIconButton(COMMAND_ICONS["undo"], action=self.undo_action, size=btn_sz, icon_size=ico_sz)
        self.redo_button = DesignIconButton(COMMAND_ICONS["redo"], action=self.redo_action, size=btn_sz, icon_size=ico_sz)
        self.duplicate_ribbon_button = DesignIconButton(COMMAND_ICONS["duplicate"], size=btn_sz, icon_size=ico_sz)
        self.duplicate_ribbon_button.setToolTip("Duplicate (Ctrl+D)")
        self.duplicate_ribbon_button.clicked.connect(lambda _checked: self.duplicate())
        self.delete_ribbon_button = DesignIconButton(COMMAND_ICONS["delete"], size=btn_sz, icon_size=ico_sz)
        self.delete_ribbon_button.setToolTip("Delete (Delete)")
        self.delete_ribbon_button.clicked.connect(lambda _checked: self.delete())
        row.addWidget(self.undo_button)
        row.addWidget(self.redo_button)
        row.addWidget(design_divider(vertical=True))
        row.addWidget(self.duplicate_ribbon_button)
        row.addWidget(self.delete_ribbon_button)

        self.selection_divider = design_divider(vertical=True)
        row.addWidget(self.selection_divider)
        return ribbon

    def path_operation_commands(self, parent):
        """Weld, Subtract and Intersect, with the other path operations in a
        More menu, while two or more shapes are selected."""
        inline = QWidget()
        row = QHBoxLayout(inline)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.path_buttons = {}
        for name in design_tools.TOOLBAR_PATH_OPERATIONS:
            widget = QToolButton(text=name)
            widget.setProperty("role", "designRibbon")
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            widget.clicked.connect(lambda _checked=False, name=name: self.modify_shapes(name))
            self.path_buttons[name] = widget
            row.addWidget(widget)
        more = QMenu(parent)
        for name in (*model.PATH_OPERATIONS, "Detach Lines"):
            if name not in design_tools.TOOLBAR_PATH_OPERATIONS:
                more.addAction(name, lambda name=name: self.modify_shapes(name))
        more_button = QToolButton(text="More", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        more_button.setProperty("role", "compactMenu")
        more_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        more_button.setAccessibleName("More path operations")
        more_button.setMenu(more)
        row.addWidget(more_button)
        compact = QMenu(parent)
        for name in (*model.PATH_OPERATIONS, "Detach Lines"):
            compact.addAction(name, lambda name=name: self.modify_shapes(name))
        overflow = QToolButton(text="Path", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        overflow.setProperty("role", "compactMenu")
        overflow.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        overflow.setAccessibleName("Path operations")
        overflow.setMenu(compact)
        self.adaptive_paths = AdaptiveCommands(inline, overflow)
        self.path_tools = QWidget()
        self.path_tools.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        box = QHBoxLayout(self.path_tools)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        box.addWidget(design_divider(vertical=True))
        box.addWidget(self.adaptive_paths)
        self.path_tools.hide()
        return self.path_tools

    def tool_options_bar(self):
        options, row = bar(self, (6, 4, 12, 4), name="designToolOptions")
        options.setAccessibleName("Tool options")
        row.setSpacing(6)

        # Group 2: Active tool & selection-specific options
        self.selection_tools = QWidget()
        self.selection_tools.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        selected = QHBoxLayout(self.selection_tools)
        selected.setContentsMargins(0, 0, 0, 0)
        selected.setSpacing(4)
        self.group_ribbon_button = DesignIconButton(COMMAND_ICONS["group"], size=30, icon_size=17)
        self.group_ribbon_button.setToolTip("Group selected objects (Ctrl+G)")
        self.group_ribbon_button.clicked.connect(lambda _checked=False: self.group())
        self.ungroup_ribbon_button = DesignIconButton(COMMAND_ICONS["ungroup"], size=30, icon_size=17)
        self.ungroup_ribbon_button.setToolTip("Ungroup selected objects (Ctrl+Shift+G)")
        self.ungroup_ribbon_button.clicked.connect(lambda _checked=False: self.group(release=True))
        align_menu = QMenu(options)
        self.ribbon_align_actions = {}
        for icons in ALIGNMENT_ROWS:
            for icon in icons:
                action = align_menu.addAction(icon.name, lambda option=icon.name: self.align_objects(option))
                action.setData(icon)
                self.ribbon_align_actions[icon.name] = action
        align_menu.aboutToShow.connect(lambda: [
            action.setIcon(design_icon(action.data(), align_menu.palette().text().color(), size=16))
            for action in self.ribbon_align_actions.values()
        ])
        align_menu.addSeparator()
        self.center_on_page_actions.append(align_menu.addAction(model.CENTER_ON_PAGE, self.center_on_page))
        align_menu.addSeparator()
        self.add_align_to_actions(align_menu)
        self.align_button = DesignIconButton(COMMAND_ICONS["align"], size=30, icon_size=17)
        self.align_button.setToolTip("Align or space selected objects")
        self.align_button.setMenu(align_menu)
        self.align_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.trace_ribbon_button = ribbon_button(COMMAND_ICONS["trace"], self.trace_sticker, label="Trace and Bleed…",
                                                 tip="Create cut outline and print bleed")
        self.edit_text_ribbon_button = ribbon_button(COMMAND_ICONS["text"], self.text_dialog, label="Edit Text…",
                                                     tip="Edit the selected text")
        inline = QWidget()
        inline_row = QHBoxLayout(inline)
        inline_row.setContentsMargins(0, 0, 0, 0)
        inline_row.setSpacing(4)
        for widget in (self.group_ribbon_button, self.ungroup_ribbon_button, self.align_button):
            inline_row.addWidget(widget)
        menu = QMenu(options)
        self.compact_group = menu.addAction("Group", self.group)
        self.compact_ungroup = menu.addAction("Ungroup", lambda: self.group(release=True))
        align_menu.setTitle("Align")
        self.compact_align = menu.addMenu(align_menu)
        overflow = QToolButton(text="Selection", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        overflow.setProperty("role", "compactMenu")
        overflow.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        overflow.setMenu(menu)
        self.adaptive_selection = AdaptiveCommands(inline, overflow)
        selected.addWidget(self.adaptive_selection)
        selected.addWidget(self.path_operation_commands(options))
        selected.addWidget(self.trace_ribbon_button)
        selected.addWidget(self.edit_text_ribbon_button)
        row.addWidget(self.selection_tools)

        self.context_text = QWidget()
        self.context_text.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        text = QHBoxLayout(self.context_text)
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(6)
        self.context_font = QComboBox()
        self.context_font.setAccessibleName("Font")
        self.context_font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.context_font.setMinimumContentsLength(10)
        self.context_font.currentTextChanged.connect(self.context_text_family)
        self.context_text_size = QDoubleSpinBox(minimum=3, maximum=283, decimals=1, suffix=" pt",
                                               keyboardTracking=False)
        self.context_text_size.setAccessibleName("Text size (pt)")
        self.context_text_size.valueChanged.connect(lambda value: self.text_size.setValue(value))
        self.context_text_align = QComboBox()
        set_choices(self.context_text_align, {"left": "Left", "center": "Center", "right": "Right"})
        self.context_text_align.setAccessibleName("Text alignment")
        self.context_text_align.currentIndexChanged.connect(lambda index: self.text_align.setCurrentIndex(index))
        for widget in (self.context_font, self.context_text_size, self.context_text_align):
            text.addWidget(widget)
        row.addWidget(self.context_text)

        self.draw_options = QWidget()
        self.draw_options.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        draw = QHBoxLayout(self.draw_options)
        draw.setContentsMargins(0, 0, 0, 0)
        draw.setSpacing(8)
        self.new_action = QComboBox()
        set_choices(self.new_action, ACTION_LABELS, "Cut")
        self.new_action.setAccessibleName("Action for new objects")
        caption = styled_label("Action", role="fieldLabel")
        caption.setBuddy(self.new_action)
        draw.addWidget(caption)
        draw.addWidget(self.new_action)
        self.radius_option = QWidget()
        radius = QHBoxLayout(self.radius_option)
        radius.setContentsMargins(4, 0, 0, 0)
        radius.setSpacing(6)
        self.new_radius = QDoubleSpinBox(decimals=2, minimum=0, maximum=100, singleStep=0.5, value=3, suffix=" mm")
        self.new_radius.setAccessibleName("Corner radius for new rectangles")
        caption = styled_label("Radius", role="fieldLabel")
        caption.setBuddy(self.new_radius)
        radius.addWidget(caption)
        radius.addWidget(self.new_radius)
        draw.addWidget(self.radius_option)
        self.sides_option = QWidget()
        sides = QHBoxLayout(self.sides_option)
        sides.setContentsMargins(4, 0, 0, 0)
        sides.setSpacing(6)
        self.sides = QSpinBox(minimum=3, maximum=64, value=5)
        self.sides.setAccessibleName("Sides")
        caption = styled_label("Sides", role="fieldLabel")
        caption.setBuddy(self.sides)
        sides.addWidget(caption)
        sides.addWidget(self.sides)
        draw.addWidget(self.sides_option)
        self.close_polygon = button("Close Shape", lambda: self.canvas.finish_polygon(closed=True),
                                    role="compactTool")
        self.close_polygon.setToolTip("Double-click or Enter leaves outline open.")
        draw.addWidget(self.close_polygon)
        row.addWidget(self.draw_options)

        self.eraser_options = QWidget()
        self.eraser_options.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        eraser = QHBoxLayout(self.eraser_options)
        eraser.setContentsMargins(0, 0, 0, 0)
        eraser.setSpacing(6)
        self.eraser_size = QDoubleSpinBox(decimals=1, minimum=0.2, maximum=50, singleStep=0.5, value=3, suffix=" mm")
        self.eraser_size.setAccessibleName("Eraser size")
        caption = styled_label("Size", role="fieldLabel")
        caption.setBuddy(self.eraser_size)
        eraser.addWidget(caption)
        eraser.addWidget(self.eraser_size)
        row.addWidget(self.eraser_options)

        # Point Editing contextual toolbar
        self.point_options = QWidget()
        points = QHBoxLayout(self.point_options)
        points.setContentsMargins(0, 0, 0, 0)
        points.setSpacing(4)
        self.point_buttons = {}
        for label in self.POINT_ACTIONS:
            widget = button(label, lambda name=label: self.point_action(name), role="compactTool")
            widget.setMinimumHeight(28)
            self.point_buttons[label] = widget
            points.addWidget(widget)
        menu = QMenu(options)
        for label in self.POINT_ACTIONS:
            menu.addAction(label, lambda name=label: self.point_action(name))
        overflow = QToolButton(text="Point Actions", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        overflow.setProperty("role", "compactMenu")
        overflow.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        overflow.setMenu(menu)
        self.adaptive_points = AdaptiveCommands(self.point_options, overflow)
        row.addWidget(self.adaptive_points)

        self.measure_options = QWidget()
        self.measure_options.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        measure = QHBoxLayout(self.measure_options)
        measure.setContentsMargins(0, 0, 0, 0)
        measure.setSpacing(8)
        self.measure_label = styled_label("Drag to measure", role="body")
        self.measure_label.setAccessibleName("Measurement")
        self.scale_to_button = button("Scale Selection to Length…", self.scale_to_length, role="compactTool")
        self.scale_to_button.setToolTip("Scale selection to match entered length")
        measure.addWidget(self.measure_label)
        measure.addWidget(self.scale_to_button)
        row.addWidget(self.measure_options)

        # Groups 3, 4, 5: Position | Dimensions & Aspect Lock | Rotation (compact, never stretched)
        self.context_transform = QWidget()
        self.context_transform.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        fields = QHBoxLayout(self.context_transform)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(6)
        self.context_fields = {}
        self.context_field_labels = {}
        for field, prefix, name in TRANSFORM_FIELDS:
            if field == "width":
                fields.addWidget(design_divider(vertical=True))
            elif field == "rotation":
                self.context_rotation_divider = design_divider(vertical=True)
                fields.addWidget(self.context_rotation_divider)
            rotation = field == "rotation"
            lbl = styled_label("↻" if rotation else prefix, role="fieldLabel")
            spin = QDoubleSpinBox(decimals=3, minimum=-360 if rotation else -1000, maximum=360 if rotation else 1000,
                                  keyboardTracking=False,
                                  suffix="°" if rotation else "",
                                  buttonSymbols=QDoubleSpinBox.ButtonSymbols.NoButtons)
            spin.setAccessibleName(name)
            spin.setToolTip(name)
            spin.setFixedHeight(UI_TOKENS["input_height"])
            spin.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            lbl.setBuddy(spin)
            spin.valueChanged.connect(lambda value, key=field: self.fields[key].setValue(value))
            fields.addWidget(lbl)
            fields.addWidget(spin)
            self.context_fields[field] = spin
            self.context_field_labels[field] = lbl
            if field == "height":
                self.context_lock_ratio = DesignIconButton(COMMAND_ICONS["lock_ratio"], checkable=True,
                                                           size=30, icon_size=16, role="toolbarToggle")
                self.context_lock_ratio.setToolTip("Lock aspect ratio")
                fields.addWidget(self.context_lock_ratio)
        row.addWidget(self.context_transform)

        # Expanding spacer AFTER all logical control groups so empty space sits at the end.
        row.addStretch(1)

        self.tool_hint = ElidedLabel()
        self.tool_hint.setProperty("role", "caption")
        self.tool_hint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.tool_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        # Shown in the status bar, left, as in Inkscape: what the tool does next.

        self._update_context_field_widths()
        return options

    def context_text_family(self, family):
        matches = self.font_list.findItems(family, Qt.MatchFlag.MatchExactly)
        if matches:
            self.font_list.setCurrentItem(matches[0])

    def refresh_context_options(self):
        tool = self.tool.currentData()
        selection = self.selection()
        transform = tool == "Select" and bool(selection)
        self.context_transform.setVisible(transform)
        for key, spin in self.context_fields.items():
            source = self.fields[key]
            enabled = source.isEnabled()
            with QSignalBlocker(spin):
                spin.setRange(source.minimum(), source.maximum())
                spin.setValue(source.value())
                spin.setVisible(enabled)
            if key in self.context_field_labels:
                self.context_field_labels[key].setVisible(enabled)
            if key == "rotation" and hasattr(self, "context_rotation_divider"):
                self.context_rotation_divider.setVisible(enabled)
        # Tell the options bar now that a field came or went (Rotation, for one object): until this group's
        # own layout request runs, the bar would size it by its old width, and the command strip, asked
        # meanwhile, takes a second row and pushes every panel down for a selection that fits on one.
        self.context_transform.updateGeometry()
        if hasattr(self, "context_lock_ratio"):
            with QSignalBlocker(self.context_lock_ratio):
                self.context_lock_ratio.setEnabled(self.lock_ratio.isEnabled())
                self.context_lock_ratio.setChecked(self.lock_ratio.isChecked())
        self.context_text.setVisible(tool == "Type")
        self.commands.settle()
        if tool != "Type":
            return
        with QSignalBlocker(self.context_font), QSignalBlocker(self.context_text_size), QSignalBlocker(
                self.context_text_align):
            if not self.context_font.count():
                self.context_font.addItems(self.font_list.item(i).text() for i in range(self.font_list.count()))
            if current := self.font_list.currentItem():
                self.context_font.setCurrentText(current.text())
            self.context_text_size.setValue(self.text_size.value())
            self.context_text_align.setCurrentIndex(self.text_align.currentIndex())

    def document_frame(self):
        frame = QFrame()
        frame.setObjectName("designDocument")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.design_tabs = QTabBar()
        self.design_tabs.setObjectName("designTabs")
        self.design_tabs.setAccessibleName("Open designs")
        self.design_tabs.setExpanding(False)
        self.design_tabs.setDrawBase(False)
        self.design_tabs.setMovable(True)
        self.design_tabs.setTabsClosable(True)
        self.design_tabs.setUsesScrollButtons(True)
        self.design_tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.design_tabs.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.design_tabs.currentChanged.connect(self._tab_clicked)
        self.design_tabs.tabCloseRequested.connect(lambda at: self.close_design(self.designs.documents[at]))
        self.design_tabs.tabMoved.connect(self.designs.move)
        self.design_tabs.hide()   # one design needs no tabs: its name is in the header
        layout.addWidget(self.design_tabs)
        self.notice_bar = QFrame()
        self.notice_bar.setObjectName("designNotice")
        notice = QHBoxLayout(self.notice_bar)
        notice.setContentsMargins(10, 5, 6, 5)
        notice.setSpacing(8)
        self.notice_label = styled_label(role="body")
        self.notice_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # At most NOTICE_LINES lines over the canvas; a longer message scrolls inside the notice.
        self.notice_text = NoticeText(self.notice_label, NOTICE_LINES)
        self.dismiss_notice_button = button("Dismiss", self.clear_notice, role="compactTool")
        self.dismiss_notice_button.setAccessibleName("Dismiss notice")
        notice.addWidget(self.notice_text, 1)
        notice.addWidget(self.dismiss_notice_button, 0, Qt.AlignmentFlag.AlignTop)
        self.notice_bar.hide()
        layout.addWidget(self.notice_bar)
        # The canvas has a cell to itself, so a widget laid over it takes exactly its place.
        self.canvas_area = QWidget()
        cell = QGridLayout(self.canvas_area)
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(0)
        cell.addWidget(self.canvas, 0, 0)
        layout.addWidget(self.canvas_area, 1)
        return frame

    def cover_canvas(self, widget):
        """Lay a widget over the canvas, edge to edge: Send's preview. It starts hidden; showing and
        hiding it moves nothing, the canvas under it included."""
        widget.hide()
        widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.canvas_area.layout().addWidget(widget, 0, 0)

    def leave_send(self):
        """Leave the Send tab for the design, if Send is on view."""
        self.dock.show_send(False)
        if not self.dock.sending():
            self.canvas.setFocus()

    def command(self, label, callback, shortcut=None, *, tip=""):
        action = QAction(label, self)
        if tip:
            action.setToolTip(tip)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
        action.triggered.connect(lambda checked=False: callback())
        return action

    @property
    def document(self):
        return self.designs.active

    @property
    def project(self):
        if hasattr(self, "canvas") and self.canvas.draft is not None:
            return replace(self.history.current, shapes=self.canvas.draft)
        return self.history.current

    def mat_bounds(self):
        project = self.project
        key = project.mat
        if key == "auto" and project.registration:
            commands = graphtec.registration_mat_commands(self.device, project.width, project.height)
            if commands:
                key = next((key for key, spec in graphtec.MATS.items() if spec[0] == commands[0]), key)
        if key in graphtec.MATS:
            return QRectF(0, 0, *graphtec.MATS[key][1:])
        return None

    # The dock's panels: key, title, builder, and the tab label when the
    # title is too long for a strip 260 px wide (the title is the tooltip).
    # The first four are Properties sections that follow the selection; the
    # rest are tabs under Properties | Layers.
    PANELS = (
        ("line", "Cut and Fill", "style_panel", None),
        ("text", "Text", "text_panel", None),
        ("effects", "Image", "effects_panel", None),
        ("align", "Arrange", "align_panel", None),
        ("page", "Page Setup", "page_panel", "Page"),
        ("grid", "Grid and Guides", "grid_panel", "Grid"),
        ("transform", "Transform", "transform_panel", None),
        ("replicate", "Replicate", "replicate_panel", None),
        ("modify", "Path Operations", "modify_panel", "Paths"),
        ("offset", "Offset", "offset_panel", None),
        ("warp", "Warp", "warp_panel", None),
        ("rhinestone", "Rhinestones", "rhinestone_panel", None),
        ("emboss", "Emboss", "emboss_panel", None),
        ("trace", "Trace", "trace_panel", None),
        ("nesting", "Nest", "nesting_panel", None),
    )
    SECTIONS = ("line", "text", "effects", "align")

    def build_dock(self):
        """The right dock: Properties (the sections that apply to the selection)
        beside Layers, and under them one tab per panel."""
        self.dock = dock = Inspector(self)
        dock.setMinimumWidth(260)
        for key, title, build, label in self.PANELS:
            tab = key not in self.SECTIONS
            panel = dock.add(key, title, tab=tab, label=label)
            getattr(self, build)(panel)
            align_form_labels(panel)
            panel.end_section()
            if tab:
                panel.layout_.addStretch(1)
        dock.set_layers(self.objects_pane())
        dock.finish()
        for section in dock.findChildren(Section):
            section.header.toggled.connect(lambda _open, section=section: self._fit_sidebar_to(section))
        dock.changed.connect(self.canvas.redraw)
        dock.changed.connect(self.refresh_context_options)
        return dock

    def small_button(self, icon, callback):
        widget = DesignIconButton(COMMAND_ICONS[icon] if isinstance(icon, str) else icon,
                                  size=UI_TOKENS["secondary_btn"], icon_size=UI_TOKENS["secondary_icon"],
                                  role="panelAction")
        widget.clicked.connect(lambda _checked: callback())
        return widget

    @staticmethod
    def dock_button(label, callback):
        widget = button(label, callback)
        widget.setMinimumHeight(28)
        return widget

    def page_panel(self, panel):
        media = panel.form("Media")
        self.media_form = media
        names = (*geometry.SHEETS, "Custom")
        self.media = media.choice("Size", names, changed=self.change_size)
        self.orientation = media.choice("Orientation", {True: "Portrait", False: "Landscape"},
                                        changed=self.change_orientation)
        self.rotate_objects = media.check("Rotate objects with page")
        self.rotate_objects.setToolTip(DESIGN_HELP["rotate_objects"])
        self.rotate_objects.toggled.connect(self.change_rotate_objects)
        self.media_width = media.number("Width (mm)", 100, 1, 1000, 0.1, 3, self.change_dimensions)
        self.media_height = media.number("Height (mm)", 100, 1, 1000, 0.1, 3, self.change_dimensions)
        self.mat = media.choice("Cutting mat", graphtec.MAT_OPTIONS, changed=self.change_mat)
        self.reveal_mat = media.number("Reveal cutting mat (%)", 0, 0, 100, 5, 0, self.canvas.redraw, slider=True)
        self.reveal_mat.setToolTip("Show cutting mat through paper")
        printing = panel.form("Print")
        self.print_margin = printing.number("Print margin (mm)", 5, 0, 25, 0.5, 2, self.canvas.redraw)
        self.print_margin.setToolTip("Shown by View → Show → Print Border")
        marks = panel.form("Registration marks")
        self.marks_form = marks
        self.register = marks.check("Add registration marks", changed=self.change_marks)
        self.pattern = marks.choice("Pattern", {regmarks.THREE: "Type 1 (3 marks)", regmarks.FOUR: "4 marks"},
                                    changed=self.change_marks)
        self.inset = marks.number("Inset (mm)", 10, regmarks.INSET.low, regmarks.INSET.high, 0.1, 3, self.change_marks)
        self.separate_insets = marks.check("Separate insets", changed=self.change_marks)
        self.separate_insets.setToolTip(CONTROL_HELP["separate_insets"])
        self.side_insets = tuple(marks.number(f"{side.title()} (mm)", 10, regmarks.INSET.low, regmarks.INSET.high, 0.1, 3, self.change_marks)
                                 for side in regmarks.INSET_SIDES)
        self.length = marks.number("Length (mm)", 20, regmarks.MIN_LENGTH_MM,
                                   regmarks.MAX_LENGTH_MM, 0.1, 4, self.change_marks)
        self.thickness = marks.number("Thickness (mm)", 1, regmarks.MIN_THICKNESS_MM,
                                      regmarks.MAX_THICKNESS_MM, 0.05, 3, self.change_marks)
        self.mark_shape = qt_regmarks.MarkShape(self, marks)

    POINTS_PER_MM = 72 / 25.4  # Studio sizes text in points: 72 pt is about an inch

    def text_panel(self, panel):
        """Studio's Text Style panel (manual chapter 05)."""
        self.font_search = QLineEdit(placeholderText="Search fonts")
        self.font_search.setAccessibleName("Search fonts")
        self.font_search.textChanged.connect(self.filter_fonts)
        panel.layout_.addWidget(self.font_search)
        self.font_list = QListWidget()
        self.font_list.setAccessibleName("Fonts")
        self.font_list.setMaximumHeight(130)
        try:
            families = design_text.installed_families()
        except ValueError:
            families = ()
        for family in families:
            self.font_list.addItem(family)
        default = "DejaVu Sans" if "DejaVu Sans" in families else (families[0] if families else "")
        matches = self.font_list.findItems(default, Qt.MatchFlag.MatchExactly)
        if matches:
            self.font_list.setCurrentItem(matches[0])
        self.font_list.currentItemChanged.connect(lambda *_: self.apply_text_style())
        panel.layout_.addWidget(self.font_list)

        self.text_style_buttons = {}
        for key, label, tip in (("bold", "B", "Bold"), ("italic", "I", "Italic"),
                                ("underline", "U", "Underline")):
            widget = self.dock_button(label, self.apply_text_style)
            widget.setCheckable(True)
            widget.setAccessibleName(tip)
            widget.setToolTip(tip)
            self.text_style_buttons[key] = widget
        self.text_align = QComboBox()
        set_choices(self.text_align, {"left": "Left", "center": "Center", "right": "Right"}, "left")
        self.text_align.setAccessibleName("Justification")
        self.text_align.currentIndexChanged.connect(lambda _i: self.apply_text_style())
        panel.row(*self.text_style_buttons.values(), self.text_align)

        form = panel.form()
        self.text_size = form.number("Size (pt)", 28.3, 3, 283, 1, 1, self.apply_text_style)
        self.char_spacing = form.number("Character spacing (%)", 100, 10, 500, 5, 0, self.apply_text_style)
        self.line_spacing = form.number("Line spacing (%)", 100, 10, 500, 5, 0, self.apply_text_style)
        self.wrap_width = form.number("Box width (mm)", 0, 0, 1000, 5, 1, self.apply_text_style)
        self.wrap_width.setSpecialValueText("No wrap")
        # Using one of these keeps the text box open, with the letters selected in it.
        self.text_style_controls = (self.font_search, self.font_list, *self.text_style_buttons.values(),
                                    self.text_align, self.text_size, self.char_spacing, self.line_spacing,
                                    self.wrap_width)
        QApplication.instance().focusChanged.connect(self.leave_text_controls)

        path = panel.form("Text to path")
        self.path_offset = path.number("Offset (mm)", 0, -100, 100, 0.5, 2, self.apply_text_style)
        self.path_offset.setToolTip("Positive above line; negative below.")
        self.path_start = path.number("Start (mm)", 0, 0, 10000, 1, 1, self.apply_text_style)
        self.text_to_path_button = self.dock_button("Text to Path", self.text_to_path)
        self.text_to_path_button.setToolTip("Select text and target line.")
        self.release_path_button = self.dock_button("Release Path", self.release_text_path)
        panel.row(self.text_to_path_button, self.release_path_button)
        panel.end_section()
        self.text_button = self.dock_button("Edit Text", lambda: self.begin_text(index=self.selection()[0]))
        panel.row(self.text_button)
        self.text_box = None
        self.text_session = None

    def filter_fonts(self, query):
        query = query.casefold()
        for row in range(self.font_list.count()):
            item = self.font_list.item(row)
            item.setHidden(bool(query) and query not in item.text().casefold())

    def text_settings(self, value="X", base=None):
        """A TextSpec from the panel, keeping a text's path when it has one."""
        item = self.font_list.currentItem()
        family = item.text() if item else (base.family if base else "DejaVu Sans")
        return model.TextSpec(
            value, family, round(self.text_size.value() / self.POINTS_PER_MM, 3),
            bold=self.text_style_buttons["bold"].isChecked(), italic=self.text_style_buttons["italic"].isChecked(),
            align=self.text_align.currentData(), char_spacing=self.char_spacing.value(),
            line_spacing=self.line_spacing.value(), wrap_mm=self.wrap_width.value(),
            path=base.path if base else (), path_offset=self.path_offset.value(), path_start=self.path_start.value(),
            underline=self.text_style_buttons["underline"].isChecked())

    def show_text_settings(self, spec, span=None):
        spec = text_runs.shown(spec, span)
        prev, self.loading = self.loading, True
        matches = self.font_list.findItems(spec.family, Qt.MatchFlag.MatchExactly)
        if matches:
            self.font_list.setCurrentItem(matches[0])
        self.text_size.setValue(spec.size_mm * self.POINTS_PER_MM)
        self.text_style_buttons["bold"].setChecked(spec.bold)
        self.text_style_buttons["italic"].setChecked(spec.italic)
        self.text_style_buttons["underline"].setChecked(spec.underline)
        self.text_align.setCurrentIndex(self.text_align.findData(spec.align))
        self.char_spacing.setValue(spec.char_spacing)
        self.line_spacing.setValue(spec.line_spacing)
        self.wrap_width.setValue(spec.wrap_mm)
        self.path_offset.setValue(spec.path_offset)
        self.path_start.setValue(spec.path_start)
        self.loading = prev

    def apply_text_style(self):
        """Panel changes restyle the text being typed, or the selected text."""
        if self.loading:
            return
        if self.text_box is not None:
            self.preview_text(restyle=True)
            if QApplication.focusWidget() in self.text_style_buttons.values():
                self.text_box.setFocus()
            return
        selection = self.selection()
        if len(selection) != 1 or not self.project.shapes[selection[0]].text:
            return
        index = selection[0]
        old = self.project.shapes[index]
        if self.refuse_locked(selection):
            self.show_text_settings(old.text)
            return
        try:
            wanted = self.text_settings(old.text.value, old.text)
            updated = design_text.shape(text_runs.restyled(old.text, wanted), old.x, old.y, old)
        except ValueError as error:
            self.message(str(error))
            return
        shapes = self.project.shapes
        self.commit_shapes(shapes[:index] + (updated,) + shapes[index + 1:], (index,))

    # ---- typing on the canvas -------------------------------------------------------
    def begin_text(self, at=None, index=None):
        """Studio's Text tool: type straight onto the page; the outline follows."""
        self.finish_text()
        shapes = self.project.shapes
        original = shapes[index] if index is not None else None
        if original is not None and original.text:
            self.show_text_settings(original.text)
            at = (original.x, original.y)
        if at is None:
            at = (self.project.width / 3, self.project.height / 3)
        spec = original.text if original is not None and original.text else self.text_settings("")
        self.text_session = {"index": index, "at": at, "base": shapes, "spec": spec}
        box = TextBox(self.canvas.viewport(), self.text_style_controls)
        corner = self.canvas.mapFromScene(QPointF(*at))
        box.move(corner.x(), corner.y() - 4)
        box.resize(260, 64)
        box.setPlainText(original.text.value if original is not None and original.text else "")
        box.textChanged.connect(self.preview_text)
        box.finished.connect(self.finish_text)
        box.selectionChanged.connect(self.show_letter_style)
        box.style_key.connect(lambda name: self.text_style_buttons[name].click())
        self.text_box = box
        box.show()
        box.setFocus()
        box.moveCursor(box.textCursor().MoveOperation.End)
        box.show_styles(spec)
        self.dock.open("text")

    def leave_text_controls(self, _old, new):
        """Focus going from the text style controls to anything but the text box finishes the text."""
        box = self.text_box
        if box is not None and new is not None and new is not box and not box.keeps_open(new):
            self.finish_text()

    def show_letter_style(self):
        if self.text_session is not None and self.text_box is not None:
            spec = self.text_session["spec"]
            if spec.value == self.text_box.toPlainText():
                self.show_text_settings(spec, self.text_box.letters())

    def preview_text(self, restyle=False):
        session = self.text_session
        if session is None or self.text_box is None:
            return
        value = self.text_box.toPlainText()
        spec = text_runs.retyped(session["spec"], value, self.text_box.caret())
        if restyle:
            spec = text_runs.restyled(spec, self.text_settings(value, spec), self.text_box.letters())
        session["spec"] = spec
        self.text_box.show_styles(spec)
        base, index = session["base"], session["index"]
        if not value.strip():
            self.canvas.draft = base[:index] + base[index + 1:] if index is not None else base
            self.canvas.redraw()
            return
        original = base[index] if index is not None else None
        try:
            shape = design_text.shape(spec, *session["at"], original)
        except ValueError as error:
            self.message(str(error))
            return
        if original is None:
            shape = self.styled(shape)
        self.canvas.draft = base[:index] + (shape,) + base[index + 1:] if index is not None else base + (shape,)
        self.canvas.redraw()

    def close_text_box(self):
        """Take the text box off the page. Returns the shapes it was showing, not committed."""
        box, self.text_box, self.text_session = self.text_box, None, None
        box.finished.disconnect(self.finish_text)   # it loses focus later, maybe to the next box, which stays open
        box.hide()
        box.deleteLater()
        shapes, self.canvas.draft = self.canvas.draft, None
        return shapes

    def finish_text(self):
        session = self.text_session
        if self.text_box is None or session is None:
            return
        shapes = self.close_text_box()
        if shapes is None or shapes == session["base"]:
            self.refresh(self.selection())
            return
        index = session["index"]
        if index is None:
            selection = (len(shapes) - 1,) if len(shapes) > len(session["base"]) else ()
        else:
            selection = (index,) if len(shapes) == len(session["base"]) else ()
        self.commit_shapes(shapes, selection)

    def text_to_path(self):
        if self.refuse_locked(self.selection()):
            return
        try:
            shapes, selected = design_text.set_on_path(self.project.shapes, self.selection(),
                                                       self.path_offset.value(), self.path_start.value())
        except ValueError as error:
            self.message(str(error))
            return
        self.commit_shapes(shapes, selected)
        self.message(design_text.PATH_NOTICE)

    def release_text_path(self):
        if self.refuse_locked(self.selection()):
            return
        try:
            shapes, selected = design_text.release_path(self.project.shapes, self.selection())
        except ValueError as error:
            self.message(str(error))
            return
        self.commit_shapes(shapes, selected)

    def style_panel(self, panel):
        cutting = panel.form()
        self.style_cutting_form = cutting
        self.action = cutting.choice("Action", ACTION_LABELS, changed=self.change_action)
        self.action.setToolTip("Cut, score, or skip object")
        self.object_layer = cutting.choice("Layer", {}, changed=self.change_object_layer)
        self.object_layer.setToolTip(DESIGN_HELP["object_layer"])
        self.prop_radius = cutting.number("Corner radius", 3, 0, 50, 0.5, 2,
                                          lambda: self.fields["radius"].setValue(self.prop_radius.value()))
        cutting.setRowVisible(self.prop_radius, False)
        line = panel.form("Line")
        self.line_color = self.color_field(line, "Line color", "stroke")
        self.line_style = line.choice("Style", model.LINE_STYLES,
                                      changed=lambda: self.change_selected(line_style=self.line_style.currentData()))
        self.line_width = line.number("Width (mm)", 0, 0, 5, 0.1, 2,
                                      lambda: self.change_selected(line_width_mm=self.line_width.value()))
        self.line_style.setToolTip("Dashed styles cut as separate dashes.")
        self.line_width.setSpecialValueText("Hairline")
        self.line_corner = line.choice("Corners", model.LINE_CORNERS,
                                       changed=lambda: self.change_selected(line_corner=self.line_corner.currentData()))
        self.line_cap = line.choice("Ends", model.LINE_CAPS,
                                    changed=lambda: self.change_selected(line_cap=self.line_cap.currentData()))
        self.print_line = line.check("Print line", changed=self.change_print_line)
        for name in ("line_corner", "line_cap", "print_line"):
            getattr(self, name).setToolTip(DESIGN_HELP[name])
        fill = panel.form("Fill")
        self.fill_form = fill
        self.fill_color = self.color_field(fill, "Fill color", "fill")
        self.fill_kind = fill.choice("Fill type", FILL_KINDS, changed=self.change_fill_kind)
        self.fill_kind.setToolTip("Printed on Print & Cut sheets.")
        self.gradient_end = ColorSwatch("Gradient end color")
        self.gradient_end.set_color("#ffffff")
        self.gradient_end.picked.connect(lambda _value: self.change_gradient())
        self.gradient_end.pick_from_canvas.connect(
            lambda: self.canvas.sample_color(self.gradient_end.choose))
        fill.addRow("End color", self.gradient_end)
        self.gradient_angle = fill.number("Angle (°)", 0, -360, 360, 15, 0, self.change_gradient)
        self.pattern_button = button("Choose Pattern Image…", self.choose_pattern)
        fill.addRow(self.pattern_button)
        self.pattern_width = fill.number("Tile width (mm)", 20, 1, 500, 1, 1, self.change_pattern_width)
        # One tick box; its settings appear only while it is on.
        sketched = panel.form()
        self.sketch_form = sketched
        self.sketch_check = sketched.check("Sketch fill", changed=self.change_sketch)
        self.sketch_check.setToolTip(DESIGN_HELP["sketch_fill"])
        self.sketch_pattern = sketched.choice("Pattern", sketch.PATTERNS, changed=self.change_sketch)
        self.sketch_spacing = sketched.number("Line spacing (mm)", sketch.DEFAULT[0], *sketch.SPACING_MM, 0.5, 2,
                                              self.change_sketch)
        self.sketch_angle = sketched.number("Line angle (°)", sketch.DEFAULT[1], -360, 360, 15, 0, self.change_sketch)
        self.stipple_density = sketched.number("Dots per cm²", stipple.DEFAULT[1], *stipple.DENSITY, 5, 0,
                                               self.change_sketch)
        self.stipple_size = sketched.number("Dot size (mm)", stipple.DEFAULT[2], *stipple.SIZE_MM, 0.1, 2,
                                            self.change_sketch)
        self.sketch_outline = sketched.check("Include outline", True, changed=self.change_sketch)
        self.sketch_outline.setToolTip(DESIGN_HELP["sketch_outline"])
        edged = panel.form()
        self.edge_form = edged
        self.edge_check = edged.check("Sketch edge", changed=self.change_edge)
        self.edge_check.setToolTip(DESIGN_HELP["sketch_edge"])
        self.edge_pattern = edged.choice("Edge pattern", sketch_edge.PATTERNS, changed=self.change_edge)
        self.edge_strokes = edged.number("Strokes", sketch_edge.DEFAULT[1], *sketch_edge.STROKES, changed=self.change_edge)
        self.edge_wander = edged.number("Wander (mm)", sketch_edge.DEFAULT[2], *sketch_edge.WANDER_MM, 0.1, 2, self.change_edge)
        self.edge_spacing = edged.number("Dot spacing (mm)", sketch_edge.DOT_DEFAULT[1], *sketch_edge.SPACING_MM, 0.5, 2,
                                         self.change_edge)
        self.edge_size = edged.number("Dot size (mm)", sketch_edge.DOT_DEFAULT[2], *stipple.SIZE_MM, 0.1, 2,
                                      self.change_edge)
        panel.end_section()
        shadow = panel.form()
        self.shadow_form = shadow
        self.shadow_check = shadow.check("Shadow", changed=self.change_shadow)
        self.shadow_check.setToolTip("Printed under filled shapes and images; never cut.")
        self.shadow_x = shadow.number("X offset (mm)", 1.5, -50, 50, 0.5, 2, self.change_shadow)
        self.shadow_y = shadow.number("Y offset (mm)", 1.5, -50, 50, 0.5, 2, self.change_shadow)
        self.shadow_color = ColorSwatch("Shadow color")
        self.shadow_color.set_color("#000000")
        self.shadow_color.picked.connect(lambda _value: self.change_shadow())
        self.shadow_color.pick_from_canvas.connect(
            lambda: self.canvas.sample_color(self.shadow_color.choose))
        shadow.addRow("Color", self.shadow_color)
        self.shadow_opacity = shadow.number("Opacity (%)", 50, 1, 100, 5, 0, self.change_shadow)

    def change_print_line(self):
        selection = self.selection()
        if self.loading or not selection:
            return
        if self.refuse_locked(selection):
            self.refresh_selection()
            return
        self.commit_shapes(model.set_print_line(self.project.shapes, selection, self.print_line.isChecked()), selection)

    def change_fill_kind(self):
        if self.loading:
            return
        kind = self.fill_kind.currentData()
        shapes = [self.project.shapes[i] for i in self.selection()]
        if kind == "color":
            self.change_selected(gradient=(), pattern=())
        elif kind == "gradient":
            start = next((shape.fill for shape in shapes if shape.fill), "#000000")
            self.change_selected(fill=start, gradient=(self.gradient_end.color or "#ffffff",
                                                      int(self.gradient_angle.value())), pattern=())
        else:
            self.choose_pattern()
        self.refresh_selection()

    def change_gradient(self):
        if self.loading or self.fill_kind.currentData() != "gradient":
            return
        self.change_selected(gradient=(self.gradient_end.color or "#ffffff", int(self.gradient_angle.value())))

    def choose_pattern(self):
        if not self.selection():
            return
        name, _ = QFileDialog.getOpenFileName(self, "Choose Pattern Image", "",
                                              f"Images ({' '.join(sticker_assets.file_patterns())})")
        if not name:
            self.refresh_selection()
            return
        try:
            sticker, _ = sticker_assets.load(Path(name))
        except ValueError as error:
            self.message(str(error), level="warning")
            return
        self.change_selected(pattern=(sticker.png, round(self.pattern_width.value(), 1)), gradient=())
        self.refresh_selection()

    def change_pattern_width(self):
        if self.loading:
            return
        selection = self.selection()
        if selection and self.refuse_locked(selection):
            return
        self.commit_shapes(tuple(replace(shape, pattern=(shape.pattern[0], round(self.pattern_width.value(), 1)))
                                 if index in selection and shape.pattern else shape
                                 for index, shape in enumerate(self.project.shapes)), selection)

    def change_sketch(self):
        if self.loading:
            return
        selection = self.selection()
        if not selection or self.refuse_locked(selection):
            self.refresh_selection()
            return
        value = sketch.make(self.sketch_pattern.currentData(), self.sketch_spacing.value(), self.sketch_angle.value(),
                            self.stipple_density.value(), self.stipple_size.value(),
                            self.sketch_outline.isChecked()) if self.sketch_check.isChecked() else ()
        try:
            shapes = model.set_sketch(self.project.shapes, selection, value)
        except ValueError as error:
            self.refresh_selection()
            self.message(str(error), level="warning")
            return
        self.commit_shapes(shapes, selection)

    def change_edge(self):
        if self.loading:
            return
        selection = self.selection()
        if not selection or self.refuse_locked(selection):
            self.refresh_selection()
            return
        value = sketch_edge.make(self.edge_pattern.currentData(), self.edge_strokes.value(), self.edge_wander.value(),
                           self.edge_spacing.value(), self.edge_size.value()) if self.edge_check.isChecked() else ()
        try:
            shapes = model.set_edge(self.project.shapes, selection, value)
        except ValueError as error:
            self.refresh_selection()
            self.message(str(error), level="warning")
            return
        self.commit_shapes(shapes, selection)

    def change_shadow(self):
        if self.loading:
            return
        if not self.shadow_check.isChecked():
            self.change_selected(shadow=())
            return
        self.change_selected(shadow=(round(self.shadow_x.value(), 2), round(self.shadow_y.value(), 2),
                                     self.shadow_color.color or "#000000", int(self.shadow_opacity.value())))

    def text_button_row(self, panel, *specs, columns=4):
        """Small labeled buttons in rows, as Studio's panel presets."""
        made = {}
        for start in range(0, len(specs), columns):
            widgets = []
            for label, callback in specs[start:start + columns]:
                widget = self.dock_button(label, callback)
                widget.setMinimumWidth(0)
                made[label] = widget
                widgets.append(widget)
            panel.row(*widgets)
        return made

    def apply_transform(self, operation, *args, **kwargs):
        """Run a chapter 06 operation on the selection as one undoable step."""
        selection = self.selection()
        if self.refuse_locked(selection):
            return
        try:
            result = operation(self.project.shapes, selection, *args, **kwargs)
        except ValueError as error:
            self.message(str(error))
            return
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], tuple):
            shapes, made = result
            self.commit_shapes(shapes, made or selection)
        else:
            self.commit_shapes(result, selection)

    def transform_panel(self, panel):
        panel.layout_.setSpacing(6)
        panel.layout_.setContentsMargins(12, 4, 12, 6)
        self.fields = {}

        def _make_spin(field, name, *, rotation=False):
            limit = 360 if rotation else 1000
            spin = QDoubleSpinBox(decimals=3, minimum=-limit, maximum=limit,
                                  singleStep=1 if rotation else 0.1, keyboardTracking=False,
                                  suffix="°" if rotation else "",
                                  buttonSymbols=QDoubleSpinBox.ButtonSymbols.NoButtons)
            spin.setAccessibleName(name)
            spin.setToolTip(name)
            spin.setMinimumWidth(68)
            spin.setFixedHeight(UI_TOKENS["input_height"])
            spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            spin.valueChanged.connect(lambda _value, key=field: self.change_number(key))
            self.fields[field] = spin
            return spin

        def _pair_grid(section_title, first_spec, second_spec):
            panel.section(section_title)
            holder = QWidget()
            grid = QGridLayout(holder)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(6)
            for col_idx, (field, short, name) in enumerate((first_spec, second_spec)):
                lbl = styled_label(short, role="fieldLabel")
                lbl.setMinimumWidth(14)
                spin = _make_spin(field, name)
                lbl.setBuddy(spin)
                grid.addWidget(lbl, 0, col_idx * 2)
                grid.addWidget(spin, 0, col_idx * 2 + 1)
                grid.setColumnStretch(col_idx * 2, 0)
                grid.setColumnStretch(col_idx * 2 + 1, 1)
            panel.layout_.addWidget(holder)
            return holder

        _pair_grid("Position", ("x", "X", "X (mm)"), ("y", "Y", "Y (mm)"))
        _pair_grid("Dimensions", ("width", "W", "Width (mm)"), ("height", "H", "Height (mm)"))

        # Corner radius immediately accessible in Dimensions when a rounded rectangle is selected
        radius_holder = QWidget()
        radius_form = QFormLayout(radius_holder)
        radius_form.setContentsMargins(0, 2, 0, 0)
        radius_form.setHorizontalSpacing(10)
        radius_form.setVerticalSpacing(4)
        self.fields["radius"] = QDoubleSpinBox(decimals=3, minimum=0, maximum=1000, singleStep=0.1,
                                               keyboardTracking=False,
                                               buttonSymbols=QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.fields["radius"].setAccessibleName("Corner radius")
        self.fields["radius"].setFixedHeight(UI_TOKENS["input_height"])
        self.fields["radius"].valueChanged.connect(lambda _value: self.change_number("radius"))
        radius_lbl = styled_label("Corner radius", role="fieldLabel")
        radius_lbl.setBuddy(self.fields["radius"])
        radius_form.addRow(radius_lbl, self.fields["radius"])
        panel.layout_.addWidget(radius_holder)
        self._radius_holder = radius_holder

        # Lock aspect ratio directly beneath Width & Height
        lock_row = QWidget()
        lock_layout = QHBoxLayout(lock_row)
        lock_layout.setContentsMargins(0, 2, 0, 2)
        lock_layout.setSpacing(8)
        lock_label = QLabel("Lock aspect ratio")
        lock_label.setWordWrap(True)
        self.lock_ratio = ToggleSwitch("Lock aspect ratio")
        self.lock_ratio.toggled.connect(lambda checked: self.context_lock_ratio.setChecked(checked)
                                        if hasattr(self, "context_lock_ratio") else None)
        if hasattr(self, "context_lock_ratio"):
            self.context_lock_ratio.toggled.connect(self.lock_ratio.setChecked)
        lock_label.setBuddy(self.lock_ratio)
        lock_layout.addWidget(lock_label, 1)
        lock_layout.addWidget(self.lock_ratio)
        panel.layout_.addWidget(lock_row)
        panel.end_section()

        # Two-column block: Rotation + Rotate/Flip actions on left, Reference point on right
        rot_ref = QWidget()
        rot_ref_layout = QHBoxLayout(rot_ref)
        rot_ref_layout.setContentsMargins(0, 4, 0, 4)
        rot_ref_layout.setSpacing(8)

        rot_col = QVBoxLayout()
        rot_col.setContentsMargins(0, 0, 0, 0)
        rot_col.setSpacing(6)
        rot_col.addWidget(styled_label("Rotation", role="dockSection"))
        rot_spin = _make_spin("rotation", "Rotation (degrees)", rotation=True)
        rot_col.addWidget(rot_spin)
        self.transform_buttons = {
            name: self.small_button(icon, lambda operation=name: self.transform_objects(operation))
            for name, icon in TRANSFORM_ICONS.items()
        }
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 2, 0, 0)
        btn_row.setSpacing(4)
        for btn in self.transform_buttons.values():
            btn_row.addWidget(btn)
        btn_row.addStretch(1)
        rot_col.addLayout(btn_row)
        rot_col.addStretch(1)
        rot_ref_layout.addLayout(rot_col, 3)

        ref_col = QVBoxLayout()
        ref_col.setContentsMargins(0, 0, 0, 0)
        ref_col.setSpacing(6)
        ref_lbl = styled_label("Reference point", role="dockSection")
        ref_lbl.setWordWrap(True)
        ref_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ref_col.addWidget(ref_lbl)
        self.origin_grid = OriginGrid()
        self.origin_grid.setToolTip("Reference point for position, size, and rotation")
        self.origin_grid.picked.connect(self.set_rotation_origin)
        ref_col.addWidget(self.origin_grid, 0, Qt.AlignmentFlag.AlignLeft)
        ref_col.addStretch(1)
        rot_ref_layout.addLayout(ref_col, 2)
        panel.layout_.addWidget(rot_ref)

        panel.layout_.addWidget(design_divider())

        advanced = DockPanel("Advanced Transform")
        advanced.body.layout().setContentsMargins(0, 4, 0, 4)
        advanced.hide()
        more = QToolButton(text="Advanced Transform", checkable=True, arrowType=Qt.ArrowType.RightArrow,
                           toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        more.setProperty("role", "disclosure")
        more.setAccessibleName("Advanced Transform")
        more.setToolTip("Show Move, Rotate presets, Scale, and Shear options")
        more.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        more.toggled.connect(advanced.setVisible)
        more.toggled.connect(lambda expanded: (
            more.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow),
            self._apply_default_sidebar_split()))
        panel.layout_.addWidget(more)
        panel.layout_.addWidget(advanced)
        panel = advanced

        move = panel.form("Move")
        self.nudge = move.number("Step (mm)", 1, 0.01, 100, 0.5, 2)
        arrows = {}
        for label, dx, dy in (("←", -1, 0), ("→", 1, 0), ("↑", 0, -1), ("↓", 0, 1)):
            widget = self.dock_button(label, lambda dx=dx, dy=dy: self.apply_transform(
                transforms.move_by, dx * self.nudge.value(), dy * self.nudge.value()))
            widget.setAccessibleName({"←": "Nudge left", "→": "Nudge right", "↑": "Nudge up", "↓": "Nudge down"}[label])
            arrows[label] = widget
        panel.row(*arrows.values())
        self.move_by_x = QDoubleSpinBox(decimals=2, minimum=-1000, maximum=1000, singleStep=1)
        self.move_by_y = QDoubleSpinBox(decimals=2, minimum=-1000, maximum=1000, singleStep=1)
        for spin, name in ((self.move_by_x, "Move by X (mm)"), (self.move_by_y, "Move by Y (mm)")):
            spin.setAccessibleName(name)
        self.move_by_button = self.dock_button("Move By", lambda: self.apply_transform(
            transforms.move_by, self.move_by_x.value(), self.move_by_y.value()))
        panel.row(self.move_by_x, self.move_by_y, self.move_by_button)

        panel.section("Rotate")
        self.rotate_buttons = self.text_button_row(panel, *(
            (f"{value:+g}°", lambda value=value: self.apply_transform(
                transforms.rotate_by, value, self.canvas.rotation_center)) for value in (-90, -45, 45, 90, 180)),
            columns=5)
        self.rotate_by = QDoubleSpinBox(decimals=2, minimum=-360, maximum=360, singleStep=5)
        self.rotate_by.setAccessibleName("Rotate By (°)")
        self.rotate_by_button = self.dock_button("Rotate By", lambda: self.apply_transform(
            transforms.rotate_by, self.rotate_by.value(), self.canvas.rotation_center))
        panel.row(self.rotate_by, self.rotate_by_button)
        self.center_check = QCheckBox("Center of rotation (O)")
        self.center_check.setToolTip("Draggable rotation pivot crosshair")
        self.center_check.toggled.connect(self.canvas.set_rotation_center)
        panel.row(self.center_check)
        scale = panel.form("Scale")
        self.scale_buttons = self.text_button_row(panel, *(
            (f"{value}%", lambda value=value: self.apply_transform(transforms.scale_by, value))
            for value in (50, 90, 110, 200)))
        self.scale_percent = QDoubleSpinBox(decimals=1, minimum=1, maximum=1000, singleStep=5, value=100, suffix=" %")
        self.scale_percent.setAccessibleName("Scale (%)")
        self.scale_button = self.dock_button("Scale", lambda: self.apply_transform(
            transforms.scale_by, self.scale_percent.value()))
        panel.row(self.scale_percent, self.scale_button)
        del scale

        shear = panel.form("Shear")
        self.shear_h = shear.number("Horizontal (°)", 0, -80, 80, 1, 1)
        self.shear_v = shear.number("Vertical (°)", 0, -80, 80, 1, 1)
        self.shear_button = self.dock_button("Shear", lambda: self.apply_transform(
            transforms.shear, self.shear_h.value(), self.shear_v.value()))
        presets = self.text_button_row(panel, *(
            (label, lambda h=h, v=v: self.apply_transform(transforms.shear, h, v))
            for label, h, v in (("H −15°", -15, 0), ("H +15°", 15, 0), ("V −15°", 0, -15), ("V +15°", 0, 15))))
        panel.row(self.shear_button)
        self.shear_buttons = presets

    def set_rotation_origin(self, x, y, menu=None):
        """A pick on the Reference point grid sets rotation pivot and the X/Y reference point."""
        if menu is not None:
            menu.close()
        self.reference = round(y * 2) * 3 + round(x * 2)
        selection = self.selection()
        if selection:
            self.center_check.setChecked(True)
            self.canvas.rotation_center = model.reference_point(self.project.shapes, selection, self.reference)
            self.canvas.redraw()
        self.refresh_selection()

    def align_panel(self, panel):
        self.alignment_buttons = {}
        for icons in ALIGNMENT_ROWS:
            buttons = {icon.name: self.small_button(icon, lambda option=icon.name: self.align_objects(option))
                       for icon in icons}
            self.alignment_buttons.update(buttons)
            panel.row(*buttons.values())
        self.align_to_choice = panel.form().choice(
            "Align To", {choice: choice for choice in model.ALIGN_TO}, self.align_to,
            lambda: self.set_align_to(self.align_to_choice.currentData()))
        self.align_to_choice.setToolTip("Single selection aligns to page.")

    def add_align_to_actions(self, menu):
        """Add Align to Selection / Align to Page checkable actions to a menu."""
        group = QActionGroup(menu)
        for choice in model.ALIGN_TO:
            action = menu.addAction(f"Align to {choice}")
            action.setCheckable(True)
            action.setChecked(choice == self.align_to)
            action.setData(choice)
            action.triggered.connect(lambda _checked=False, choice=choice: self.set_align_to(choice))
            group.addAction(action)
            self.align_to_actions.append(action)

    def set_align_to(self, choice):
        if self.loading or choice not in model.ALIGN_TO:
            return
        self.align_to = choice
        self.refresh_selection()

    def set_reference(self, index):
        """Set the reference point for X, Y, and typed sizes without moving the rotation center."""
        self.reference = index
        self.origin_grid.select((index % 3) / 2, (index // 3) / 2)
        self.refresh_selection()

    def replicate_panel(self, panel):
        # One method at a time: a choice at the top shows only its settings.
        method = panel.form()
        self.replicate_method = method.choice("Method", {"preset": "Preset", "grid": "Grid",
                                                         "direction": "In a direction", "path": "Along a path"})
        start = panel.layout_.count()
        gap = panel.form()
        self.replicate_gap = gap.number("Spacing (mm)", 1, 0, 1000, 0.5, 2)
        # Studio's presets, from the list GTK uses too, in one picker rather
        # than a wall of buttons.
        presets = panel.form()
        labels = [name for name, *_ in transforms.REPLICATE_PRESETS] + ["Fill Page"]
        self.replicate_preset = presets.choice("Preset", {label: label for label in labels})
        self.preset_button = self.dock_button("Apply Preset", self.apply_replicate_preset)
        panel.row(self.preset_button)
        bodies = {"preset": self.gather_body(panel, start)}

        start = panel.layout_.count()
        grid = panel.form()
        self.columns = grid.number("Columns", 2, 1, 32)
        self.rows = grid.number("Rows", 2, 1, 32)
        self.x_gap = grid.number("Column spacing (mm)", 2, 0, 1000, 0.1, 2)
        self.y_gap = grid.number("Row spacing (mm)", 2, 0, 1000, 0.1, 2)
        self.replicate_button = self.dock_button("Replicate", self.replicate_from_panel)
        panel.row(self.replicate_button)
        bodies["grid"] = self.gather_body(panel, start)

        start = panel.layout_.count()
        advanced = panel.form()
        self.copies = advanced.number("Copies", 3, 1, 100)
        self.copy_gap = advanced.number("Distance (mm)", 2, 0, 1000, 0.5, 2)
        self.copy_angle = advanced.number("Direction (°)", 0, -360, 360, 15, 1)
        self.copy_angle.setToolTip("0° is right; 90° is down.")
        self.direction_button = self.dock_button("Replicate in Direction",
                                                 lambda: self.apply_replicate("direction"))
        panel.row(self.direction_button)
        bodies["direction"] = self.gather_body(panel, start)

        start = panel.layout_.count()
        along = panel.form()
        self.path_copies = along.number("Copies", 6, 1, 200)
        self.path_rotate = along.check("Turn to follow the path", True)
        self.path_button = self.dock_button("Place on Path", self.place_on_path)
        self.path_button.setToolTip("Select object, then Shift-click path.")
        panel.row(self.path_button)
        bodies["path"] = self.gather_body(panel, start)
        self.replicate_bodies = bodies

        def show_method():
            for key, body in bodies.items():
                body.setVisible(key == self.replicate_method.currentData())
            dialog = self.window()
            if panel.window() is not dialog:
                Inspector.fit_window(panel.window())

        self.replicate_method.currentIndexChanged.connect(lambda _index: show_method())
        show_method()
        self.replicate_preview = self.preview_check(panel, (
            self.replicate_method, self.replicate_gap, self.replicate_preset, self.columns, self.rows, self.x_gap,
            self.y_gap, self.copies, self.copy_gap, self.copy_angle, self.path_copies, self.path_rotate))

    def preview_check(self, panel, fields):
        """The window's "Show preview" box; any change to `fields` redraws the
        dashed preview of the result."""
        form = panel.form()
        check = form.check(design_tools.PREVIEW_LABEL, True, self.canvas.redraw)
        for field in fields:
            signal = (field.toggled if isinstance(field, QAbstractButton) else
                      field.currentIndexChanged if isinstance(field, QComboBox) else field.valueChanged)
            signal.connect(lambda *_: self.canvas.redraw())
        return check

    def modify_panel(self, panel):
        self.modify_hint = styled_label(design_tools.PATH_OPERATION_HINT, role="caption")
        self.modify_hint.setWordWrap(True)
        panel.layout_.addWidget(self.modify_hint)
        self.modify_buttons = {}
        labels = (*model.PATH_OPERATIONS, "Detach Lines")
        made = self.text_button_row(panel, *(
            (name, lambda name=name: self.modify_shapes(name)) for name in labels), columns=2)
        self.modify_buttons.update(made)

    def offset_panel(self, panel):
        form = panel.form()
        self.offset_distance = form.number("Distance (mm)", 1, -20, 20, 0.1, 2)
        self.offset_distance.setToolTip("Positive: outer offset; negative: inner offset.")
        self.offset_join = form.choice("Corners", {"corner": "Corner", "round": "Round"})
        self.offset_button = self.dock_button("Apply Offset", self.offset_from_panel)
        self.internal_offset_button = self.dock_button("Internal Offset", lambda: self.offset_from_panel(internal=True))
        panel.row(self.offset_button, self.internal_offset_button)
        self.offset_preview = self.preview_check(panel, (self.offset_distance, self.offset_join))

    def rhinestone_panel(self, panel):
        qt_rhinestone.build(self, panel)

    def emboss_panel(self, panel):
        qt_emboss.build(self, panel)

    def warp_panel(self, panel):
        hint = styled_label(design_tools.WARP_HINT, role="caption")
        hint.setWordWrap(True)
        panel.layout_.addWidget(hint)
        form = panel.form()
        self.warp_style = form.choice("Style", warp.STYLES)
        self.warp_amount = form.number("Amount (%)", warp.DEFAULT_AMOUNT, -100, 100, 5, 0, slider=True)
        self.warp_button = self.dock_button("Apply Warp", self.warp_from_panel)
        panel.row(self.warp_button)
        self.warp_preview = self.preview_check(panel, (self.warp_style, self.warp_amount))

    def warp_from_panel(self):
        function, args, kwargs = self.operation_call("warp")
        self.hold_preview()
        self.apply_transform(function, *args, **kwargs)

    @staticmethod
    def hidden_until_image(panel, hint):
        """Until an image is selected a panel is one line: the controls
        built after this call are moved into a body that stays hidden."""
        label = styled_label(hint, role="caption")
        label.setWordWrap(True)
        panel.layout_.addWidget(label)
        return label, panel.layout_.count()

    @staticmethod
    def gather_body(panel, start):
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(panel.layout_.spacing())
        while panel.layout_.count() > start:
            widget = panel.layout_.takeAt(start).widget()
            if widget is not None:
                column.addWidget(widget)
        panel.layout_.addWidget(body)
        body.hide()
        return body

    def trace_panel(self, panel):
        self.trace_hint, start = self.hidden_until_image(panel, design_tools.TRACE_HINT)
        self.trace_area_button = self.dock_button("Select Trace Area", self.canvas.begin_trace_area)
        self.trace_area_clear = self.dock_button("Whole Image", self.clear_trace_area)
        panel.row(self.trace_area_button, self.trace_area_clear)
        form = panel.form()
        self.trace_threshold = form.number("Threshold", 128, 1, 254, 1, 0, self.canvas.redraw, slider=True)
        self.trace_high_pass = form.check("High pass filter", changed=self.canvas.redraw)
        self.trace_smoothing = form.number("Scale (smoothing)", 0, 0, 10, 0.5, 1, self.canvas.redraw)
        self.trace_preview = form.check("Show trace preview", True, self.canvas.redraw)
        self.trace_styles = self.text_button_row(panel, *(
            (style, lambda style=style: self.trace_image(style))
            for style in ("Trace", "Trace Outer Edge", "Trace and Detach")), columns=2)
        self.trace_button = self.dock_button("Trace and Bleed…", self.trace_sticker)
        self.trace_button.setToolTip("Create cut outline and print bleed")
        panel.row(self.trace_button)
        self.trace_body = self.gather_body(panel, start)

    def effects_panel(self, panel):
        """Studio's Image Effects: changes to how a placed image looks and
        prints, kept as settings so the original is never altered."""
        self.effects_hint, start = self.hidden_until_image(panel, design_tools.EFFECTS_HINT)
        panel.layout_.addWidget(styled_label(design_tools.EFFECTS_NOTE, role="caption"))
        form = panel.form()
        self.effect_fields = {}
        for field, label, low, high in IMAGE_EFFECTS:
            spin = form.number(label, 0, low, high, 5, 0, lambda field=field: self.change_effect(field), slider=True)
            spin.slider.sliderPressed.connect(lambda: setattr(self, "_effect_drag", (None, ())))
            spin.slider.sliderReleased.connect(lambda: setattr(self, "_effect_drag", None))
            self.effect_fields[field] = spin
        self.effects_reset = self.dock_button("Reset Effects", self.reset_effects)
        panel.row(self.effects_reset)
        self.image_trace_button = self.dock_button("Trace…", lambda: self.dock.open("trace"))
        self.image_bleed_button = self.dock_button("Trace and Bleed…", self.trace_sticker)
        panel.row(self.image_trace_button, self.image_bleed_button)
        self.effects_body = self.gather_body(panel, start)

    def change_effect(self, field):
        selection = self.selection()
        if self.refreshing_effects or len(selection) != 1 or not self.project.shapes[selection[0]].sticker:
            return
        index = selection[0]
        # One drag is one undo step: each value replaces the one before it, unless something
        # else changed the design or the selection since.
        dragging = self._effect_drag is not None
        dragged = (dragging and self.history.current is self._effect_drag[0]
                   and self._effect_drag[1] == tuple(selection))
        if dragged:
            self.history.current = self.history.past.pop()
        shape = self.project.shapes[index]
        sticker = replace(shape.sticker, **{field: int(self.effect_fields[field].value())})
        if sticker != shape.sticker:
            shapes = list(self.project.shapes)
            shapes[index] = replace(shape, sticker=sticker)
            self.commit_shapes(shapes, (index,))
            if dragging:
                self._effect_drag = (self.history.current, tuple(selection))
        elif dragged:
            self.refresh((index,))      # dragged back to where it started
            self._effect_drag = (None, ())

    def reset_effects(self):
        selection = self.selection()
        if len(selection) == 1 and self.project.shapes[selection[0]].sticker:
            index, shape = selection[0], self.project.shapes[selection[0]]
            shapes = list(self.project.shapes)
            shapes[index] = replace(shape, sticker=replace(shape.sticker, brightness=0, contrast=0,
                                                           saturation=0, hue=0))
            self.commit_shapes(shapes, (index,))

    def nesting_panel(self, panel):
        form = panel.form()
        self.nest_area = form.choice("Nest in", transforms.NEST_AREAS)
        self.nest_area.setToolTip("Front-most selected shape is the nest area.")
        self.nest_rotations = form.choice("Rotations", transforms.NEST_ROTATIONS, 4)
        self.nest_padding = form.number("Padding (mm)", 1, 0, 50, 0.5, 2)
        self.nest_interlock = form.check(transforms.INTERLOCK_LABEL, False, self.canvas.redraw)
        self.nest_interlock.setToolTip(transforms.INTERLOCK_TIP)
        self.nest_button = self.dock_button("Nest", self.nest_selection)
        panel.row(self.nest_button)
        self.nest_preview = self.preview_check(panel, (self.nest_area, self.nest_rotations, self.nest_padding))

    def grid_panel(self, panel):
        form = panel.form()
        self.grid_check = form.check("Show grid", self.show_grid.isChecked(), lambda: self.show_grid.setChecked(
            self.grid_check.isChecked()))
        self.show_grid.toggled.connect(self.grid_check.setChecked)
        self.spacing = form.number("Spacing (mm)", 5, 0.5, 100, 0.5, 2, self.canvas.redraw)
        self.grid_divisions = form.number("Divisions", 1, 1, 10, 1, 0, self.canvas.redraw)
        self.grid_style = form.choice("Style", {"square": "Square", "isometric": "Isometric"},
                                      changed=self.canvas.redraw)
        self.grid_color = ColorSwatch("Grid color", allow_pick=False)
        self.grid_color.set_color("#dce1e5")
        self.grid_color.picked.connect(lambda _value: self.canvas.redraw())
        form.addRow("Color", self.grid_color)
        # Spacing matters while the grid shows or snapping uses it; style and
        # color only while it shows.
        def show_grid_settings(*_args):
            shown, snapping = self.show_grid.isChecked(), self.snap.isChecked()
            for widget in (self.spacing, self.grid_divisions):
                form.setRowVisible(widget, shown or snapping)
            for widget in (self.grid_style, self.grid_color):
                form.setRowVisible(widget, shown)

        self.show_grid.toggled.connect(show_grid_settings)
        self.snap.toggled.connect(show_grid_settings)
        show_grid_settings()
        self.snap_check = form.check("Snap to grid", self.snap.isChecked(),
                                     lambda: self.snap.setChecked(self.snap_check.isChecked()))
        self.snap.toggled.connect(self.snap_check.setChecked)
        self.smart_snap_check = form.check("Smart snapping", self.smart_snap.isChecked(),
                                           lambda: self.smart_snap.setChecked(self.smart_snap_check.isChecked()))
        self.smart_snap.toggled.connect(self.smart_snap_check.setChecked)
        self.ruler_check = form.check("Rulers", self.rulers.isChecked(),
                                      lambda: self.rulers.setChecked(self.ruler_check.isChecked()))
        self.rulers.toggled.connect(self.ruler_check.setChecked)
        self.guides_check = form.check("Guides", self.show_guides.isChecked(),
                                       lambda: self.show_guides.setChecked(self.guides_check.isChecked()))
        self.show_guides.toggled.connect(self.guides_check.setChecked)
        self.crosshair_check = form.check("Crosshairs", self.crosshairs.isChecked(),
                                          lambda: self.crosshairs.setChecked(self.crosshair_check.isChecked()))
        self.crosshairs.toggled.connect(self.crosshair_check.setChecked)
        self.mat_check = form.check("Cutting mat", self.show_mat.isChecked(),
                                    lambda: self.show_mat.setChecked(self.mat_check.isChecked()))
        self.show_mat.toggled.connect(self.mat_check.setChecked)
        self.print_border_check = form.check("Print border", self.print_border.isChecked(),
                                             lambda: self.print_border.setChecked(self.print_border_check.isChecked()))
        self.print_border.toggled.connect(self.print_border_check.setChecked)
        self.cut_border_check = form.check("Cut border", self.cut_border.isChecked(),
                                           lambda: self.cut_border.setChecked(self.cut_border_check.isChecked()))
        self.cut_border.toggled.connect(self.cut_border_check.setChecked)

    # ---- chapter 06 actions ------------------------------------------------------
    def cut_area(self):
        """The area the cutter can reach on this page: Studio's cut area."""
        return transforms.cut_area(self.project, self.device)

    def operation_call(self, key):
        """The operation a window applies with its current settings, as
        (function, args, kwargs) taking (shapes, selection) first. Apply and
        the canvas preview both run it, so the preview shows the result."""
        if key == "offset":
            return model.offset_copies, (self.offset_distance.value(), self.offset_join.currentData()), {}
        if key == "warp":
            return warp.warp_selection, (self.warp_style.currentData(), self.warp_amount.value()), {}
        if key == "rhinestone":
            return qt_rhinestone.call(self)
        if key == "emboss":
            return qt_emboss.call(self)
        if key == "nesting":
            return transforms.nest_selection, (self.nest_area.currentData(), self.cut_area()), {
                "padding": self.nest_padding.value(), "rotations": self.nest_rotations.currentData(),
                "interlock": self.nest_interlock.isChecked(),
                "page": (self.project.width, self.project.height), "layers": self.project.layers}
        return self.replicate_call(self.replicate_method.currentData()) if key == "replicate" else None

    def replicate_call(self, method):
        if method == "preset":
            label = self.replicate_preset.currentData()
            if label == "Fill Page":
                return transforms.fill_page, (self.cut_area(), self.replicate_gap.value()), {}
            return transforms.replicate_preset, (label, self.replicate_gap.value()), {}
        if method == "grid":
            return model.replicate, (self.columns.value(), self.rows.value(), self.x_gap.value(),
                                     self.y_gap.value()), {}
        if method == "direction":
            return transforms.replicate_direction, (self.copies.value(), self.copy_gap.value(),
                                                    self.copy_angle.value()), {}
        selection = self.selection()
        if len(selection) < 2:
            return None
        return transforms.along_path, (self.path_index(selection), self.path_copies.value()), {
            "rotate": self.path_rotate.isChecked()}

    def path_index(self, selection):
        return self.canvas.last_selected if self.canvas.last_selected in selection else selection[-1]

    def preview_state(self):
        """What the active Offset, Warp, Replicate or Nest panel would run now, or None."""
        key = self.dock.active_tool_panel()
        check = {"offset": "offset_preview", "warp": "warp_preview", "replicate": "replicate_preview",
                 "nesting": "nest_preview", "rhinestone": "stone_preview",
                 "emboss": "emboss_preview"}.get(key)
        selection = tuple(self.selection())
        if not (check and getattr(self, check).isChecked() and selection):
            return None
        call = self.operation_call(key)
        return None if call is None else (key, call, selection)

    def hold_preview(self):
        """Called before Apply: once it changes the design, show no preview
        until a setting or the selection changes."""
        self._preview_armed = self.project.shapes

    def preview(self):
        """The shapes the open Offset, Warp, Replicate or Nest window would add or
        move, drawn dashed on the canvas. Never part of the project."""
        state = self.preview_state()
        if state is None:
            return ()
        shapes = self.project.shapes
        armed = getattr(self, "_preview_armed", None)
        if armed is not None:
            self._preview_armed = None
            if armed is not shapes:
                self._preview_hold = (shapes, state)
        hold = getattr(self, "_preview_hold", None)
        if hold and hold[0] is shapes and hold[1] == state:
            return ()
        key, call, selection = state
        cached = getattr(self, "_preview_cache", None)
        if cached and cached[0] is shapes and cached[1] == state:
            return cached[2]
        function, args, kwargs = call
        try:
            made = model.preview_shapes(shapes, model.operation_shapes(function(shapes, selection, *args, **kwargs)))
        except ValueError:
            made = ()
        self._preview_cache = (shapes, state, made)
        return made

    def apply_replicate_preset(self):
        self.apply_replicate("preset")

    def apply_replicate(self, method):
        function, args, kwargs = self.replicate_call(method)
        self.hold_preview()
        self.apply_transform(function, *args, **kwargs)

    def place_on_path(self):
        selection = self.selection()
        if len(selection) < 2:
            self.message("Select the object first, then Shift-click the target path.")
            return
        self.hold_preview()
        self.apply_transform(transforms.along_path, self.path_index(selection), self.path_copies.value(),
                             rotate=self.path_rotate.isChecked())

    def nest_selection(self):
        function, args, kwargs = self.operation_call("nesting")
        try:
            out, placed, left = function(self.project.shapes, self.selection(), *args, **kwargs)
        except ValueError as error:
            self.message(str(error))
            return
        self.hold_preview()
        self.commit_shapes(out, placed)
        self.message(transforms.nest_report(placed, left))

    def clear_trace_area(self):
        self.canvas.trace_area = None
        self.canvas.redraw()

    def trace_image(self, style):
        selection = self.selection()
        shape = self.project.shapes[selection[0]] if len(selection) == 1 else None
        if not shape or not shape.sticker:
            self.message("Select one placed image to trace.")
            return
        try:
            shapes, made = sticker_trace.apply_trace(
                self.project.shapes, selection[0], style=style, area=self.canvas.trace_area,
                threshold=self.trace_threshold.value(), high_pass=self.trace_high_pass.isChecked(),
                smoothing=self.trace_smoothing.value(), styled=self.styled)
        except ValueError as error:
            self.message(str(error))
            return
        self.canvas.trace_area = None
        self.commit_shapes(shapes, made)
        cut_unit = "cut line" if len(made) == 1 else "cut lines"
        self.message(f"{style}: created {len(made)} {cut_unit}.")

    def objects_pane(self):
        pane = QFrame()
        pane.setObjectName("designObjectsPane")
        pane.setAccessibleName("Layers")
        pane.setMinimumHeight(120)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 0, 0)
        header.setSpacing(4)
        # The Layers tab names the pane; as in Illustrator, one panel holds the
        # layers with their objects nested in them.
        header.addStretch(1)
        # Labeled, so the button that makes layers stands out among the icon-only ones.
        self.new_layer_button = ribbon_button(COMMAND_ICONS["new_layer"], lambda: self.change_layers(self.new_layer),
                                              tip="New Layer")
        header.addWidget(self.new_layer_button)

        options = DesignIconButton(COMMAND_ICONS["more"], size=28, icon_size=16)
        menu = QMenu(options)
        self.group_button = self.command("Group", self.group)
        self.ungroup_button = self.command("Ungroup", lambda: self.group(release=True))
        self.objects_rename = menu.addAction("Rename…", self.begin_inline_rename)
        self.objects_visibility = menu.addAction("Hide", self.toggle_selected_visibility)
        self.objects_lock = menu.addAction("Lock", self.toggle_lock)
        self.objects_toggle_group = menu.addAction("Collapse Group", self.toggle_selected_group)
        menu.addSeparator()
        self.objects_duplicate = menu.addAction("Duplicate", self.duplicate)
        self.objects_delete = menu.addAction("Delete", self.delete)
        menu.addSeparator()
        menu.addActions([self.group_button, self.ungroup_button])
        menu.addSeparator()
        self.forward_action = self.command("Bring Forward", lambda: self.reorder(1))
        self.backward_action = self.command("Send Backward", lambda: self.reorder(-1))
        menu.addActions([self.forward_action, self.backward_action])
        menu.addSeparator()
        menu.addAction("Layer Options…", lambda: self.open_layer_options())
        menu.addAction("Move Selection to Current Layer", self.move_selection_to_layer)
        menu.addAction("Delete Layer", self.delete_layer)
        options.setMenu(menu)
        options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        header.addWidget(options)
        layout.addLayout(header)
        self.objects = ObjectsList()
        self.layer_options_dialog()
        self.objects.reordered.connect(self.reorder_objects)
        self.objects.layer_dropped.connect(self.drop_on_layer)
        self.objects.eye_clicked.connect(self.toggle_item_visibility)
        self.objects.lock_clicked.connect(self.toggle_item_lock)
        self.objects.disclosure_clicked.connect(self.disclose_item)
        self.objects.inline_renamed.connect(self.commit_inline_rename)
        self.objects.setIconSize(QSize(16, 16))
        self.objects.setAccessibleName("Object list")
        self.objects.setProperty("role", "designObjects")
        self.objects.setMinimumHeight(60)
        self.objects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.objects.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.objects.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.objects.itemSelectionChanged.connect(self.refresh_selection)
        self.objects.itemChanged.connect(self.change_object_visibility)
        self.objects.itemDoubleClicked.connect(self.activate_object_item)
        rename_shortcut = QAction("Rename Object", self.objects)
        rename_shortcut.setShortcut(QKeySequence("F2"))
        rename_shortcut.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        rename_shortcut.triggered.connect(lambda _checked=False: self.begin_inline_rename())
        self.objects.addAction(rename_shortcut)
        self.objects.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.objects.customContextMenuRequested.connect(lambda at: self.open_objects_menu(at, menu))
        empty = styled_label("No objects.", role="caption")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.object_list = QStackedWidget()
        self.object_list.addWidget(self.objects)
        self.object_list.addWidget(empty)
        layout.addWidget(self.object_list, 1)

        pane.setMinimumHeight(120)
        return pane

    LAYER_OVERRIDE_LABELS = {"force": "Force", "speed": "Speed", "depth": "Blade depth", "passes": "Passes"}

    def layer_options_dialog(self):
        """Illustrator's Layer Options for the current layer: its name, the
        material it cuts with, tool holder, cut on/off, lock and overrides.
        A double-click on a layer opens it, as does the panel's menu."""
        self.current_layer = None
        # Illustrator's Layer Options: the chosen layer's settings in a window of their own,
        # so the Objects pane never squeezes them (a double-click on a layer opens it too).
        details = self.layer_details = QDialog(self)
        details.setWindowTitle("Layer Options")
        form = QFormLayout(details)
        self.layer_name = QLineEdit()
        self.layer_name.setAccessibleName("Layer name")
        self.layer_name.editingFinished.connect(lambda: self.edit_layer(name=self.layer_name.text()))
        form.addRow("Name", self.layer_name)
        self.layer_color = QComboBox()
        self.layer_color.setAccessibleName("Layer color")
        for label, value in model.LAYER_COLORS:
            self.layer_color.addItem(self.swatch_icon(value), label, value)
        self.layer_color.currentIndexChanged.connect(lambda _i: self.edit_layer(color=self.layer_color.currentData()))
        form.addRow("Color", self.layer_color)
        self.layer_material = QComboBox()
        self.layer_material.setAccessibleName("Layer material")
        self.layer_material.addItem("Current Send settings", "")
        # The materials saved for this Design's cutter; Send flags one another cutter lacks.
        for name in sorted(presets.all_presets(self.device.name)):
            self.layer_material.addItem(name, name)
        self.layer_material.currentIndexChanged.connect(
            lambda _i: self.edit_layer(material=self.layer_material.currentData()))
        form.addRow("Material", self.layer_material)
        self.layer_holder = QComboBox()
        self.layer_holder.setAccessibleName("Layer tool holder")
        for label, slot in (("From material", None), ("1", 1), ("2", 2)):
            self.layer_holder.addItem(label, slot)
        self.layer_holder.currentIndexChanged.connect(
            lambda _i: self.edit_layer(holder=self.layer_holder.currentData()))
        form.addRow("Tool Holder", self.layer_holder)
        self.layer_cut = QCheckBox("Cut this layer")
        self.layer_cut.toggled.connect(lambda on: self.edit_layer(cut=on))
        self.layer_lock = QCheckBox("Lock this layer")
        self.layer_lock.toggled.connect(lambda on: self.edit_layer(locked=on))
        flags = QHBoxLayout()
        flags.addWidget(self.layer_cut)
        flags.addWidget(self.layer_lock)
        form.addRow(flags)
        self.layer_cut_edge = QCheckBox("Cut Edge")
        self.layer_cut_edge.setToolTip(LAYER_HELP["cut_edge"])
        self.layer_cut_edge.toggled.connect(lambda on: self.edit_layer(cut_edge=on))
        self.layer_pause = QCheckBox("Pause after cutting")
        self.layer_pause.setToolTip(LAYER_HELP["pause_after"])
        self.layer_pause.toggled.connect(lambda on: self.edit_layer(pause_after=on))
        cutting = QHBoxLayout()
        cutting.addWidget(self.layer_cut_edge)
        cutting.addWidget(self.layer_pause)
        form.addRow(cutting)
        self.layer_overrides = {}
        for field, label in self.LAYER_OVERRIDE_LABELS.items():
            low, high = model.LAYER_OVERRIDES[field]
            use = QCheckBox(label)
            use.setToolTip(f"Override material {label.lower()} for this layer.")
            value = QSpinBox()
            value.setRange(low, high)
            value.setKeyboardTracking(False)
            value.setAccessibleName(f"Layer {label.lower()}")
            use.toggled.connect(lambda _on: self.edit_layer(overrides=self.layer_override_values()))
            value.valueChanged.connect(lambda _v: self.edit_layer(overrides=self.layer_override_values()))
            form.addRow(use, value)
            self.layer_overrides[field] = (use, value)
        actions_row = QHBoxLayout()
        for label, tip, step in (("Up", "Cut this layer earlier", -1), ("Down", "Cut this layer later", 1)):
            shift = button(label, lambda s=step: self.change_layers(lambda p: model.move_layer(p, self.current_layer, s)))
            shift.setToolTip(tip)
            actions_row.addWidget(shift)
        actions_row.addStretch(1)
        remove = button("Delete Layer", self.delete_layer, role="destructive")
        remove.setToolTip("Delete layer and its objects")
        actions_row.addWidget(remove)
        form.addRow(actions_row)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(details.hide)
        form.addRow(close)
        details.setVisible(False)

    def new_layer(self, project):
        project, self.current_layer = model.add_layer(project)
        return project

    def change_layers(self, change):
        """Apply a layer edit as one undoable step, or say why it was refused."""
        try:
            project = change(self.project)
        except ValueError as error:
            self.message(str(error), level="warning")
            self.load_layer_options()
            return
        old = self.project
        self.history.commit(project)
        self.refresh(model.kept_selection(old, project, self.selection()))

    def edit_layer(self, **changes):
        if self.current_layer is None or self.loading:  # signals fire while the list is still being built
            return
        if "name" in changes:
            changes["name"] = changes["name"].strip()
            if changes["name"] == self.current_layer:
                return
        old = self.current_layer

        def change(project):
            project = model.update_layer(project, old, **changes)
            self.current_layer = changes.get("name", old)
            return project
        self.change_layers(change)

    def layer_override_values(self):
        return tuple((field, value.value()) for field, (use, value) in self.layer_overrides.items() if use.isChecked())

    def move_selection_to_layer(self):
        indices = self.selection()
        if self.current_layer is None or not indices:
            self.message("Select objects and a layer first.", level="warning")
            return
        if self.refuse_locked(indices):
            return
        if refusal := model.layer_refusal(self.project, self.current_layer):
            self.message(refusal, level="warning")
            return
        self.change_layers(lambda p: model.move_to_layer(p, indices, self.current_layer))

    def open_layer_options(self, name=None):
        if name is not None:
            self.set_current_layer(name)
        if self.current_layer is None:
            self.message("Choose a layer first.", level="warning")
            return
        self.load_layer_options()
        self.layer_details.show()
        self.layer_details.raise_()

    def set_current_layer(self, name):
        """The layer new objects go on, marked in the panel as Illustrator marks it."""
        if name == self.current_layer:
            return
        self.current_layer = name
        self.objects.current_layer = name
        self.objects.viewport().update()
        self.load_layer_options()

    def delete_layer(self):
        name = self.current_layer
        count = sum(model.layer_of(self.project, shape) == name for shape in self.project.shapes)
        self.change_layers(lambda p: model.remove_layer(p, name))
        if name not in {layer.name for layer in model.layer_list(self.project)}:
            self.message(f"Deleted {name} and its {count} object{'s' if count != 1 else ''}. Undo restores them.")

    @staticmethod
    def swatch_icon(color):
        pixmap = QPixmap(14, 14)
        pixmap.fill(QColor(color))
        return QIcon(pixmap)

    def refresh_layer_materials(self):
        """Reload available material presets for the current cutter when they changed."""
        names = tuple(sorted(presets.all_presets(self.device.name),
                             key=lambda name: (name != presets.STARTING_NAME, name.lower())))
        if getattr(self, "_layer_material_names", None) != names:
            self._layer_material_names = names
            self.layer_material.clear()
            self.layer_material.addItem("Current Send settings", "")
            for name in names:
                self.layer_material.addItem(name, name)
        wanted_holders = (None, 1, 2) if self.device.two_tools else (None, 1)
        if getattr(self, "_layer_holder_choices", None) != wanted_holders:
            self._layer_holder_choices = wanted_holders
            self.layer_holder.clear()
            self.layer_holder.addItem("From material", None)
            self.layer_holder.addItem("1", 1)
            if self.device.two_tools:
                self.layer_holder.addItem("2", 2)

    def load_layer_options(self):
        """Fill Layer Options from the current layer."""
        current = next((layer for layer in model.layer_list(self.project) if layer.name == self.current_layer), None)
        if current is None:
            self.layer_details.hide()
            return
        prev, self.loading = self.loading, True
        try:
            self.refresh_layer_materials()
            self.layer_details.setWindowTitle(f"Layer Options: {current.name}")
            self.layer_name.setText(current.name)
            color = model.layer_color(current)
            if self.layer_color.findData(color) < 0:   # from a file: show it as it is
                self.layer_color.addItem(self.swatch_icon(color), f"Custom ({color})", color)
            self.layer_color.setCurrentIndex(self.layer_color.findData(color))
            if current.material and self.layer_material.findData(current.material) < 0:
                self.layer_material.addItem(f"{current.material} (not saved here)", current.material)
            self.layer_material.setCurrentIndex(max(0, self.layer_material.findData(current.material)))
            if current.holder is not None and self.layer_holder.findData(current.holder) < 0:
                self.layer_holder.addItem(f"{current.holder} (not on this cutter)", current.holder)
            self.layer_holder.setCurrentIndex(max(0, self.layer_holder.findData(current.holder)))
            self.layer_cut.setChecked(current.cut)
            self.layer_lock.setChecked(current.locked)
            self.layer_cut_edge.setChecked(current.cut_edge)
            self.layer_pause.setChecked(current.pause_after)
            chosen = dict(current.overrides)
            for field, (use, value) in self.layer_overrides.items():
                use.setChecked(field in chosen)
                value.setEnabled(field in chosen)
                if field in chosen:
                    value.setValue(chosen[field])
        finally:
            self.loading = prev

    def color_field(self, form, label, channel):
        swatch = ColorSwatch(label)
        swatch.picked.connect(lambda value: self.change_selected(**{channel: value}))
        swatch.pick_from_canvas.connect(lambda: self.canvas.sample_color(channel))
        form.addRow("Color", swatch)
        return swatch

    def build_design_menus(self, file_actions):
        def command(menu, label, callback, shortcut=None, *, canvas=False):
            action = menu.addAction(label)
            action.triggered.connect(lambda checked=False: callback())
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
                if canvas:
                    action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
                    self.canvas.addAction(action)
                    # Also allow object shortcuts while focused on the Layers list (not while inline-renaming).
                    self.objects.addAction(action)
                else:
                    action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                    self.addAction(action)
            return action

        new, open_file, save, save_as, import_art, close_tab = file_actions

        def keyed(action, *keys):
            """Give an action its keys, live while the focus is anywhere in Design."""
            action.setShortcuts([QKeySequence(key) for key in keys])
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
            return action

        # The Craft apps' menu bar: File, Edit, Object, Type, Select, Effect,
        # Cutter (their Machine; the main window adds it before View), View,
        # Window, Help. Keys follow Silhouette Studio where it has one, else
        # Illustrator.
        self.file_menu = files = self.menu_bar.addMenu("&File")
        files.addActions((new, open_file))
        self.recent_menu = files.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self.fill_recent_menu)
        self.fill_recent_menu()
        files.addSeparator()
        files.addActions((save, save_as))
        self.save_selection_action = command(files, "Save Selection…", self.save_selection)
        files.addSeparator()
        files.addAction(import_art)
        command(files, "Place Image…", self.place_sticker)
        command(files, "Import PixScan Photo…", self.import_pixscan)
        command(files, "Library…", self.open_library)
        files.addSeparator()
        command(files, "Page Setup…", self.open_page_setup, "Ctrl+F1")
        files.addSeparator()
        self.export_action = command(files, "Export Print && Cut…", self.export_stickers)
        command(files, "Tile Design…", self.open_tiles)
        command(files, "Export Studio3 File…", self.export_studio3)
        files.addSeparator()
        files.addAction(close_tab)

        self.edit_menu = edit = self.menu_bar.addMenu("&Edit")
        edit.addActions((self.undo_action, self.redo_action))
        edit.addSeparator()
        self.cut_action = command(edit, "Cut", lambda: self.copy(cut=True), "Ctrl+X", canvas=True)
        self.copy_action = command(edit, "Copy", self.copy, "Ctrl+C", canvas=True)
        self.paste_action = command(edit, "Paste", self.paste, "Ctrl+V", canvas=True)
        self.paste_front_action = command(edit, "Paste in Front", lambda: self.paste(in_front=True), "Ctrl+F",
                                          canvas=True)
        edit.addSeparator()
        self.duplicate_action = command(edit, "Duplicate", self.duplicate, "Ctrl+D", canvas=True)
        self.delete_action = command(edit, "Delete", self.delete, "Delete", canvas=True)
        edit.addSeparator()
        command(edit, "Command Palette…", lambda: self.palette_callback(), "Ctrl+Alt+K")

        objects = self.menu_bar.addMenu("&Object")
        command(objects, "Group", self.group, "Ctrl+G", canvas=True)
        command(objects, "Ungroup", lambda: self.group(release=True), "Ctrl+Shift+G", canvas=True)
        objects.addSeparator()
        transform = objects.addMenu("Transform")
        command(transform, "Rotate 90° Counterclockwise", lambda: self.transform_objects("left"))
        command(transform, "Rotate 90° Clockwise", lambda: self.transform_objects("right"))
        command(transform, "Flip Horizontally", lambda: self.transform_objects("horizontal"))
        command(transform, "Flip Vertically", lambda: self.transform_objects("vertical"))
        transform.addSeparator()
        command(transform, "Transform…", lambda: self.dock.open("transform"))
        arrange = objects.addMenu("Arrange")
        command(arrange, "Bring to Front", lambda: self.arrange("front"), "Ctrl+Shift+]", canvas=True)
        command(arrange, "Bring Forward", lambda: self.reorder(1), "Ctrl+]", canvas=True)
        command(arrange, "Send Backward", lambda: self.reorder(-1), "Ctrl+[", canvas=True)
        command(arrange, "Send to Back", lambda: self.arrange("back"), "Ctrl+Shift+[", canvas=True)
        align = objects.addMenu("Align")
        for choice in model.ALIGNMENTS:
            command(align, choice, lambda option=choice: self.align_objects(option))
        align.addSeparator()
        self.center_on_page_actions.append(command(align, model.CENTER_ON_PAGE, self.center_on_page))
        align.addSeparator()
        self.add_align_to_actions(align)
        objects.addSeparator()
        # Studio's Modify: the weld family; compound paths, Simplify and
        # Convert to Path sit beside it.
        modify = objects.addMenu("Modify")
        for operation in model.PATH_OPERATIONS:
            command(modify if operation in model.MODIFY_OPERATIONS else objects, operation,
                    lambda name=operation: self.modify_shapes(name), "Ctrl+Shift+W" if operation == "Weld" else None)
        command(modify, "Detach Lines", lambda: self.modify_shapes("Detach Lines"))
        command(modify, "Path Operations…", lambda: self.dock.open("modify"))
        command(objects, "Simplify", lambda: self.convert_selection(True), "Ctrl+J")
        command(objects, "Convert to Path", self.convert_selection)
        objects.addSeparator()
        command(objects, "Replicate…", lambda: self.dock.open("replicate"))
        command(objects, "Nest…", lambda: self.dock.open("nesting"))
        objects.addSeparator()
        command(objects, "Add Shape", self.add_default_shape)
        basic = objects.addMenu("Basic Shapes")
        for name in design_tools.BASIC_SHAPES:
            command(basic, name, lambda name=name: self.add_shape(
                design_tools.basic_shape(name, self.project.width, self.project.height)))
        objects.addSeparator()
        command(objects, "Rename…", self.begin_inline_rename)
        command(objects, "Lock / Unlock", self.toggle_lock)
        holders = objects.addMenu("Tool Holder")
        command(holders, "Use Current Settings", lambda: self.change_selected(holder=None))
        command(holders, "Tool Holder 1", lambda: self.change_selected(holder=1))
        self.second_holder_action = command(holders, "Tool Holder 2", lambda: self.change_selected(holder=2))
        self.second_holder_action.setEnabled(self.device.two_tools)

        type_menu = self.menu_bar.addMenu("T&ype")
        command(type_menu, "Add or Edit Text…", self.text_dialog)
        type_menu.addSeparator()
        command(type_menu, "Text to Path", self.text_to_path)
        command(type_menu, "Release Path", self.release_text_path)

        select = self.menu_bar.addMenu("&Select")
        command(select, "Select All", lambda: self.select(
            i for i, shape in enumerate(self.project.shapes) if model.selectable(self.project, shape)), "Ctrl+A", canvas=True)
        command(select, "Deselect", lambda: self.select(()), "Ctrl+Shift+A", canvas=True)
        select.addSeparator()
        same = select.addMenu("Select Same")
        command(same, "Line Color", lambda: self.select_color("stroke"))
        command(same, "Fill Color", lambda: self.select_color("fill"))

        effect = self.menu_bar.addMenu("Effec&t")
        command(effect, "Offset…", lambda: self.dock.open("offset"))
        command(effect, "Warp…", lambda: self.dock.open("warp"))
        command(effect, "Rhinestones…", lambda: self.dock.open("rhinestone"))
        command(effect, "Emboss…", lambda: self.dock.open("emboss"))
        effect.addSeparator()
        command(effect, "Trace…", lambda: self.dock.open("trace"))
        self.trace_action = command(effect, "Trace and Bleed…", self.trace_sticker)
        command(effect, "Image Effects", lambda: self.dock.open("effects"))

        self.view_menu = view = self.menu_bar.addMenu("&View")
        self.next_tab_action = keyed(self.command("Next Design", lambda: self.step_tab(1)), "Ctrl+Tab", "Ctrl+PgDown")
        self.previous_tab_action = keyed(self.command("Previous Design", lambda: self.step_tab(-1)),
                                         "Ctrl+Shift+Tab", "Ctrl+PgUp")
        view.addActions((self.next_tab_action, self.previous_tab_action))
        view.addSeparator()
        zoom = view.addMenu("Zoom")
        for label, callback, keys in (("Zoom In", lambda: self.canvas.zoom_by(1.25), ("Ctrl+=", "Ctrl++")),
                                      ("Zoom Out", lambda: self.canvas.zoom_by(0.8), ("Ctrl+-",)),
                                      ("Fit to Page", self.canvas.fit_page, ("Ctrl+0",))):
            action = self.command(label, callback, keys[0])
            action.setShortcuts([QKeySequence(key) for key in keys])
            zoom.addAction(action)
        zoom.addAction(self.command("Fit to Mat", self.canvas.fit_mat, "Ctrl+Alt+0"))
        zoom.addAction(self.command("Fit to Selection", self.canvas.fit_selection, "Ctrl+Shift+0"))
        zoom.addSeparator()
        command(zoom, "Fit All", self.canvas.fit)
        rotate = view.addMenu("Rotate Page")
        command(rotate, "Left", lambda: self.rotate_page(False))
        command(rotate, "Right", lambda: self.rotate_page(True))
        units_menu = view.addMenu("Units")
        self.unit_actions = {}
        for key, title in (("mm", "Millimeters (mm)"), ("in", "Inches (in)")):
            action = units_menu.addAction(title, lambda u=key: self.set_unit(u))
            action.setCheckable(True)
            action.setChecked(self.unit == key)
            self.unit_actions[key] = action
        view.addSeparator()
        show = view.addMenu("Show")
        show.addActions((self.rulers, self.show_grid, self.show_guides, self.show_mat, self.show_mat_grid,
                         self.cut_border, self.print_border, self.crosshairs))
        keyed(self.show_grid, "Ctrl+'")
        keyed(self.show_guides, "Ctrl+;")
        keyed(self.cut_border, "Ctrl+Shift+L")
        keyed(self.print_border, "Ctrl+Shift+P")
        view.addAction(self.page_focus)
        view.addActions((self.snap, self.smart_snap))
        keyed(self.snap, "Ctrl+Shift+'")
        command(view, "Grid Settings…", lambda: self.dock.open("grid"), "Ctrl+F4")

        self.window_menu = window = self.menu_bar.addMenu("&Window")
        # Silhouette Studio's keys: Ctrl+Alt+D shows Design, Ctrl+F2 (or Ctrl+L) Send.
        window.addAction(self.command("Show or Hide Panels", self.toggle_panels, "F9"))
        window.addSeparator()
        window.addAction(keyed(self.command("Design", self.leave_send), "Ctrl+Alt+D"))
        window.addAction(keyed(self.command("Send", lambda: self.open_send()), "Ctrl+F2", "Ctrl+L"))

    def show_document(self):
        self.open_page_setup()

    def toggle_panels(self):
        show = self.tool_scroll.isHidden()
        if not self.set_sidebar_visible(show, persist=False):
            return
        for panel in (self.tool_scroll, self.tool, self.commands, self.panel_rail):
            panel.setVisible(show)
        self.canvas.setFocus()

    def rotate_page(self, clockwise):
        try:
            project = model.rotate_page(self.project, clockwise)
        except ValueError as error:
            self.message(str(error))
            return
        self.history.commit(project)
        self.refresh(self.selection())

    def transform_objects(self, operation):
        if self.refuse_locked():
            return
        try:
            shapes = model.transform_selection(self.project.shapes, self.selection(), operation)
        except ValueError as error:
            self.message(str(error))
            return
        self.commit_shapes(shapes, self.selection())

    def align_objects(self, option):
        selection = self.selection()
        if self.refuse_locked(selection):
            return
        project = self.project
        page = (project.width, project.height) if model.align_target(
            project.shapes, selection, self.align_to) == "Page" else None
        try:
            shapes = model.align(project.shapes, selection, option, page)
        except ValueError as error:
            self.message(str(error))
            return
        self.commit_shapes(shapes, selection)

    def center_on_page(self):
        selection = self.selection()
        if not selection:
            self.message("Select an object to center on the page.")
            return
        if self.refuse_locked(selection):
            return
        project = self.project
        try:
            shapes = model.center_on_page(project.shapes, selection, project.width, project.height)
        except ValueError as error:   # an object with no outline has no bounds to center
            self.message(str(error))
            return
        self.commit_shapes(shapes, selection)

    def select_color(self, field):
        self.select(model.matching_color(self.project.shapes, self.selection(), field, model.hidden_layers(self.project)))

    def convert_selection(self, simplify=False):
        selected = self.selection()
        if self.refuse_locked(selected):
            return
        try:
            shapes = tuple(model.convert_path(shape, simplify) if index in selected else shape
                           for index, shape in enumerate(self.project.shapes))
        except ValueError as error:
            self.message(str(error))
        else:
            self.commit_shapes(shapes, selected)

    def offset_from_panel(self, internal=False):
        try:
            function, args, kwargs = self.operation_call("offset")
            shapes, made = function(self.project.shapes, self.selection(), *args, internal=internal, **kwargs)
        except ValueError as error:
            self.message(str(error))
        else:
            self.hold_preview()
            self.commit_shapes(shapes, made)

    def modify_shapes(self, operation):
        if self.refuse_locked():
            return
        if operation == "Detach Lines":
            try:
                shapes, made = model.detach_lines(self.project.shapes, self.selection())
            except ValueError as error:
                self.message(str(error))
            else:
                self.commit_shapes(shapes, made)
            return
        self._modify_shapes(operation)

    def _modify_shapes(self, operation):
        try:
            shapes, selected = model.modify_selection(self.project.shapes, self.selection(), operation)
        except ValueError as error:
            self.message(str(error))
        else:
            self.commit_shapes(shapes, selected)

    def text_dialog(self):
        """Type → Add or Edit Text: the on-canvas text box, as the Type tool."""
        selection = self.selection()
        shapes = self.project.shapes
        if len(selection) == 1 and shapes[selection[0]].text:
            self.begin_text(index=selection[0])
        else:
            self.begin_text()

    def message(self, text, *, level="info", kind=""):
        """Show `text` in full in the notice over the canvas. The one-line status bar
        repeats a one-line message and only counts notes (design_tools.status_line)."""
        self.status.setText(status_line(text, kind=kind))
        if not text:
            self.notice_bar.hide()
            return
        self.notice_text.show_text(text)
        self.notice_bar.setProperty("level", level)
        self.notice_bar.style().unpolish(self.notice_bar)
        self.notice_bar.style().polish(self.notice_bar)
        self.notice_bar.show()
        if not hasattr(self, "_notice_timer"):
            self._notice_timer = QTimer(self)
            self._notice_timer.setSingleShot(True)
            self._notice_timer.timeout.connect(self.notice_bar.hide)
        if level == "warning":
            self._notice_timer.stop()
        else:
            self._notice_timer.start(4500)

    def clear_notice(self):
        self.notice_bar.hide()
        self.notice_label.setText("")
        self.refresh_status()

    def place_sticker(self):
        name, _ = QFileDialog.getOpenFileName(self, "Place Sticker Image", "",
                                             f"Images ({' '.join(sticker_assets.file_patterns())})")
        if name:
            self.place_image_path(Path(name))

    def place_image_path(self, path):
        project = self.project
        try:
            shape = sticker_trace.place(path, project.width, project.height)
        except (OSError, ValueError) as error:
            self.message(str(error))
        else:
            self.commit_shapes((*project.shapes, shape), (len(project.shapes),))

    def import_pixscan(self):
        """A photo of a PixScan mat, straightened to true size, as in Studio's
        PixScan import. The mat geometry is read from Studio itself."""
        name, _ = QFileDialog.getOpenFileName(self, "Import PixScan Photo", "",
                                              f"Photos ({' '.join(pixscan.PHOTO_PATTERNS)})")
        if not name:
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            shape, report = pixscan.import_photo(Path(name))
        except ValueError as error:
            self.message(str(error))
            return
        finally:
            self.unsetCursor()
        shapes = self.project.shapes
        self.commit_shapes((*shapes, shape), (len(shapes),))
        self.message(report)

    def trace_sticker(self):
        selection = self.selection()
        if len(selection) != 1:
            return
        shape = self.project.shapes[selection[0]]
        settings = shape.sticker
        if settings is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Trace and Bleed")
        form = QFormLayout(dialog)
        source = QComboBox()
        set_choices(source, sticker_assets.SOURCES, settings.trace_source)
        threshold = QSpinBox()
        threshold.setRange(1, 254)
        threshold.setValue(settings.threshold)
        holes = QCheckBox("Include interior holes")
        holes.setChecked(settings.keep_holes)
        bleed = QDoubleSpinBox()
        bleed.setRange(0, 5)
        bleed.setSingleStep(0.25)
        bleed.setValue(settings.bleed_mm)
        form.addRow("Trace from", source)
        form.addRow("Threshold", threshold)
        form.addRow(holes)
        form.addRow("Print bleed (mm)", bleed)
        status = QLabel(wordWrap=True)
        form.addRow(status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Trace")
        form.addRow(buttons)

        def apply():
            try:
                traced = sticker_trace.trace(shape, source=source.currentData(), threshold=threshold.value(),
                                             keep_holes=holes.isChecked(), bleed_mm=bleed.value())
            except ValueError as error:
                status.setText(str(error))
            else:
                self.change_selected(contours=traced.contours, sticker=traced.sticker)
                dialog.accept()

        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def trace_next_sticker(self):
        _, index, _ = sticker_print.export_readiness(self.project)
        if index is not None:
            self.select((index,))
            self.trace_sticker()

    def refresh_sticker_actions(self):
        stickers, next_trace, requirement = sticker_print.export_readiness(self.project)
        ready = not requirement and not self.exporting_stickers
        images = any(shape.sticker for shape in stickers)
        self.review_button.setVisible(bool(stickers))
        self.cut_button.setVisible(not stickers and bool(self.project.shapes))
        self.review_button.setEnabled(ready)
        self.export_action.setEnabled(ready)
        self.trace_next_button.setVisible(next_trace is not None)
        show_requirement = bool(images and requirement)
        self.status.setVisible(not show_requirement)
        self.export_requirement.setVisible(show_requirement)
        self.export_requirement.setText(requirement)

    def export_studio3(self):
        """The design as a Silhouette Studio .studio3 document (studio3_export says what it leaves out)."""
        from . import studio3_export
        self.finish_text()
        try:
            data, notes = studio3_export.document(self.project)
        except studio3_export.ExportError as error:
            self.message(str(error), level="warning")
            return
        stem = self.path.stem if getattr(self, "path", None) else self.source_stem()
        name, _ = QFileDialog.getSaveFileName(self, "Export Studio3 File", str(config.save_folder() / f"{stem}.studio3"),
                                              "Silhouette Studio files (*.studio3)")
        if not name:
            return
        path = Path(name)
        config.remember_save_folder(path)
        try:
            path = studio3_export.save(path, data)
        except (OSError, studio3_export.ExportError) as error:
            self.message(f"Could not save {path.name}. {error}", level="warning")
            return
        self.message(" ".join((f"Saved {path.name}.", *notes)))

    def export_stickers(self):
        if self.exporting_stickers:
            return
        _, _, requirement = sticker_print.export_readiness(self.project)
        if requirement:
            self.message(requirement)
            return
        name, _ = QFileDialog.getSaveFileName(self, "Export Print & Cut", str(config.save_folder() / "stickers.zip"),
                                              "Print & Cut files (*.zip)",
                                              options=QFileDialog.Option.HideNameFilterDetails)
        if not name:
            return
        config.remember_save_folder(name)
        try:
            target = sticker_print.destination(Path(name))
        except ValueError as error:
            self.message(str(error))
            return
        project, cutter = self.project, self.device.name

        def message(path, opened):
            return (f"Saved {path.name} and opened in Send. Print at 100% scale before cutting." if opened
                    else f"Saved {path.name}. Open it in Send → Printed Sheet.")

        self.run_print_export(project, lambda: sticker_print.export(target, project, cutter=cutter), message)

    def run_print_export(self, project, write, message):
        """Write a Print & Cut file in the background, open it in Send, and show message(path, opened)."""
        document = self.document   # another design may be open by the time the file is written
        self.exporting_stickers = True
        self.refresh_sticker_actions()
        self.message("Exporting Print & Cut…")

        def done(path, error):
            self.exporting_stickers = False
            self.refresh_sticker_actions()
            if error:
                self.message(str(error))
                return
            self.message(message(path, self.on_exported is not None and self.on_exported(path, project, document)))

        self.export_tasks.run(write, done)

    def open_tiles(self):
        """Split the design across several sheets, with a preview."""
        from .qt_design_tiles import TileDialog
        self.finish_text()
        dialog = self.tile_dialog = TileDialog(self.project, self, unit=self.unit, options=self.tile_options)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.chosen.connect(lambda plan: self.export_tiles(plan, dialog))
        dialog.open()
        return dialog

    def export_tiles(self, plan, dialog):
        """Ask where the sheets go, then save them. Canceling returns to the Tile Design window."""
        from . import design_tiles
        if self.exporting_stickers:
            return
        stem = design_tiles.file_stem(self.path.name if self.path else self.source)
        cutter, count = self.device.name, len(plan.sheets)
        if plan.marks is not None:
            name, _ = QFileDialog.getSaveFileName(dialog, "Export Print & Cut", str(config.save_folder() / f"{stem}-tiles.zip"),
                                                  "Print & Cut files (*.zip)",
                                                  options=QFileDialog.Option.HideNameFilterDetails)
            if not name:
                return
            try:
                target = sticker_print.destination(Path(name))
            except ValueError as error:
                QMessageBox.warning(dialog, "Tile Design", str(error))
                return
            config.remember_save_folder(name)
            self.tile_options = plan.options
            dialog.accept()
            self.run_print_export(plan.project, lambda: design_tiles.export_print_and_cut(target, plan, cutter=cutter),
                                  lambda path, opened: design_tiles.exported_message(path.name, count, opened))
            return
        name = QFileDialog.getExistingDirectory(dialog, "Save Cut Files", str(config.save_folder()))
        if not name:
            return
        config.remember_save_folder(Path(name) / stem)
        self.tile_options = plan.options
        dialog.accept()
        self.message("Saving cut files…")
        self.export_tasks.run(lambda: design_tiles.export_cut_files(name, stem, plan, cutter=cutter),
                              lambda folder, error: self.message(
                                  str(error) if error else design_tiles.cut_files_message(folder, count),
                                  **({"level": "warning"} if error else {})))

    def refuse_locked(self, indices=None):
        indices = self.selection() if indices is None else tuple(indices)
        if model.has_locked(self.project.shapes, indices, self.project.layers):
            self.message(model.LOCKED_MESSAGE, level="warning")
            return True
        return False

    def selection(self):
        chosen = set()
        for item in self.objects.selectedItems():
            entry = item.data(Qt.ItemDataRole.UserRole)
            if not entry or entry[0] == "layer":   # a layer row targets the layer; it selects no objects
                continue
            if entry[0] == "group":
                chosen.update(entry[2])
            else:
                chosen.add(entry[1])
        return tuple(sorted(chosen))

    def select(self, indices):
        chosen = set(indices)
        old = self.objects.blockSignals(True)
        self.objects.clearSelection()
        for row in range(self.objects.count()):
            item = self.objects.item(row)
            entry = item.data(Qt.ItemDataRole.UserRole)
            if not entry:
                continue
            if entry[0] == "shape":
                if entry[1] in chosen:
                    item.setSelected(True)
            elif entry[0] == "group" and entry[1] in self.collapsed_groups and set(entry[2]) <= chosen:
                item.setSelected(True)
        self.objects.blockSignals(old)
        self.refresh_selection()

    def _entries(self):
        return [self.objects.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.objects.count())]

    def reorder_objects(self, destination):
        """A drop between rows. Dragged layers take that place in the list (their
        cut order); dragged objects join the layer the gap is in, at that place
        among its objects, as in Illustrator."""
        entries = self._entries()
        dragged = [item.data(Qt.ItemDataRole.UserRole) for item in self.objects.selectedItems()]
        layers = [entry[1] for entry in dragged if entry and entry[0] == "layer"]
        if layers:
            position = sum(1 for entry in entries[:destination] if entry and entry[0] == "layer")
            name = layers[0]
            if [layer.name for layer in model.layer_list(self.project)].index(name) < position:
                position -= 1
            self.change_layers(lambda p: model.place_layer(p, name, position))
            return
        indices = self.selection()
        if not indices:
            return
        above = next((entry for entry in reversed(entries[:destination]) if entry), None)
        project = self.project
        if above is None:
            target = model.layer_list(project)[0].name
        elif above[0] == "layer":
            target = above[1]
        else:
            target = model.layer_of(project, project.shapes[above[2][0] if above[0] == "group" else above[1]])
        members = [i for i, shape in enumerate(project.shapes) if model.layer_of(project, shape) == target]
        below = entries[destination] if destination < len(entries) else None
        if below and below[0] in ("shape", "group"):
            spot = below[2][0] if below[0] == "group" else below[1]
            spot = spot if model.layer_of(project, project.shapes[spot]) == target else (max(members) + 1 if members else None)
        else:
            spot = max(members) + 1 if members else None
        if self.refuse_locked(indices):
            return
        self.drop_into_layer(indices, target, spot)

    def drop_on_layer(self, item):
        """Objects dropped on a layer's row join that layer, as in Illustrator."""
        entry = item.data(Qt.ItemDataRole.UserRole)
        indices = self.selection()
        if not entry or entry[0] != "layer" or not indices or self.refuse_locked(indices):
            return
        self.drop_into_layer(indices, entry[1], None)

    def drop_into_layer(self, indices, layer, spot):
        try:
            project, selected = model.drop_objects(self.project, indices, layer, spot)
        except ValueError as error:
            self.message(str(error), level="warning")
            return
        self.history.commit(project)
        self.set_current_layer(layer)
        self.refresh(selected)

    def open_objects_menu(self, point, menu):
        item = self.objects.itemAt(point)
        if item and not item.isSelected():
            entry = item.data(Qt.ItemDataRole.UserRole)
            if entry and entry[0] == "layer":
                self.set_current_layer(entry[1])
            elif entry:
                self.select(entry[2] if entry[0] == "group" else (entry[1],))
        menu.popup(self.objects.viewport().mapToGlobal(point))

    def activate_object_item(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        if entry[0] == "layer":   # Illustrator: a double-click on a layer opens Layer Options
            self.open_layer_options(entry[1])
        elif entry[0] == "group":
            self.toggle_group_collapsed(entry[1])
        else:
            self.objects.setCurrentItem(item)
            self.objects.editItem(item)

    def toggle_item_visibility(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        if entry[0] == "layer":   # the layer's own eye; its objects' eyes stay as set
            name = entry[1]
            shown = next(layer.visible for layer in model.layer_list(self.project) if layer.name == name)
            self.change_layers(lambda p: model.update_layer(p, name, visible=not shown))
            return
        targets = set(entry[2]) if entry[0] == "group" else {entry[1]}
        shapes = self.project.shapes
        visible = not any(shapes[i].visible for i in targets)
        updated = tuple(replace(shape, visible=visible) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit_shapes(updated, self.selection())

    def toggle_item_lock(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        if entry[0] == "layer":
            name = entry[1]
            held = next(layer.locked for layer in model.layer_list(self.project) if layer.name == name)
            self.change_layers(lambda p: model.update_layer(p, name, locked=not held))
            return
        targets = set(entry[2]) if entry[0] == "group" else {entry[1]}
        shapes = self.project.shapes
        lock = not all(shapes[i].locked for i in targets)
        updated = tuple(replace(shape, locked=lock) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit_shapes(updated, self.selection())

    def begin_inline_rename(self):
        selection = self.selection()
        if len(selection) != 1:
            return
        target = selection[0]
        for row in range(self.objects.count()):
            item = self.objects.item(row)
            entry = item.data(Qt.ItemDataRole.UserRole)
            if entry and entry[0] == "shape" and entry[1] == target:
                self.objects.setCurrentItem(item)
                self.objects.editItem(item)
                return

    def commit_inline_rename(self, item, text):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry or entry[0] != "shape":
            return
        index = entry[1]
        if index >= len(self.project.shapes):
            return
        shape = self.project.shapes[index]
        default_display = model.object_display_name(self.project.shapes, index, unit=self.unit)
        # Leaving an unchanged automatic display name keeps name="" so numbering stays automatic
        if not shape.name and text.strip() == default_display:
            return
        try:
            cleaned = model.clean_object_name(text)
        except ValueError as error:
            self.message(str(error), level="warning")
            self.refresh(self.selection())
            return
        shapes = self.project.shapes
        self.commit_shapes(shapes[:index] + (replace(shape, name=cleaned),) + shapes[index + 1:], (index,))

    def disclose_item(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if entry and entry[0] == "layer":
            self.collapsed_layers ^= {entry[1]}
            self.refresh(self.selection())
        else:
            self.activate_object_item(item)

    def toggle_group_collapsed(self, group_id):
        selection = self.selection()
        if group_id in self.collapsed_groups:
            self.collapsed_groups.remove(group_id)
        else:
            self.collapsed_groups.add(group_id)
        self.refresh(selection)

    def toggle_selected_group(self):
        groups = sorted({self.project.shapes[i].group for i in self.selection()
                         if self.project.shapes[i].group is not None})
        if not groups:
            return
        if all(g in self.collapsed_groups for g in groups):
            self.collapsed_groups.difference_update(groups)
        else:
            self.collapsed_groups.update(groups)
        self.refresh(self.selection())

    def rename_object(self, name=None):
        selection = self.selection()
        if len(selection) != 1:
            return
        index = selection[0]
        shape = self.project.shapes[index]
        if name is None:
            entered, ok = QInputDialog.getText(
                self, "Rename Object", "Object name (leave blank for automatic name):",
                text=shape.name or model.object_display_name(self.project.shapes, index, unit=self.unit))
            if not ok:
                return
            name = entered
        try:
            cleaned = model.clean_object_name(name)
        except ValueError as error:
            self.message(str(error), level="warning")
            return
        shapes = self.project.shapes
        self.commit_shapes(shapes[:index] + (replace(shape, name=cleaned),) + shapes[index + 1:], selection)

    def toggle_lock(self):
        selection = self.selection()
        if not selection:
            return
        self.commit_shapes(model.toggle_locked(self.project.shapes, selection), selection)

    def toggle_selected_visibility(self):
        selection = self.selection()
        if not selection:
            return
        shapes = self.project.shapes
        visible = not all(shapes[i].visible for i in selection)
        updated = tuple(replace(shape, visible=visible) if i in selection else shape for i, shape in enumerate(shapes))
        self.commit_shapes(updated, selection)

    def change_object_visibility(self, item):
        if self.loading:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry or entry[0] == "layer":
            return
        targets = set(entry[2]) if entry[0] == "group" else {entry[1]}
        shapes = self.project.shapes
        visible = item.checkState() == Qt.CheckState.Checked
        if all(shapes[i].visible == visible for i in targets):
            return
        updated = tuple(replace(shape, visible=visible) if i in targets else shape for i, shape in enumerate(shapes))
        self.commit_shapes(updated, self.selection())

    _listed = None   # the design the object list was last built from

    def refresh(self, selection):
        if self.text_session is not None and self.history.current.shapes != self.text_session["base"]:
            # A command ran while text was being typed (Ctrl+D, a toolbar button). It worked on the page as
            # shown, text included, so what the box holds is already committed and older than the design.
            self.close_text_box()
        elif self.canvas.start is not None and self.history.current is not self._listed:
            # A key or shortcut edited the design during a drag, whose shapes are now the older ones.
            self.canvas.cancel()
        self._listed = self.history.current
        prev, self.loading = self.loading, True
        self.objects.clear()
        project = self.project
        shapes = project.shapes
        display_names = model.object_display_names(shapes, unit=self.unit)
        active_groups = {shape.group for shape in shapes if shape.group is not None}
        self.collapsed_groups &= active_groups
        layers = {layer.name: layer for layer in model.layer_list(project)}
        names = list(layers)
        self.collapsed_layers &= set(names)
        if self.current_layer not in names:   # new objects always have a layer to go on
            self.current_layer = names[0] if names else None
        self.objects.current_layer = self.current_layer
        for row in model.layer_rows(project, self.collapsed_layers, self.collapsed_groups):
            if row[0] == "layer":
                _, name, members = row
                layer = layers[name]
                collapsed = name in self.collapsed_layers
                color = model.layer_color(layer)
                item = QListWidgetItem(name)
                summary = model.layer_summary(layer)
                item.setToolTip(f"{name} · {summary}\nDouble-click for Layer Options; drag objects to move.")
                item.setData(Qt.ItemDataRole.UserRole, ("layer", name, members))
                item.setData(OBJECT_META_ROLE, {
                    "is_group": True, "is_layer": True, "collapsed": collapsed, "indent": 0,
                    "visible": layer.visible, "locked": layer.locked, "kind": "Layer",
                    "tag": "" if summary == "current settings" else summary, "layer": name, "color": color,
                })
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.objects.addItem(item)
                continue
            if row[0] == "group":
                _, gid, members, depth = row
                collapsed = gid in self.collapsed_groups
                all_locked = all(shapes[m].locked for m in members)
                any_visible = any(shapes[m].visible for m in members)
                count = "1 object" if len(members) == 1 else f"{len(members)} objects"
                label = f"Group {gid} ({count})"
                item = QListWidgetItem(label)
                item.setToolTip(f"{label}. Click or double-click to {'expand' if collapsed else 'collapse'}.")
                item.setData(Qt.ItemDataRole.UserRole, ("group", gid, members))
                item.setData(OBJECT_META_ROLE, {
                    "is_group": True, "collapsed": collapsed, "indent": depth,
                    "visible": any_visible, "locked": all_locked, "kind": "Group", "color": color,
                })
                item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
                item.setCheckState(Qt.CheckState.Checked if any_visible else Qt.CheckState.Unchecked)
                self.objects.addItem(item)
                continue
            _, index, indent = row
            shape = shapes[index]
            display = display_names[index]
            details = (f" · {shape.layer.strip()}" if shape.layer.strip() else "") + (
                f" · Tool {shape.holder}" if shape.holder else "")
            # The layer's eye and lock sit over the object's own, which stay as set.
            layer_note = ((" · Layer hidden" if shape.visible and not model.shown(self.project, shape) else "") +
                          (" · Layer locked" if not shape.locked and model.locked(self.project, shape) else ""))
            tip = display + (f" · Group {shape.group}" if shape.group else "") + details + (
                " · Locked" if shape.locked else "") + layer_note
            item = QListWidgetItem(f"{display}{details}")
            item.setToolTip(tip)
            item.setData(Qt.ItemDataRole.UserRole, ("shape", index))
            item.setData(OBJECT_META_ROLE, {
                "is_group": False, "collapsed": False, "indent": indent,
                "visible": shape.visible, "locked": shape.locked, "kind": shape.kind,
                "action": shape.action, "color": color,
            })
            item.setData(OBJECT_RENAME_ROLE, shape.name or display)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(Qt.CheckState.Checked if shape.visible else Qt.CheckState.Unchecked)
            self.objects.addItem(item)
        self.object_list.setCurrentIndex(0 if self.objects.count() else 1)
        self.sync_page()
        self.loading = prev
        self.select(selection)
        self.load_layer_options()
        if self.on_changed is not None:
            self.on_changed()

    def sync_page(self):
        prev, self.loading = self.loading, True
        project = self.project
        named = geometry.match_sheet((project.width, project.height))
        if not named or self.media.currentData() == "Custom":
            name = "Custom"
        else:
            name = named[0]
        self.media.setCurrentIndex(self.media.findData(name))
        for field, value in ((self.media_width, project.width), (self.media_height, project.height)):
            field.setValue(value)
            field.setEnabled(name == "Custom")
            self.media_form.setRowVisible(field, name == "Custom")
        self.orientation.setCurrentIndex(self.orientation.findData(project.height >= project.width))
        self.mat.setCurrentIndex(self.mat.findData(project.mat))
        self.register.setChecked(project.registration is not None)
        reg = project.registration or self.last_marks
        self.pattern.setCurrentIndex(self.pattern.findData(reg.pattern))
        for field, value in ((self.inset, reg.inset_mm), (self.length, reg.length_mm),
                             (self.thickness, reg.thickness_mm)):
            field.setValue(value)
        self.separate_insets.setChecked(reg.insets_mm is not None)
        for field, value in zip(self.side_insets, reg.insets_mm or (reg.inset_mm,) * 4):
            field.setValue(value)
        shown, separate = self.register.isChecked(), reg.insets_mm is not None
        separate_row = self.separate_insets.parentWidget() if hasattr(self.separate_insets, "caption") \
            else self.separate_insets
        for field in (self.pattern, self.length, self.thickness, separate_row):
            self.marks_form.setRowVisible(field, shown)
        self.marks_form.setRowVisible(self.inset, shown and not separate)
        for field in self.side_insets:
            self.marks_form.setRowVisible(field, shown and separate)
        self.mark_shape.sync(reg, shown)
        self.loading = prev

    def refresh_selection(self):
        if self.loading:
            return
        current = self.objects.currentItem()
        entry = current.data(Qt.ItemDataRole.UserRole) if current is not None and current.isSelected() else None
        chosen = self.selection()
        if entry and entry[0] == "layer":
            self.set_current_layer(entry[1])
        elif chosen and chosen != getattr(self, "_layer_selection", ()):
            # A newly selected object makes its layer the current one, as in Illustrator.
            self.set_current_layer(model.layer_of(self.project, self.project.shapes[chosen[0]]))
        if chosen != getattr(self, "_layer_selection", ()):
            self.canvas.trace_area = None   # it is a part of the image that was selected
        self._layer_selection = chosen
        self.loading = True
        indices = self.selection()
        if indices != self.canvas.node_selection:
            self.canvas.node_selection = indices
            self.canvas.node_point = None
        shapes = self.project.shapes
        shape = shapes[indices[0]] if len(indices) == 1 else None
        units = len(model.selected_units(shapes, indices))
        is_text = bool(shape and shape.text)
        tool_name = WORKSPACE_TOOLS[self.tool.currentIndex()].name if hasattr(self, "tool") else ""
        self.dock.set_context(
            (["line"] if indices else [])
            + (["text"] if is_text or tool_name == "Type" else [])
            + (["effects"] if shape is not None and shape.sticker else [])
            + (["align"] if indices else []))
        if is_text and self.text_box is None:
            self.show_text_settings(shape.text)
        texts = [i for i in indices if shapes[i].text]
        self.text_to_path_button.setEnabled(len(indices) == 2 and len(texts) == 1)
        self.release_path_button.setEnabled(bool(is_text and shape.text.path))
        can_trace = bool(shape and shape.sticker)
        self.text_button.setEnabled(is_text)
        self.trace_button.setEnabled(can_trace)
        self.trace_action.setEnabled(can_trace)
        closed = [i for i in indices if shapes[i].closed]
        self.offset_button.setEnabled(bool(closed))
        self.replicate_button.setEnabled(bool(indices))
        for name, command in self.modify_buttons.items():
            usable = len(indices) >= (1 if name in design_tools.SINGLE_SHAPE_OPERATIONS else 2)
            command.setEnabled(usable)
            command.setToolTip("" if usable else design_tools.path_operation_need(name))
        self.modify_hint.setVisible(len(indices) < 2)
        self.path_tools.setVisible(len(indices) >= 2)
        self.adaptive_paths.updateGeometry()
        self.origin_grid.setEnabled(bool(indices))
        for widget in (*self.rotate_buttons.values(), self.rotate_by_button, *self.scale_buttons.values(),
                       self.scale_button, self.shear_button, *self.shear_buttons.values(), self.move_by_button,
                       self.preset_button, self.direction_button, self.nest_button, self.warp_button):
            widget.setEnabled(bool(indices))
        qt_rhinestone.refresh(self)
        qt_emboss.refresh(self)
        self.path_button.setEnabled(len(indices) >= 2)
        image = bool(shape and shape.sticker)
        for widget in (*self.trace_styles.values(), self.trace_area_button, self.trace_area_clear,
                       self.trace_threshold, self.trace_high_pass, self.trace_smoothing, self.trace_preview):
            widget.setEnabled(image)
        self.refreshing_effects = True
        for field, spin in self.effect_fields.items():
            spin.setEnabled(image)
            spin.setValue(getattr(shape.sticker, field) if image else 0)
        self.refreshing_effects = False
        self.effects_reset.setEnabled(image and any(shape.sticker.effects))
        for hint, body in ((self.trace_hint, self.trace_body), (self.effects_hint, self.effects_body)):
            hint.setVisible(not image)
            body.setVisible(image)
        if self.canvas.rotation_center and not indices:
            self.center_check.setChecked(False)
        for widget in (self.action, self.line_color, self.line_style, self.line_width, self.line_corner, self.line_cap,
                       self.print_line, self.fill_color):
            widget.setEnabled(bool(indices))

        area = model.bounds(shapes[i] for i in indices) if len(indices) > 1 else None
        values = ({"x": area.x, "y": area.y, "width": area.w, "height": area.h, "rotation": 0, "radius": 0}
                  if area else shape)
        for key, field in self.fields.items():
            usable = shape is not None or (area is not None and key in ("x", "y", "width", "height"))
            field.setEnabled(usable)
            if values is not None:
                if key in ("width", "height"):
                    low = -1000 if shape and shape.kind == "Line" else 0 if shape and shape.kind == "Path" else 0.1
                    field.setRange(self._to_unit(low), self._to_unit(1000))
                elif key in ("x", "y"):
                    field.setRange(self._to_unit(-1000), self._to_unit(1000))
                raw_val = values[key] if area else getattr(shape, key)
                if key in ("x", "y"):
                    raw_val = model.reference_point(shapes, indices, self.reference)[key == "y"]
                field.setValue(raw_val if key == "rotation" else self._to_unit(raw_val))
        if values is None:
            for field in self.fields.values():
                field.setValue(0)
        radius = bool(shape and shape.kind == "Rounded rectangle")
        was_radius = self._radius_holder.isVisible()
        self.fields["radius"].setEnabled(radius)
        self._radius_holder.setVisible(radius)
        if hasattr(self, "prop_radius"):
            self.style_cutting_form.setRowVisible(self.prop_radius, radius)
            with QSignalBlocker(self.prop_radius):
                self.prop_radius.setRange(self.fields["radius"].minimum(), self.fields["radius"].maximum())
                self.prop_radius.setValue(self.fields["radius"].value())
        if radius != was_radius:
            self._apply_default_sidebar_split()
        self.lock_ratio.setEnabled(shape is not None and min(shape.width, shape.height) > 0)
        for key, field in (("stroke", self.line_color), ("fill", self.fill_color)):
            colors = {getattr(shapes[i], key) for i in indices}
            field.set_color(next(iter(colors)) if len(colors) == 1 else "", mixed=len(colors) > 1)
        roles = {shapes[i].action for i in indices}
        self.action.setCurrentIndex(self.action.findData(roles.pop()) if len(roles) == 1 else -1)
        layers = model.layer_list(self.project)
        on = {model.layer_of(self.project, shapes[i], layers) for i in indices}
        set_choices(self.object_layer, {layer.name: layer.name for layer in layers})
        self.object_layer.setCurrentIndex(self.object_layer.findData(next(iter(on))) if len(on) == 1 else -1)
        self.object_layer.setEnabled(bool(indices))
        for name in ("line_style", "line_corner", "line_cap"):
            field, values = getattr(self, name), {getattr(shapes[i], name) for i in indices}
            field.setCurrentIndex(field.findData(values.pop()) if len(values) == 1 else -1)
        self.print_line.setChecked(bool(indices) and all(shapes[i].print_line for i in indices))
        self.line_width.setValue(shape.line_width_mm if shape else 0)
        kind = "pattern" if shape and shape.pattern else "gradient" if shape and shape.gradient else "color"
        self.fill_kind.setCurrentIndex(self.fill_kind.findData(kind))
        self.fill_kind.setEnabled(bool(indices))
        if shape and shape.gradient:
            self.gradient_end.set_color(shape.gradient[0])
            self.gradient_angle.setValue(shape.gradient[1])
        if shape and shape.pattern:
            self.pattern_width.setValue(shape.pattern[1])
        for widget, shown in ((self.gradient_end, kind == "gradient"), (self.gradient_angle, kind == "gradient"),
                              (self.pattern_button, kind == "pattern"), (self.pattern_width, kind == "pattern")):
            self.fill_form.setRowVisible(widget, shown)
        sketched = model.selected_sketch(shapes, indices)
        self.sketch_check.setChecked(bool(sketched))
        self.sketch_check.setEnabled(any(model.sketchable(shapes[i]) for i in indices))
        kind = sketch.pattern(sketched or sketch.DEFAULT)
        spacing, angle, density, size = sketch.settings(sketched or sketch.DEFAULT)
        self.sketch_spacing.setValue(spacing)
        self.sketch_angle.setValue(angle)
        self.stipple_density.setValue(density)
        self.stipple_size.setValue(size)
        self.sketch_pattern.setCurrentIndex(self.sketch_pattern.findData(kind))
        self.sketch_outline.setChecked(not sketched or sketched[3])
        for widget, used in zip((self.sketch_pattern, self.sketch_outline.parentWidget(), self.sketch_spacing,
                                 self.sketch_angle, self.stipple_density, self.stipple_size),
                                (True, not any(shapes[i].edge for i in indices), *sketch.fields(kind))):
            self.sketch_form.setRowVisible(widget, bool(sketched) and used)
        edge = model.selected_edge(shapes, indices)
        self.edge_check.setChecked(bool(edge))
        self.edge_check.setEnabled(any(model.edgeable(shapes[i]) for i in indices))
        kind = (edge or sketch_edge.DEFAULT)[0]
        self.edge_pattern.setCurrentIndex(self.edge_pattern.findData(kind))
        for widget, value, used in zip((self.edge_strokes, self.edge_wander, self.edge_spacing, self.edge_size),
                                       sketch_edge.settings(edge or sketch_edge.DEFAULT), sketch_edge.fields(kind)):
            widget.setValue(value)
            self.edge_form.setRowVisible(widget, bool(edge) and used)
        self.edge_form.setRowVisible(self.edge_pattern, bool(edge))
        shadow = shape.shadow if shape else ()
        self.shadow_check.setChecked(bool(shadow))
        x, y, color, opacity = shadow or model.SHADOW_DEFAULT
        self.shadow_x.setValue(x)
        self.shadow_y.setValue(y)
        self.shadow_color.set_color(color)
        self.shadow_opacity.setValue(opacity)
        self.shadow_check.setEnabled(bool(indices))
        for widget in (self.shadow_x, self.shadow_y, self.shadow_color, self.shadow_opacity):
            self.shadow_form.setRowVisible(widget, bool(shadow))
        self.objects_rename.setEnabled(len(indices) == 1)
        self.objects_visibility.setEnabled(bool(indices))
        all_visible = bool(indices) and all(shapes[i].visible for i in indices)
        self.objects_visibility.setText("Hide" if all_visible else "Show")
        self.objects_lock.setEnabled(bool(indices))
        all_locked = bool(indices) and all(shapes[i].locked for i in indices)
        self.objects_lock.setText("Unlock" if all_locked else "Lock")
        selected_groups = sorted({shapes[i].group for i in indices if shapes[i].group is not None})
        self.objects_toggle_group.setVisible(bool(selected_groups))
        self.objects_toggle_group.setEnabled(bool(selected_groups))
        if selected_groups:
            collapsed = all(g in self.collapsed_groups for g in selected_groups)
            self.objects_toggle_group.setText("Expand Group" if collapsed else "Collapse Group")
        for widget in (self.objects_duplicate, self.objects_delete, self.duplicate_action, self.delete_action,
                       self.save_selection_action,
                       self.duplicate_ribbon_button, self.delete_ribbon_button,
                       self.cut_action, self.copy_action):
            widget.setEnabled(bool(indices))
        self.paste_action.setEnabled(bool(_clipboard))
        self.paste_front_action.setEnabled(bool(_clipboard))
        self.measured()
        self.group_button.setEnabled(units > 1)
        any_grouped = any(shapes[i].group for i in indices)
        show_selection_bar = bool(indices)   # one object has Align too: it aligns to the page
        has_options = (show_selection_bar or tool_name in DRAWING_TOOLS
                       or tool_name in ("Eraser", "Point Edit", "Measure"))
        self.selection_divider.setVisible(has_options)
        self.selection_tools.setVisible(show_selection_bar)
        self.group_ribbon_button.setVisible(units > 1)
        self.ungroup_ribbon_button.setVisible(any_grouped)
        self.align_button.setVisible(units >= 1)
        self.compact_group.setVisible(units > 1)
        self.compact_ungroup.setVisible(any_grouped)
        self.compact_align.setVisible(units >= 1)
        self.adaptive_selection.setVisible(units >= 1)
        self.adaptive_selection.updateGeometry()
        self.trace_ribbon_button.setVisible(can_trace)
        self.edit_text_ribbon_button.setVisible(is_text)
        for command in self.transform_buttons.values():
            command.setEnabled(bool(indices))
        target = model.align_target(shapes, indices, self.align_to)
        with QSignalBlocker(self.align_to_choice):
            self.align_to_choice.setCurrentIndex(self.align_to_choice.findData(target))
        for action in self.align_to_actions:
            action.setChecked(action.data() == target)
        for action in self.center_on_page_actions:
            action.setEnabled(bool(indices))
        for option, command in self.alignment_buttons.items():
            space = option.startswith("Space ")
            needs = model.alignment_needs(option, target)
            enabled = units >= needs
            need = model.alignment_needs(option, self.align_to if space else "Page")
            tip = (f"{option}\nSelect {('an object', 'two objects', 'three objects')[need - 1]} to "
                   f"{'space' if space else 'align'}." if not enabled else option)
            command.setEnabled(enabled)
            command.setToolTip(tip)
            ribbon_action = self.ribbon_align_actions[option]
            ribbon_action.setEnabled(enabled)
            ribbon_action.setToolTip(tip)
        self.ungroup_button.setEnabled(any_grouped)
        self.forward_action.setEnabled(bool(indices) and indices[-1] + 1 < len(shapes))
        self.backward_action.setEnabled(bool(indices) and indices[0] > 0)
        self.loading = False
        self.canvas.redraw()
        self.refresh_context_options()
        self.refresh_status()

    def refresh_status(self):
        project = self.project
        action = model.send_action(project.shapes)
        count, problem = 0, ""
        try:
            count = len(project.artwork(action).paths) if action else 0
        except ValueError as error:   # paths Cut Edge cannot weld; Send refuses them with the same reason
            problem = str(error)
        self.refresh_sticker_actions()
        self.undo_action.setEnabled(bool(self.history.past))
        self.redo_action.setEnabled(bool(self.history.future))
        self.save_action.setEnabled(self.path is None or self.saved != project)
        name = self.document.name
        dirty = project != self.saved
        self.document_title.setAccessibleName(name)
        self.document_title.setText(name)
        self.document_title.setToolTip(f"{name} (unsaved changes)" if dirty else name)
        badge = model.save_state_label(self.path, dirty)
        self.save_state.setText(badge)
        self.save_state.setProperty("dirty", dirty)
        self.save_state.style().unpolish(self.save_state)
        self.save_state.style().polish(self.save_state)
        self.save_state.setVisible(dirty and bool(badge))
        self.refresh_tabs()
        if action and self.notice_bar.isVisible() and self.notice_bar.property("level") == "warning":
            self.notice_bar.hide()
        self.status.setText(problem or model.document_summary(project, count, len(self.selection()), unit=self.unit))
        self.refresh_tool_hint()

    def change_size(self):
        if self.loading:
            return
        name = self.media.currentData()
        if name in geometry.SHEETS:
            width, height = geometry.SHEETS[name].size(self.orientation.currentData())
            self.change_project(width=width, height=height)
        else:
            self.sync_page()

    _page_turn = None   # model.PageTurn: what Page Setup remembers from when it was opened

    def open_page_setup(self):
        """Select the Page Setup tab. Opened (not raised again): what it
        remembers starts here."""
        if "page" not in self.dock.shown():
            self._page_turn = model.PageTurn(self.project, self.history)
        self.dock.open("page")

    def change_orientation(self, *_args):
        if not self.loading:
            self.turn_page()

    def change_rotate_objects(self, checked):
        if not self.loading and not self.turn_page():
            self.loading = True   # a refused turn: the box says what the objects are, not what was asked
            self.rotate_objects.setChecked(not checked)
            self.loading = False

    def turn_page(self):
        if self._page_turn is None or self._page_turn.history is not self.history:   # not opened, or another document
            self._page_turn = model.PageTurn(self.project, self.history)
        try:
            project = self._page_turn.apply(self.project, self.orientation.currentData(),
                                            self.rotate_objects.isChecked())
        except ValueError as error:
            self.message(str(error))
            self.sync_page()  # a refused turn leaves the page as it was: show that, not the choice
            return False
        if project != self.project:
            self.history.commit(project)
            self.refresh(self.selection())
        self._page_turn.record(self.project)
        self.sync_page()
        return True

    def change_dimensions(self):
        if not self.loading and self.media.currentData() == "Custom":
            self.change_project(width=self.media_width.value(), height=self.media_height.value())

    def change_mat(self):
        if not self.loading:
            self.change_project(mat=self.mat.currentData())

    def change_marks(self):
        if self.loading:
            return
        setup = None
        if self.register.isChecked():
            insets = tuple(field.value() for field in self.side_insets) if self.separate_insets.isChecked() else None
            self.last_marks = setup = model.Registration(self.inset.value(), self.length.value(),
                                                         self.thickness.value(), self.pattern.currentData(), insets)
            self.last_marks = setup = self.mark_shape.apply(setup)
        self.change_project(registration=setup)

    def change_project(self, **updates):
        self.history.commit(replace(self.history.current, **updates))
        self.sync_page()
        self.canvas.redraw()
        self.refresh_status()

    def change_selected(self, **updates):
        if self.loading:
            return
        selection = self.selection()
        if selection:
            if self.refuse_locked(selection):
                self.refresh_selection()
                return
            self.commit_shapes(tuple(replace(shape, **updates) if index in selection else shape
                                     for index, shape in enumerate(self.project.shapes)), selection)

    def change_number(self, field):
        if self.loading:
            return
        selection = self.selection()
        if selection and self.refuse_locked(selection):
            self.refresh_selection()
            return
        raw = self.fields[field].value()
        value = raw if field == "rotation" else self._from_unit(raw)
        if len(selection) > 1:
            self.change_selection_box(selection, field, value)
            return
        if len(selection) != 1:
            return
        shapes = self.project.shapes
        if field in ("x", "y"):
            self.commit_shapes(model.place_reference(shapes, selection, self.reference, **{field: value}), selection)
            return
        updates = {field: value}
        shape = shapes[selection[0]]
        if field in ("width", "height") and self.lock_ratio.isChecked() and value > 0 and min(
                shape.width, shape.height) > 0:
            other = "width" if field == "height" else "height"
            ratio = getattr(shape, other) / getattr(shape, field)
            low_mm = self._from_unit(self.fields[other].minimum())
            value = max(low_mm / ratio, min(value, 1000 / ratio))
            updates = {field: value, other: value * ratio}
        if field == "radius":
            self.change_selected(**updates)
            return
        changed = tuple(replace(item, **updates) if index == selection[0] else item
                        for index, item in enumerate(shapes))
        self.commit_shapes(model.keep_reference(shapes, changed, selection, self.reference), selection)

    def change_selection_box(self, selection, field, value):
        """Several objects edit as one box: X and Y place its reference point, size scales keeping it fixed."""
        shapes = self.project.shapes
        if field not in ("x", "y", "width", "height"):
            return
        try:
            updated = model.edit_selection_bounds(shapes, selection, field, value, self.reference)
        except ValueError as error:
            self.message(str(error))
            self.refresh_selection()
            return
        self.commit_shapes(updated, selection)

    def change_action(self):
        if self.action.currentData() is not None:
            self.change_selected(action=self.action.currentData())

    def change_object_layer(self):
        """Properties → Layer: put the selection on a layer."""
        name = self.object_layer.currentData()
        if self.loading or not name:
            return
        if (refusal := model.layer_refusal(self.project, name)):
            self.refresh_selection()   # back to the layer it is on
            self.message(refusal, level="warning")
            return
        self.change_selected(layer=name)

    def commit_shapes(self, shapes, selection):
        project, refusal = model.with_shapes(self.history.current, shapes, getattr(self, "current_layer", None))
        self.history.commit(project)
        self.refresh(selection)
        if refusal:
            self.message(f"Could not assign new objects to a layer: {refusal}", level="warning")

    def styled(self, shape):
        """A new object takes the options bar's settings, as a Photoshop shape does."""
        radius = self._from_unit(self.new_radius.value()) if shape.kind == "Rounded rectangle" else shape.radius
        return replace(shape, action=self.new_action.currentData(), radius=radius)

    def add_default_shape(self):
        width, height = min(40, self.project.width), min(30, self.project.height)
        self.add_shape(model.Shape(model.shape_to_add(self.tool.currentData()),
                                   (self.project.width - width) / 2, (self.project.height - height) / 2,
                                   width, height))
        if self.tool_scroll.isHidden():
            self.toggle_panels()
        if self.sidebar.isHidden():
            self.set_sidebar_visible(True)
        # The position fields show with the Select tool; type the new shape's place at once.
        self.tool.setCurrentText("Select")
        self.refresh_context_options()
        field = self.context_fields["x"]

        def focus_position():
            field.setFocus()
            field.selectAll()

        QTimer.singleShot(0, self, focus_position)

    def add_shape(self, shape):
        count = len(self.project.shapes)
        self.commit_shapes(self.project.shapes + (self.styled(shape),), (count,))

    def copy(self, *, cut=False):
        global _clipboard
        selection = self.selection()
        if not selection:
            return
        if cut and self.refuse_locked(selection):
            return
        _clipboard = open_designs.copy(self.document, self.project, selection)
        if cut:
            self.delete()
        else:
            self.refresh_selection()

    def paste(self, *, in_front=False):
        """Studio pastes a copy just to the right of the original; Paste in
        Front puts it exactly on top."""
        if not _clipboard:
            return
        count = len(self.project.shapes)
        try:
            project, layered = open_designs.paste(self.document, self.project, _clipboard, offset=not in_front)
        except ValueError as error:
            self.message(str(error), level="warning")
            return
        added = range(count, len(project.shapes))
        if layered:
            self.history.commit(project)
            self.refresh(added)
        else:
            self.commit_shapes(project.shapes, added)

    def measurement(self):
        if not self.canvas.measure:
            return None
        return segment_measurement(*self.canvas.measure)

    def measured(self):
        found = self.measurement()
        if found is None:
            self.measure_label.setText("Drag across a known distance")
        else:
            length, angle = found
            self.measure_label.setText(f"{length:.2f} mm at {round(angle, 1) + 0.0:.1f}°")
        self.scale_to_button.setEnabled(bool(found and found[0] > 0.05 and self.selection()))

    def scale_to_length(self):
        """Photoshop's Ruler, applied: the measured distance becomes the length
        typed in, scaling the selection about the measurement's start."""
        found = self.measurement()
        selection = self.selection()
        if not found or not selection:
            return
        measured = found[0]
        length, accepted = QInputDialog.getDouble(
            self, "Scale to Length", "Real length of the measured distance (mm)", measured, 0.1, 1000, 2)
        if not accepted:
            return
        factor = length / measured
        start, end = self.canvas.measure
        try:
            shapes = model.scale_selection(self.project.shapes, selection, start, factor)
        except ValueError as error:
            self.message(str(error))
            return
        self.canvas.measure = (start, (start[0] + (end[0] - start[0]) * factor, start[1] + (end[1] - start[1]) * factor))
        self.commit_shapes(shapes, selection)
        self.message(f"Scaled by {factor:.4g} (measured distance: {length:g} mm).")

    CURSORS = {"Select": None, "Point Edit": None, "Type": Qt.CursorShape.IBeamCursor,
               "Hand": Qt.CursorShape.OpenHandCursor, "Zoom": Qt.CursorShape.PointingHandCursor,
               "Eyedropper": Qt.CursorShape.PointingHandCursor}
    POINT_ACTIONS = path_edit.POINT_ACTIONS

    def change_cursor(self):
        cursor = self.CURSORS.get(self.tool.currentData(), Qt.CursorShape.CrossCursor)
        if cursor is None:
            self.canvas.unsetCursor()
        else:
            self.canvas.setCursor(cursor)

    def nudge_step(self):
        return 1.0

    def point_action(self, name):
        """One of Studio's Point Editing toolbar actions on the chosen point."""
        if self.refuse_locked():
            return
        if name == "Simplify":
            self.convert_selection(True)
            return
        found = self.canvas.edited_nodes()
        i = self.canvas.node_point
        if not found or i is None or i >= len(found[1].points):
            self.message("Select a point with Point Edit first.")
            return
        index, nodes = found
        shape = self.project.shapes[index]
        try:
            pieces, chosen = path_edit.edit_point(shape, nodes, i, name)
        except ValueError as error:
            self.message(str(error))
            return
        shapes = self.project.shapes
        self.commit_shapes(shapes[:index] + pieces + shapes[index + 1:], (index,))
        self.canvas.node_point = chosen
        self.canvas.redraw()

    def transfer_properties(self, source):
        """Studio's Eyedropper (Transfer Properties): the clicked shape's cut
        style, line and fill go onto the selection."""
        selection = self.selection()
        if source is None:
            self.message("Click a shape to copy its properties.")
            return
        if not selection:
            self.message("Select target shapes, then click source shape.")
            return
        shape = self.project.shapes[source]
        self.change_selected(action=shape.action, stroke=shape.stroke, fill=shape.fill, sketch=shape.sketch,
                             edge=shape.edge, holder=shape.holder, **model.line_look(shape))

    def knife(self, start, end):
        """Studio's Knife: split every closed shape the line crosses (the
        selected ones, if any are selected)."""
        shapes = self.project.shapes
        targets = set(self.selection()) or set(range(len(shapes)))
        out, made = [], []
        try:
            for index, shape in enumerate(shapes):
                pieces = (model.slice_shape(shape, start, end) if index in targets and model.shown(self.project, shape)
                          and not model.locked(self.project, shape) and shape.closed and not shape.sticker and shape.kind != "Line"
                          else (shape,))
                if len(pieces) > 1:
                    made.extend(range(len(out), len(out) + len(pieces)))
                out.extend(pieces)
        except ValueError as error:
            self.message(str(error))
            return
        if not made:
            self.message("Drag across a closed shape to split it.")
            self.canvas.redraw()
            return
        self.commit_shapes(out, made)

    def erase_stroke(self, stroke):
        shapes = self.project.shapes
        targets = self.selection() or range(len(shapes))
        try:
            out, changed = model.erase(shapes, targets, stroke, self._from_unit(self.eraser_size.value()) / 2, self.project.layers)
        except ValueError as error:
            self.message(str(error))
            return
        if changed:
            self.commit_shapes(out, ())
        else:
            self.canvas.redraw()

    def arrange(self, where):
        """Bring to Front or Send to Back, keeping the selection's own order."""
        if not self.selection() or self.refuse_locked():
            return
        self.commit_shapes(*model.arrange(self.project.shapes, self.selection(), where))

    def fill_context_menu(self, menu):
        has = bool(self.selection())
        for label, call, enabled in (("Cut", lambda: self.copy(cut=True), has), ("Copy", self.copy, has),
                                     ("Paste", self.paste, bool(_clipboard)),
                                     ("Paste in Front", lambda: self.paste(in_front=True), bool(_clipboard)),
                                     ("Duplicate", self.duplicate, has), ("Delete", self.delete, has)):
            menu.addAction(label, call).setEnabled(enabled)
        menu.addSeparator()
        menu.addAction("Group", self.group).setEnabled(len(self.selection()) > 1)
        menu.addAction("Ungroup", lambda: self.group(release=True)).setEnabled(has)
        arrange = menu.addMenu("Arrange")
        arrange.addAction("Bring to Front", lambda: self.arrange("front"))
        arrange.addAction("Bring Forward", lambda: self.reorder(1))
        arrange.addAction("Send Backward", lambda: self.reorder(-1))
        arrange.addAction("Send to Back", lambda: self.arrange("back"))
        arrange.setEnabled(has)
        mirror = menu.addMenu("Mirror")
        mirror.addAction("Flip Horizontally", lambda: self.transform_objects("horizontal"))
        mirror.addAction("Flip Vertically", lambda: self.transform_objects("vertical"))
        mirror.setEnabled(has)
        menu.addSeparator()
        menu.addAction("Make Compound Path", lambda: self.modify_shapes("Make Compound Path")).setEnabled(
            len(self.selection()) > 1)
        menu.addAction("Release Compound Path", lambda: self.modify_shapes("Release Compound Path")).setEnabled(has)
        menu.addAction("Edit Points", lambda: self.tool.setCurrentText("Point Edit")).setEnabled(
            len(self.selection()) == 1)
        if not has:
            menu.addSeparator()
            menu.addAction("Select All", lambda: self.select(
                i for i, shape in enumerate(self.project.shapes) if model.selectable(self.project, shape)))
            menu.addAction(self.show_grid)

    def type_at(self, point):
        """Click existing text to edit it, or click elsewhere to create new text."""
        shapes = self.project.shapes
        tolerance = 5 / max(0.02, self.canvas.transform().m11())
        for index in range(len(shapes) - 1, -1, -1):
            shape = shapes[index]
            if model.shown(self.project, shape) and shape.text and model.hit(shape, (point.x(), point.y()), tolerance):
                self.select((index,))
                self.begin_text(index=index)
                return
        self.select(())
        self.begin_text(at=self.canvas.point(point))

    def refresh_tool_hint(self):
        tool = WORKSPACE_TOOLS[self.tool.currentIndex()]
        indices = self.selection()
        shapes = self.project.shapes
        shape = shapes[indices[0]] if len(indices) == 1 else None
        hint = contextual_hint(
            tool,
            shape_count=len(shapes),
            selected_count=len(indices),
            is_sticker=bool(shape and shape.sticker),
            is_text=bool(shape and shape.text),
            needs_trace=bool(shape and shape.sticker and not shape.contours),
            node_selected=self.canvas.node_point is not None and bool(self.canvas.edited_nodes()),
        )
        self.tool_hint.setText(hint)
        self.tool_hint.setToolTip(f"{tool.tooltip}\n{hint}" if hint != tool.hint else tool.tooltip)
        self._update_footer_compact()

    def change_tool(self):
        if not self._restoring_ui and self.dock.sending():
            self.dock.show_send(False)   # a tool is for the design, which Send's preview covers
        self.canvas.setFocus()
        self.canvas.cancel()
        self.canvas.polygon.clear()
        qt_rhinestone.stop(self)
        tool = WORKSPACE_TOOLS[self.tool.currentIndex()]
        self.change_cursor()
        self.draw_options.setVisible(tool.name in DRAWING_TOOLS and tool.name != "Type")
        self.radius_option.setVisible(tool.name == "Rounded rectangle")
        self.sides_option.setVisible(tool.name == "Regular Polygon")
        self.close_polygon.setVisible(tool.name in CLICK_PATH_TOOLS)
        self.eraser_options.setVisible(tool.name == "Eraser")
        point_edit = tool.name == "Point Edit"
        self.adaptive_points.setVisible(point_edit)
        cue = "Press [ or ] to select a point, and arrow keys to move it."
        self.tool_hint.setMinimumWidth(self.tool_hint.fontMetrics().horizontalAdvance(cue) + 24 if point_edit else 0)
        self.measure_options.setVisible(tool.name == "Measure")
        self.canvas.measure = None
        self.measured()
        self.refresh_tool_hint()
        self.refresh_context_options()
        if not self.loading:
            self.refresh_selection()  # the Text section follows the Text tool
        self.canvas.redraw()

    def palette_commands(self):
        from .command_palette import PaletteCommand

        cmds = [
            PaletteCommand("Open Properties", "Panel", lambda: self.dock.open("properties"), "", "cut fill line"),
            PaletteCommand("Open Page Setup", "Panel", self.open_page_setup, "Ctrl+F1", "media mat registration marks"),
            PaletteCommand("Open Transform", "Panel", lambda: self.dock.open("transform"), "", "scale rotate shear move"),
            PaletteCommand("Open Offset", "Panel", lambda: self.dock.open("offset"), "", "outline inset contour"),
            PaletteCommand("Open Warp", "Panel", lambda: self.dock.open("warp"), "", "arc arch bulge wave bend text"),
            PaletteCommand("Open Rhinestones", "Panel", lambda: self.dock.open("rhinestone"), "", "stones gems hotfix template"),
            PaletteCommand("Open Emboss", "Panel", lambda: self.dock.open("emboss"), "", "deboss score press mirror"),
            PaletteCommand("Open Replicate", "Panel", lambda: self.dock.open("replicate"), "", "grid copy mirror fill"),
            PaletteCommand("Open Path Operations", "Panel", lambda: self.dock.open("modify"), "", "weld subtract boolean"),
            PaletteCommand("Open Trace", "Panel", lambda: self.dock.open("trace"), "", "image sticker vectorize"),
            PaletteCommand("Open Nest", "Panel", lambda: self.dock.open("nesting"), "", "pack layout arrange"),
            PaletteCommand("Open Grid and Guides", "Panel", lambda: self.dock.open("grid"), "Ctrl+F4", "snap rulers"),
            PaletteCommand("Review in Send", "Workspace", self.open_send, "Ctrl+F2", "cut send"),
            PaletteCommand("New Design", "File", self.new_project, "Ctrl+N", "blank"),
            PaletteCommand("Open…", "File", self.open_from_menu, "Ctrl+O", "load project"),
            PaletteCommand("Save", "File", self.save, "Ctrl+S", "write"),
            PaletteCommand("Close Design", "File", self.close_design, "Ctrl+W", "tab"),
            PaletteCommand("Next Design", "View", lambda: self.step_tab(1), "Ctrl+Tab", "switch tab"),
            PaletteCommand("Previous Design", "View", lambda: self.step_tab(-1), "Ctrl+Shift+Tab", "switch tab"),
            PaletteCommand("Import…", "File", self.import_art, "Ctrl+Shift+O", "svg dxf pdf studio3"),
            PaletteCommand("Library…", "File", self.open_library, "", "saved shapes"),
            PaletteCommand("Export Print & Cut…", "File", self.export_stickers, "", "pdf zip sticker"),
            PaletteCommand("Tile Design…", "File", self.open_tiles, "", "split oversized large sheets poster banner"),
            PaletteCommand("Export Studio3 File…", "File", self.export_studio3, "", "silhouette"),
            PaletteCommand("Place Image…", "Image", self.place_sticker, "", "png jpg photo"),
            PaletteCommand("Trace and Bleed…", "Image", self.trace_sticker, "", "sticker outline"),
            PaletteCommand("Add or Edit Text", "Object", self.text_dialog, "", "type font"),
            PaletteCommand("Group", "Object", self.group, "Ctrl+G", ""),
            PaletteCommand("Ungroup", "Object", lambda: self.group(release=True), "Ctrl+Shift+G", ""),
            PaletteCommand("Duplicate", "Edit", self.duplicate, "Ctrl+D", "copy"),
            PaletteCommand("Convert to Path", "Path", lambda: self.convert_selection(False), "", "outline"),
            PaletteCommand("Simplify", "Path", lambda: self.convert_selection(True), "Ctrl+J", "reduce points"),
            PaletteCommand("Fit to Page", "View", self.canvas.fit_page, "Ctrl+0", "zoom"),
            PaletteCommand("Fit to Mat", "View", self.canvas.fit_mat, "Ctrl+Alt+0", "zoom"),
            PaletteCommand("Fit to Selection", "View", self.canvas.fit_selection, "Ctrl+Shift+0", "zoom"),
            PaletteCommand("Page Focus", "View", self.page_focus.trigger, "", "mat"),
            PaletteCommand("Show or Hide Panels", "View", self.toggle_panels, "F9", "fullscreen"),
            PaletteCommand("Switch Units to Millimeters (mm)", "View", lambda: self.set_unit("mm"), "", "metric"),
            PaletteCommand("Switch Units to Inches (in)", "View", lambda: self.set_unit("in"), "", "imperial"),
        ]
        for op in (*model.PATH_OPERATIONS, "Detach Lines"):
            cmds.append(PaletteCommand(op, "Path", lambda name=op: self.modify_shapes(name),
                                       "Ctrl+Shift+W" if op == "Weld" else "", "boolean modify"))
        for shape_name in design_tools.BASIC_SHAPES:
            cmds.append(PaletteCommand(
                f"Add {shape_name}", "Shape",
                lambda n=shape_name: self.add_shape(design_tools.basic_shape(n, self.project.width, self.project.height)),
                "", "basic shape insert",
            ))
        return cmds

    def open_command_palette(self):
        from .qt_controls import CommandPaletteDialog

        dialog = CommandPaletteDialog(self, self.palette_commands())
        self.command_palette_dialog = dialog
        dialog.exec()
        return dialog

    def undo(self):
        self.finish_text()
        selection = self.selection()
        self.canvas.cancel()
        self.history.undo()
        self.refresh(selection)

    def redo(self):
        self.finish_text()
        selection = self.selection()
        self.canvas.cancel()
        self.history.redo()
        self.refresh(selection)

    def delete(self):
        if self.refuse_locked():
            return
        if self.tool.currentData() == "Point Edit" and self.canvas.node_point is not None \
                and self.canvas.edited_nodes():
            self.point_action("Delete Point")
            return
        selected = set(self.selection())
        self.commit_shapes((shape for i, shape in enumerate(self.project.shapes) if i not in selected), ())

    def reorder(self, step):
        selection = self.selection()
        if selection and self.refuse_locked():
            return
        shapes = list(self.project.shapes)
        cursor = sorted(selection, reverse=step > 0)
        if not cursor or not all(0 <= i+step < len(shapes) for i in cursor):
            return
        for i in cursor:
            shapes[i+step], shapes[i] = shapes[i], shapes[i+step]
        self.commit_shapes(shapes, tuple(i+step for i in selection))

    def duplicate(self):
        shapes, selection = self.project.shapes, self.selection()
        try:
            copies = model.duplicate(shapes, selection)
        except ValueError as error:
            self.message(str(error))
        else:
            self.commit_shapes(copies, range(len(shapes), len(copies)))

    def group(self, *, release=False):
        selection = self.selection()
        if selection and self.refuse_locked():
            return
        shapes = self.project.shapes
        members = {member for index in selection for member in model.group_members(shapes, index)}
        self.commit_shapes(model.group_selection(shapes, selection, release=release), members)

    def replicate_from_panel(self):
        self.hold_preview()
        error = self.replicate(self.columns.value(), self.rows.value(), self.x_gap.value(), self.y_gap.value())
        if error:
            self.message(error)

    def replicate(self, columns, rows, x_gap, y_gap):
        shapes, selection = self.project.shapes, self.selection()
        try:
            copies = model.replicate(shapes, selection, columns, rows, x_gap, y_gap)
        except ValueError as error:
            return str(error)
        self.commit_shapes(copies, (*selection, *range(len(shapes), len(copies))))
        return None

    def load_vector(self, path):
        try:
            return importer.load(path)
        except importer.InkscapePageRequired as error:
            page, ok = QInputDialog.getInt(self, "Choose a Page", f"{error.kind} page", 1, 1, error.count)
            return importer.load(path, page=page) if ok else None

    def open_from_menu(self):
        """File › Open…: a design to edit. While Send is on view it is Send's Open…, which also
        takes a cut file for Send and a printed sheet."""
        if self.dock.sending() and self.open_for_send is not None:
            self.open_for_send()
        else:
            self.open_project()

    def open_project(self):
        self.finish_text()
        value, _ = QFileDialog.getOpenFileName(self, "Open Design", "", DESIGN_FILTER)
        if value:
            self.open_path(Path(value))

    def open_path(self, path):
        self.finish_text()
        if (opened := self.designs.holding(path)) is not None:
            self.show_design(opened)
            self.message(open_designs.already_open(path.name))
            return
        native = path.suffix.casefold() == ".scc-template"
        package_note = ""
        try:
            package = None
            if path.suffix.casefold() == ".2mf":
                package = twomf.read(path)
                names = twomf.install_all(package, self.device.name, path.stem)
                package_note = twomf.cutter_note(package, self.device.name)
            if package is not None and package.project is not None:
                project, details = twomf.project_for(package, names), ""
            elif native or path.suffix.casefold() == ".stencilcraft":
                project, details = model.open_design(path, legacy_registration=self.project.registration)
            else:
                drawing = self.load_vector(path)
                if drawing is None:
                    return
                shapes, details = model.editable_import(drawing)
                size = drawing.page_size_mm or (self.project.width, self.project.height)
                if not all(1 <= value <= model.SHAPE_LIMIT for value in size):
                    raise ValueError("Design supports page dimensions from 1 to 1,000 mm.")
                registration, mark_note = model.document_registration(drawing)
                details = " ".join(filter(None, (details, mark_note)))
                project = model.Project(*size, shapes, registration, mat=self.project.mat)
        except (ValueError, OSError) as error:
            self.message(str(error), level="warning")
            return
        self.open_document(project, path if native else None, path.name)
        qt_stencilcraft.opened(self, path)
        self.remember_design(path)
        notice = " ".join(filter(None, (design_text.unavailable_fonts(project) or details, package_note)))
        if notice:
            self.message(notice, kind="" if native else "import")

    def import_art(self):
        """One Import… for artwork and images, routed by file type."""
        self.finish_text()
        patterns = DESIGN_FILTER.split(";;")[-1].split("(")[1].rstrip(")") + " " + " ".join(
            f"*{suffix} *{suffix.upper()}" for suffix in sticker_assets.SUFFIXES)
        value, _ = QFileDialog.getOpenFileName(self, "Import", "", f"Artwork and images ({patterns})")
        if value:
            self.open_dropped([Path(value)])

    def import_art_path(self, path):
        self.finish_text()
        if qt_stencilcraft.import_design(self, path):
            return
        try:
            drawing = self.load_vector(path)
            if drawing is not None:
                shapes, details = model.editable_import(drawing)
                shapes = model.import_as_group(self.project.shapes, shapes)
                start = len(self.project.shapes)
                self.commit_shapes(self.project.shapes + shapes, range(start, start + len(shapes)))
                self.message(details, kind="import")
        except (ValueError, OSError) as error:
            self.message(str(error), level="warning")

    def open_dropped(self, paths):
        """Files dropped on the canvas, opened by the command for each kind."""
        drop = design_tools.sort_drop(paths)
        if drop.refusal:
            self.message(drop.refusal, level="warning")
            return
        if drop.project is not None:
            self.open_path(drop.project)
        for path in drop.artwork:
            self.import_art_path(path)
        for path in drop.images:
            self.place_image_path(path)
        if drop.notice:
            self.message(drop.notice, level="warning")

    def replace_document(self, project, path=None, source=None, *, keep_view=False):
        """Put a design in the open tab, in place of the one there. `keep_view`: the page is the one on
        view already (Send drew its job again), so the zoom and position stay where they are."""
        self._leave_design()
        self.designs.replace(Document(project, path, source))
        self._enter_design((0,) if project.shapes else (), keep_view=keep_view)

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
        self._enter_design(document.view.get("selection", ()))
        if self.on_tab_chosen is not None:
            self.on_tab_chosen()

    def step_tab(self, step):
        self.show_design(self.designs.neighbor(step))

    def _settle_edits(self):
        """Finish what is being typed or drawn, in the design it belongs to."""
        for window in (self.layer_details, self):
            focused = window.focusWidget()
            if focused not in (None, self.text_box, self.design_tabs) and not self.dock.in_send(focused):
                focused.clearFocus()   # a field takes what was typed when focus leaves it
        self.finish_text()
        if len(set(self.canvas.polygon)) > 1:
            self.canvas.finish_polygon()

    def _grid_controls(self):
        return ((self.spacing, "value", "setValue"), (self.grid_divisions, "value", "setValue"),
                (self.grid_style, "currentIndex", "setCurrentIndex"), (self.show_grid, "isChecked", "setChecked"),
                (self.snap, "isChecked", "setChecked"), (self.smart_snap, "isChecked", "setChecked"))

    def _leave_design(self):
        self._settle_edits()
        self.layer_details.hide()
        self.canvas.cancel()
        self.canvas.polygon.clear()
        self.canvas.trace_area = self.canvas.measure = None
        self.center_check.setChecked(False)
        self.notice_bar.hide()
        self.notice_label.setText("")
        canvas = self.canvas
        self.document.custom_page = self.media.currentData() == "Custom"
        self.document.view = {
            "selection": self.selection(),
            "zoom": None if canvas.fitted else (
                canvas.transform(), canvas.fit_scale,
                canvas.mapToScene(canvas.viewport().rect()).boundingRect().center()),
            "grid": tuple(getattr(widget, read)() for widget, read, _write in self._grid_controls()),
        }

    def _enter_design(self, selection, *, keep_view=False):
        document, canvas = self.document, self.canvas
        prev, self.loading = self.loading, True
        self.media.setCurrentIndex(self.media.findData("Custom") if document.custom_page else 0)
        self.loading = prev
        for (widget, read, write), value in zip(self._grid_controls(), document.view.get("grid", ())):
            if getattr(widget, read)() != value:
                getattr(widget, write)(value)
        # The selection is the one this design had, not a new one that would change its current layer.
        self._layer_selection = tuple(selection)
        self.refresh(selection)
        if keep_view:
            pass
        elif (zoom := document.view.get("zoom")) is None:
            canvas.fit()
        else:
            transform, canvas.fit_scale, center = zoom
            canvas.setTransform(transform)
            canvas.look_at(center)
            canvas.fitted = False
            canvas.zoom_changed.emit(canvas.actual_percent())
        if not self.design_tabs.hasFocus() and not self.dock.sending():
            canvas.setFocus()

    def refresh_tabs(self):
        tabs, designs = self.design_tabs, self.designs
        with QSignalBlocker(tabs):
            while tabs.count() > len(designs):
                tabs.removeTab(tabs.count() - 1)
            while tabs.count() < len(designs):
                tabs.addTab("")
            for at, (label, tip) in enumerate(zip(designs.labels(), designs.tooltips())):
                label = label.replace("&", "&&")   # a single one marks a keyboard shortcut
                if tabs.tabText(at) != label:
                    tabs.setTabText(at, label)
                tabs.setTabToolTip(at, tip)
            tabs.setCurrentIndex(designs.index)
        several = len(designs) > 1
        tabs.setVisible(several)
        self.next_tab_action.setEnabled(several)
        self.previous_tab_action.setEnabled(several)

    def _tab_clicked(self, at):
        if 0 <= at < len(self.designs):
            self.show_design(self.designs.documents[at])

    def close_design(self, document=None):
        """Close a tab, asking first if it has unsaved changes. Closing the last one leaves a blank design."""
        document, shown = document or self.document, self.document
        if document is shown:
            self._settle_edits()
        if document.dirty:
            self.show_design(document)   # the question is about the design on screen
            if not self.may_replace():
                return False
        if len(self.designs) == 1:
            project = self.project
            self.replace_document(model.Project(project.width, project.height, (), project.registration, project.mat))
            return True
        if document is self.document:
            self._leave_design()
        self.designs.remove(document)
        if shown is not document:
            self.show_design(shown)
            self.refresh_tabs()
        else:
            self._enter_design(self.document.view.get("selection", ()))
            if self.on_tab_chosen is not None:
                self.on_tab_chosen()
        return True

    def may_close(self):
        """Ask about every design with unsaved changes before the window closes."""
        self._settle_edits()
        for document in self.designs.unsaved():
            self.show_design(document)
            if not self.may_replace():
                return False
        return True

    def new_project(self):
        """File > New: the New Document dialog chooses the page."""
        self.finish_text()
        return self.new_document()

    def new_document(self):
        """Show the New Document dialog; Create makes the page it describes."""
        from .qt_new_document import NewDocumentDialog

        dialog = getattr(self, "new_document_dialog", None)
        if dialog is None or not dialog.isVisible():
            dialog = NewDocumentDialog(self, unit=self.unit, mat=self.project.mat)
            dialog.created.connect(self.create_document)
            self.new_document_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def create_document(self, details):
        """A page from New Document, in a tab of its own, and kept in Recent."""
        project = new_document.project_for(details)
        self.open_document(project, source=details.name or None)
        try:
            new_document.remember_page(details.name, project.width, project.height, project.mat,
                                       project.registration is not None, details.layout)
        except OSError as error:
            self.message(f"Could not save recent size. {error}", level="warning")

    def may_replace(self):
        if self.project == self.saved:
            return True
        name = self.document.name
        choice = QMessageBox.question(self, "Save Design?", f"Save changes to {name}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        if choice == QMessageBox.StandardButton.Save:
            return self.save()
        return choice == QMessageBox.StandardButton.Discard

    def open_library(self):
        """Studio's Library: the user's own designs, kept offline."""
        from .qt_library import LibraryDialog

        self.library_dialog = LibraryDialog(self)
        self.library_dialog.open()

    @staticmethod
    def remember_design(path):
        """Open Recent only: the design itself is already open or saved."""
        try:
            config.remember_design(path)
        except OSError:
            pass

    def clear_recent(self):
        try:
            config.clear_recent_designs()
        except OSError as error:
            self.message(f"Could not clear recent designs. {error}", level="warning")

    def fill_recent_menu(self):
        """Studio's Open Recent: designs opened or saved, newest first."""
        menu = self.recent_menu
        menu.clear()
        recent = config.recent_designs()
        for path in recent:
            action = menu.addAction(path.name, lambda path=path: self.open_path(path))
            action.setToolTip(str(path))
        if recent:
            menu.addSeparator()
        clear = menu.addAction("Clear Recent", self.clear_recent)
        clear.setEnabled(bool(recent))

    def save_selection(self):
        """Studio's Save Selection: the selected objects as a new design file;
        the open design keeps its own name and unsaved state."""
        self.finish_text()
        try:
            project = model.selection_project(self.project, self.selection())
        except ValueError as error:
            self.message(str(error), level="warning")
            return
        value, _ = QFileDialog.getSaveFileName(self, "Save Selection", str(config.design_folder() / "selection.scc-template"),
                                               "Design projects (*.scc-template)")
        if not value:
            return
        path = Path(value)
        if path.suffix.casefold() != ".scc-template":
            path = path.with_name(path.name + ".scc-template")
        try:
            model.save_project(path, project)
        except (OSError, ValueError) as error:
            self.message(str(error), level="warning")
            return
        self.remember_design(path)
        saved_unit = "object" if len(project.shapes) == 1 else "objects"
        self.message(f"Saved {len(project.shapes)} {saved_unit} to {path.name}.")

    def source_stem(self):
        """A file name for the unsaved design: its source file's, or the name typed in New Design, which
        may hold a period, a slash, or a Windows drive or path separator."""
        name = self.source or ""
        path = Path(name)
        if f"*{path.suffix.lower()}" in sources.OPEN_PATTERNS:
            name = path.stem
        return name.translate(str.maketrans("/\\:", "---")).strip(". ") or "design"

    def save(self, *, as_new=False):
        self.finish_text()
        path = self.path
        if path is None or as_new:
            default = str(path) if path else str(
                config.design_folder() / f"{self.source_stem()}.scc-template")
            value, _ = QFileDialog.getSaveFileName(self, "Save Design", default, "Design projects (*.scc-template);;"
                                                   "StencilCraft documents (*.stencilcraft)")
            if not value:
                return False
            path = Path(value)
            if path.suffix.casefold() not in (".scc-template", ".stencilcraft"):
                path = path.with_name(path.name + ".scc-template")
                if path.exists():
                    self.message(f"Select {path.name} to overwrite it.", level="warning")
                    return False
        if self.designs.holding(path, besides=self.document) is not None:
            self.message(open_designs.path_in_use(path), level="warning")
            return False
        try:
            notes = qt_stencilcraft.save_design(self, path)
        except (OSError, ValueError) as error:
            self.message(str(error), level="warning")
            return False
        self.path, self.saved = path, self.project
        self.remember_design(path)
        self.refresh_status()
        self.message(" ".join([f"Saved {path.name}.", *(notes or ())]))
        return True
