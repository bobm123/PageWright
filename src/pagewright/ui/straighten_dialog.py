"""Tools > Straighten Page: rotate a page image by a small angle.

For a flatbed scan that lay a little askew: it needs no flattening,
only turning. The page turns live in the view, under a fixed grid of
level and upright guide lines, as the angle is typed, stepped with
[ and ] (0.05 deg, Shift 0.5 deg), or read off the page: Level a
Line, then click two points on a line that should be level or upright
(the drawing's frame, a datum line). The line is turned to whichever
of the two is nearer.

Add as Page puts the straightened page into the job, after the page
it came from; Save writes it to a file of your choosing. Both go
through `jobs.straighten`, the same code the `straighten` subcommand
runs. The original is never overwritten.

Angles are positive clockwise on screen, as in core/straighten.py and
Qt's `setRotation`.
"""

import os

from PySide6.QtCore import QLineF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QVBoxLayout, QWidget)

from ..core import image_io, jobs
from ..core import straighten as sg
from .display import ndarray_to_qpixmap
from .zoom import anchor_under_cursor, wheel_zoom

STEP_DEG = 0.05
STEP_BIG_DEG = 0.5
GUIDE_SPACING_PX = 60
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)"


class _View(QGraphicsView):
    """Wheel zoom, drag to pan, guide lines that stay level whatever
    the page does; a click goes to the dialog while a line is being
    picked, and [ ] turn the page."""

    def __init__(self, dialog):
        super().__init__(dialog)
        self._dialog = dialog
        self.setFocusPolicy(Qt.StrongFocus)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        anchor_under_cursor(self)

    def wheelEvent(self, event):
        if wheel_zoom(self, event):
            self.viewport().update()       # the guides are per-viewport
        else:
            super().wheelEvent(event)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.viewport().update()

    def mousePressEvent(self, event):
        if self._dialog.picking() and event.button() == Qt.LeftButton:
            self._dialog.pick(self.mapToScene(event.position().toPoint()))
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if not self._dialog.key(event.key(), event.modifiers()):
            super().keyPressEvent(event)

    def drawForeground(self, painter, rect):
        painter.save()
        painter.resetTransform()           # viewport pixels: always level
        pen = QPen(QColor(0, 150, 255, 90))
        pen.setWidth(1)
        painter.setPen(pen)
        w, h = self.viewport().width(), self.viewport().height()
        lines = [QLineF(x, 0, x, h)
                 for x in range(GUIDE_SPACING_PX, w, GUIDE_SPACING_PX)]
        lines += [QLineF(0, y, w, y)
                  for y in range(GUIDE_SPACING_PX, h, GUIDE_SPACING_PX)]
        painter.drawLines(lines)
        painter.restore()


