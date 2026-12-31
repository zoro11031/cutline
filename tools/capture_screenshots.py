#!/usr/bin/env python3
"""Capture the README screenshots from the Qt app, offscreen.

Runs against a scratch settings folder and a simulated Cameo 4, so the
pictures do not depend on this machine's presets and no cutter is opened.
"""

import dataclasses
import os
import pathlib
import subprocess
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_scratch = tempfile.TemporaryDirectory()
os.environ["CUTLINE_CONFIG"] = str(pathlib.Path(_scratch.name) / "config")
os.environ["CUTLINE_TEMPLATES"] = str(pathlib.Path(_scratch.name) / "templates")

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cutline import cutters, editor_model, graphtec, qt_gui, template, transport  # noqa: E402

SCREENSHOTS_DIR = ROOT / "screenshots"
SIZE = (1280, 800)


def _window():
    window = qt_gui.Window()
    window.resize(*SIZE)
    window.refresh_usb()
    window.show()
    QApplication.processEvents()
    if window.job is None:
        window.rebuild()
    return window


def _save(app, widget, name):
    app.processEvents()
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage
    top = widget.window()
    if top is widget:
        img = top.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
        img.save(str(SCREENSHOTS_DIR / name))
    else:
        top_left = widget.mapTo(top, QPoint(0, 0))
        area = QRect(top_left.x(), top_left.y(),
                     widget.width(), widget.height()).intersected(top.rect())
        img = top.grab(area).toImage().convertToFormat(QImage.Format.Format_RGB888)
        img.save(str(SCREENSHOTS_DIR / name))
    print(f"Captured screenshots/{name}")


def capture_all():
    SCREENSHOTS_DIR.mkdir(exist_ok=True)
    app = QApplication.instance() or QApplication([])
    # As the app's own start-up does: the pictures show the theme a new install gets.
    qt_gui.apply_saved_appearance(app)
    device = graphtec.device_by_name("Silhouette Cameo 4")
    def simulated_status(window, *_args, **_kwargs):
        window.set_cutter_status("Cutter status not checked.")

    with mock.patch.object(transport, "usb_endpoints", return_value=[(device, "", (1, 2))]), \
            mock.patch.object(cutters, "wireless_choices", return_value={}), \
            mock.patch.object(qt_gui.Window, "check_device", simulated_status), \
            mock.patch.object(transport, "open_transport", side_effect=transport.NotFound("screenshot")):
        # 1. Design, with the eight-up sheet and its first card selected.
        win = _window()
        with mock.patch.object(win, "message", side_effect=RuntimeError):
            win.open_design()
        design = win.design
        cards = tuple(editor_model.Shape("Rounded rectangle", c.x, c.y, c.w, c.h, radius=3)
                      for c in win.job.grid.cards)
        design.replace_document(dataclasses.replace(design.project, shapes=cards))
        design.select((0,))
        design.dock.open("transform")
        app.processEvents()
        design.canvas.fit()
        _save(app, win, "design-workspace.png")

        # 2. Send, with the default card sheet ready to check and cut, and
        # Layout and Printed Sheet collapsed to their one-line summaries.
        win = _window()
        for name in ("Layout", "Sheet"):
            win.tabs.set_expanded(win.tab(name), False)
        QApplication.processEvents()
        win.tabs.verticalScrollBar().setValue(0)
        _save(app, win, "send-workspace.png")
        for name in ("Layout", "Sheet"):
            win.tabs.set_expanded(win.tab(name), True)

        # 3. Sheet: a printed sheet's marks measured against the template.
        win = _window()
        with tempfile.TemporaryDirectory() as temp:
            proof_svg = pathlib.Path(temp) / "proof.svg"
            pdf_path = pathlib.Path(temp) / "proof.pdf"
            job = win.job
            art = ""
            for c in job.grid.cards:
                art += (f'<rect x="{c.x + 1:.2f}" y="{c.y + 1:.2f}" width="{c.w - 2:.2f}" '
                        f'height="{c.h - 2:.2f}" rx="3" fill="#264653"/>'
                        f'<rect x="{c.x + 5:.2f}" y="{c.y + 5:.2f}" width="{c.w - 10:.2f}" '
                        f'height="{c.h * 0.5:.2f}" rx="2" fill="#e9c46a"/>'
                        f'<rect x="{c.x + 5:.2f}" y="{c.y + 8 + c.h * 0.5:.2f}" width="{c.w - 10:.2f}" '
                        f'height="{c.h * 0.32:.2f}" rx="2" fill="#f4f1de"/>')
            svg = template.write_svg(None, job.grid, job.paths, mk=job.marks, proof=True)
            proof_svg.write_text(svg.replace('<g id="cut"', f'<g id="artwork">{art}</g><g id="cut"'))
            subprocess.run(["rsvg-convert", "-f", "pdf", "-o", str(pdf_path), str(proof_svg)], check=True)
            win.pdf = pdf_path
            win.sheet_file.setText(pdf_path.name)
            with mock.patch.object(win.tasks, "run", side_effect=lambda work, done: done(work(), None)):
                win.measure_sheet()
            win.tabs.setCurrentIndex(win.tab("Sheet"))
            _save(app, win, "sheet-alignment.png")

        # 4. Dial In a Material.
        win = _window()
        win.open_material_guide()
        scroll = win.tabs.widget(win.tab("Send"))
        QApplication.processEvents()
        scroll.verticalScrollBar().setValue(win.guide_box.mapTo(scroll.widget(), QPoint()).y() - 12)
        _save(app, win, "material-guide.png")

        # Edit > Preferences.
        win = _window()
        dialog = win.open_preferences()
        _save(app, dialog, "preferences.png")
        dialog.close()
        win.close()

        # 5. Staged Passes: a four-pass cut in three stages.
        win = _window()
        win.tabs.setCurrentIndex(win.tab("Send"))
        win.set_blade_settings(graphtec.CutSettings().with_stages((
            graphtec.PassStage(8, 6, 6), graphtec.PassStage(16, 4, 6, 2), graphtec.PassStage(28, 3, 6))))
        dialog = win.edit_staged_passes()
        _save(app, dialog, "staged-passes.png")
        dialog.close()

        # 6. Design's Layers list: the cards' outlines and an inner kiss cut, each layer with its material.
        win = _window()
        with mock.patch.object(win, "message", side_effect=RuntimeError):
            win.open_design()
        design = win.design
        outlines = tuple(editor_model.Shape("Rounded rectangle", c.x, c.y, c.w, c.h, radius=3, layer="Die cut")
                         for c in win.job.grid.cards)
        kiss = tuple(editor_model.Shape("Rounded rectangle", c.x + 6, c.y + 6, c.w - 12, c.h * 0.5, radius=2,
                                        layer="Kiss cut") for c in win.job.grid.cards[:3])
        layers = (editor_model.Layer("Kiss cut", material="Clear Sticker Paper", overrides=(("force", 7),)),
                  editor_model.Layer("Die cut", material="Cardstock", holder=2),
                  editor_model.Layer("Print only", cut=False))
        design.replace_document(dataclasses.replace(design.project, shapes=kiss + outlines, layers=layers))
        design.current_layer = "Kiss cut"
        design.collapsed_layers = {"Die cut"}   # so the panel shows every layer and one opened
        design.refresh(())
        design.dock.top.select("layers")   # the Layers tab, beside Properties
        design.open_layer_options()
        app.processEvents()
        design.canvas.fit()
        app.processEvents()
        # Layer Options is a window of its own: drawn over the canvas, beside the Layers list it belongs to.
        shot, options = win.grab(), design.layer_details.grab()
        painter = QPainter(shot)
        painter.drawPixmap(shot.width() - options.width() - 320, 110, options)
        painter.end()
        shot.save(str(SCREENSHOTS_DIR / "design-layers.png"))
        print("Captured screenshots/design-layers.png")

        # 7. Tool Path: the eight-up sheet, two passes, part-way through the second.
        win = _window()
        win.tabs.setCurrentIndex(win.tab("Send"))
        win.blade["passes"].setValue(2)
        win.toolpath_toggle.setChecked(True)
        win.toolpath_bar.color.setCurrentIndex(win.toolpath_bar.color.findData("pass"))
        win.toolpath_bar.position.setValue(690)
        _save(app, win, "tool-path.png")

        # 8. New Document, as it first opens.
        win = _window()
        with mock.patch.object(win, "message", side_effect=RuntimeError):
            win.open_design()
        dialog = win.design.new_project()
        _save(app, dialog, "new-design.png")

        # 9. Tile Design: a poster split across Letter sheets.
        from cutline.qt_design_tiles import TileDialog
        shapes = (editor_model.Shape("Rounded rectangle", 10, 10, 580, 380, radius=20, fill="#dbe8f4"),
                  editor_model.Shape("Ellipse", 60, 60, 280, 280, fill="#d98a3d"),
                  editor_model.Shape("Rectangle", 400, 110, 120, 180, rotation=15, fill="#4a7f55"))
        dialog = TileDialog(editor_model.Project(600, 400, shapes), win)
        dialog.show()
        _save(app, dialog, "tile-design.png")
        dialog.close()

        # 10. Matrix Copy: gift tags spread over several Letter sheets.
        from cutline import matrix_copy
        from cutline.qt_matrix_copy import MatrixCopyDialog
        tag = editor_model.Project(215.9, 279.4, (
            editor_model.Shape("Rounded rectangle", 10, 10, 45, 70, radius=6),
            editor_model.Shape("Ellipse", 29.5, 16, 6, 6))).artwork(editor_model.ALL_ACTIONS)
        dialog = MatrixCopyDialog(tag, (215.9, 279.4), win, options=matrix_copy.Options(fill=True, total=40))
        dialog.show()
        _save(app, dialog, "matrix-copy.png")
        dialog.close()

        # 11. Nest Job: a scattered design packed onto a Letter sheet.
        from cutline.qt_nest_job import NestJobDialog
        frame = ((0, 0), (1, 0), (1, 1), (0, 1)), ((.12, .12), (.88, .12), (.88, .88), (.12, .88))
        corner = (0, 0), (.25, 0), (.25, .75), (1, .75), (1, 1), (0, 1)
        parts = [editor_model.Shape("Compound", 0, 0, 120, 100, contours=frame),
                 *(editor_model.Shape("Path", 200 + 100 * i, 0, 60, 60, points=corner) for i in range(4)),
                 *(editor_model.Shape("Ellipse", 60 * i, 150, 26, 26) for i in range(9)),
                 *(editor_model.Shape("Rounded rectangle", 60 * i, 200, 34, 20, radius=4) for i in range(8))]
        dialog = NestJobDialog(editor_model.Project(900, 900, tuple(parts)).artwork(editor_model.ALL_ACTIONS),
                               (215.9, 279.4), win)
        dialog.show()
        _save(app, dialog, "nest-job.png")
        dialog.close()


if __name__ == "__main__":
    capture_all()