class StraightenDialog(QDialog):
    """Turn a page until it is square and write it as a new image.

    After exec(), `page_path` is the straightened image if the user
    chose Add as Page, and `opened_path` the saved one if they asked
    to open it; else None."""

    def __init__(self, parent=None, path=None):
        super().__init__(parent)
        self.setWindowTitle("Straighten Page")
        self.resize(1200, 800)
        self.opened_path = None
        self.page_path = None
        self._path = None
        self._picking = False
        self._first = None             # first click, in the page's pixels

        self._scene = QGraphicsScene(self)
        self._view = _View(self)
        self._view.setScene(self._scene)
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.SmoothTransformation)
        self._scene.addItem(self._item)
        pen = QPen(QColor(220, 0, 0))
        pen.setCosmetic(True)
        pen.setWidth(2)
        mark = QPainterPath()
        for (x0, y0, x1, y1) in ((-8, 0, 8, 0), (0, -8, 0, 8)):
            mark.moveTo(x0, y0)
            mark.lineTo(x1, y1)
        self._mark = QGraphicsPathItem(mark)
        self._mark.setPen(pen)
        self._mark.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self._mark.setZValue(2)
        self._mark.hide()
        self._scene.addItem(self._mark)

        self._lbl = QLabel("(none)", self)
        self._lbl.setWordWrap(True)
        btn_image = QPushButton("Image…", self)
        btn_image.clicked.connect(self._choose)

        self._angle = QDoubleSpinBox(self)
        self._angle.setRange(-45.0, 45.0)
        self._angle.setSingleStep(STEP_DEG)
        self._angle.setDecimals(3)
        self._angle.setSuffix("°")
        self._angle.setToolTip("Positive turns the page clockwise")
        self._angle.valueChanged.connect(self._on_angle)

        btn_level = QPushButton("Level a Line…", self)
        btn_level.setToolTip("Click two points on a line that should be "
                             "level or upright, such as the drawing's "
                             "frame")
        btn_level.clicked.connect(self.arm_pick)
        self._readout = QLabel("", self)
        self._readout.setWordWrap(True)

        btn_page = QPushButton("Add as Page", self)
        btn_page.setToolTip("Add the straightened page to the job, "
                            "after the page it came from")
        btn_page.setDefault(True)
        btn_page.clicked.connect(self._add_page)
        btn_save = QPushButton("Save…", self)
        btn_save.clicked.connect(self._save)
        btn_close = QPushButton("Close", self)
        btn_close.clicked.connect(self.reject)

        form = QFormLayout()
        form.addRow("Rotate:", self._angle)
        col = QVBoxLayout()
        col.addWidget(btn_image)
        col.addWidget(self._lbl)
        col.addLayout(form)
        col.addWidget(QLabel("[ ] rotate (Shift ×10).\n"
                             "Positive is clockwise.", self))
        col.addSpacing(8)
        col.addWidget(btn_level)
        col.addWidget(self._readout)
        col.addStretch(1)
        col.addWidget(btn_page)
        col.addWidget(btn_save)
        col.addWidget(btn_close)
        box = QWidget(self)
        box.setLayout(col)
        box.setMaximumWidth(300)
        lay = QHBoxLayout(self)
        lay.addWidget(self._view, 1)
        lay.addWidget(box)

        if path:
            self.set_image(path)
        self._describe()

    def showEvent(self, event):
        # a fit before the first show uses the view's default size
        super().showEvent(event)
        self._fit()

    def _fit(self):
        self._view.fitInView(self._scene.itemsBoundingRect(),
                             Qt.KeepAspectRatio)

    # ----- the page -----------------------------------------------------------
    def set_image(self, path):
        """Load the page to straighten. Returns True on success."""
        try:
            img = image_io.load_image(path).data
        except IOError as exc:
            QMessageBox.warning(self, "Straighten Page", str(exc))
            return False
        self._path = path
        self._lbl.setText(os.path.basename(path))
        pm = ndarray_to_qpixmap(img)
        self._item.setPixmap(pm)
        self._item.setTransformOriginPoint(pm.width() / 2.0,
                                           pm.height() / 2.0)
        self._first = None
        self._mark.hide()
        self._angle.setValue(0.0)
        self._fit()
        self._view.setFocus()
        return True

    def path(self):
        """The image being straightened, or None."""
        return self._path

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Image to Straighten", os.path.dirname(self._path or ""),
            IMAGE_FILTER)
        if path:
            self.set_image(path)

    # ----- the angle ----------------------------------------------------------
    def angle(self):
        return self._angle.value()

    def set_angle(self, deg):
        self._angle.setValue(deg)

    def _on_angle(self, value):
        self._item.setRotation(value)
        if self._first is not None:
            self._mark.setPos(self._item.mapToScene(*self._first))
        self._describe()

    def _describe(self):
        if self._picking:
            return
        a = self._angle.value()
        if not self._path:
            self._readout.setText("Choose an image.")
        elif a == 0:
            self._readout.setText("Not turned.")
        else:
            self._readout.setText(
                "Turned %.3f° %s." % (abs(a), "clockwise" if a > 0
                                      else "counter-clockwise"))

    def key(self, key, modifiers):
        """[ and ] turn the page. True if handled."""
        step = STEP_BIG_DEG if modifiers & Qt.ShiftModifier else STEP_DEG
        if key == Qt.Key_BracketLeft:
            self._angle.setValue(self._angle.value() - step)
        elif key == Qt.Key_BracketRight:
            self._angle.setValue(self._angle.value() + step)
        else:
            return False
        return True

    # ----- level a line -------------------------------------------------------
    def picking(self):
        return self._picking

    def arm_pick(self):
        if not self._path:
            self._readout.setText("Choose an image first.")
            return
        self._picking = True
        self._first = None
        self._mark.hide()
        self._readout.setText("Click one end of a line that should be "
                              "level or upright.")
        self._view.setDragMode(QGraphicsView.NoDrag)
        self._view.viewport().setCursor(Qt.CrossCursor)
        self._view.setFocus()

    def pick(self, scene_pt):
        """One click of Level a Line, in scene coordinates.

        The clicks are kept in the page's own pixels, so the answer is
        the page's whole skew however far it has been turned already."""
        p = self._item.mapFromScene(scene_pt)
        pt = (p.x(), p.y())
        if self._first is None:
            self._first = pt
            self._mark.setPos(scene_pt)
            self._mark.show()
            self._readout.setText("Now click the other end, as far along "
                                  "the line as you can.")
            return
        try:
            deg = sg.levelling_angle(self._first, pt)
        except ValueError:
            self._readout.setText("That is the same point - click the "
                                  "other end of the line.")
            return
        self._picking = False
        self._first = None
        self._mark.hide()
        self._view.viewport().unsetCursor()
        self._view.setDragMode(QGraphicsView.ScrollHandDrag)
        self._angle.setValue(deg)
        self._describe()

    # ----- files --------------------------------------------------------------
    def save_to(self, out_path):
        """Write the straightened image. Returns the job result; raises
        jobs.JobError."""
        return jobs.straighten(self._path, out_path,
                               angle_deg=self._angle.value())

    def _add_page(self):
        """Write the result where the job's other derived pages go and
        close, leaving `page_path` for the main window to add."""
        import tempfile
        if not self._path:
            QMessageBox.information(self, "Straighten Page",
                                    "Choose an image first.")
            return
        out = os.path.join(tempfile.mkdtemp(prefix="pagewright_derived_"),
                           os.path.splitext(os.path.basename(self._path))[0]
                           + "-straight.png")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.save_to(out)
        except jobs.JobError as exc:
            QMessageBox.warning(self, "Straighten Page", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.page_path = out
        self.accept()

    def _save(self):
        if not self._path:
            QMessageBox.information(self, "Straighten Page",
                                    "Choose an image first.")
            return
        base = os.path.splitext(self._path)[0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Straightened Image", base + "-straight.png",
            IMAGE_FILTER)
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.save_to(path)
        except jobs.JobError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Straighten Page", str(exc))
            return
        QApplication.restoreOverrideCursor()
        w, h = result.size
        reply = QMessageBox.question(
            self, "Straighten Page",
            "Saved %d x %d px to\n%s\n\nOpen it now?" % (w, h, path))
        if reply == QMessageBox.Yes:
            self.opened_path = path
            self.accept()
