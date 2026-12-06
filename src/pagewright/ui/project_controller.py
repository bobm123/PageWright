"""Photo import and project save/load.

Each user action is split in two: an `open_*` entry point that asks for a file,
and a `load_*` worker that does the work for a known path. The command line
(main.py) reuses the workers via open_path().

A deliberate collaborator of MainWindow: it drives the window's state
(project, loaded image, layers) rather than owning it, so the window stays a
thin coordinator.
"""

import os

from PySide6.QtWidgets import QFileDialog, QMessageBox

from ..core import image_io
from ..core import project_io
from ..model import PageEntry, Project
from .display import display_downscale, ndarray_to_qpixmap

IMAGE_FILTER = (
    "Images and drawings "
    "(*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.pdf *.svg);;"
    "All files (*)")
PROJECT_FILTER = "PageWright project (*.tiproj.json *.json);;All files (*)"

# Pages are RASTER sources: a page is a decoded image the trace/flatten
# tools work on. SVG is deliberately absent - vector art comes in via
# File > Open SVG as objects, not as a page bitmap (see
# MainWindow.open_svg).
PAGE_FILTER = (
    "Page images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.pdf);;"
    "All files (*)")


class ProjectController:
    def __init__(self, window):
        self._w = window

    # ----- entry points ----------------------------------------------------

    def open_path(self, path):
        """Open a photo or a .json project, chosen by extension.

        Used for the optional command-line file argument.
        """
        if not os.path.isfile(path):
            QMessageBox.warning(self._w, "Open",
                                "File not found:\n%s" % (path,))
            return
        if path.lower().endswith(".json"):
            self.load_project(path)
        elif path.lower().endswith(".pdf"):
            self._w.import_pdf(path)
        elif path.lower().endswith(".svg"):
            self._w.open_svg(path)
        else:
            self.load_photo(path)

    def open_photo(self):
        path, _ = QFileDialog.getOpenFileName(
            self._w, "Load Image", "", IMAGE_FILTER)
        if path:
            self.load_photo(path)

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self._w, "Open Project", "", PROJECT_FILTER)
        if path:
            self.load_project(path)

    # ----- workers ---------------------------------------------------------

    def load_photo(self, path, start_dewarp=False):
        """Load a photo as the working image.

        The app lands in the Trace tool (calibrate/tile/print home) and
        the user switches tools at will - workflows vary too much for a
        forced flatten-first entry. start_dewarp=True still jumps to the
        Flatten tool for callers that want it."""
        w = self._w
        if path.lower().endswith(".pdf"):
            # Load Image accepts PDFs too: hand off to the page picker
            w.import_pdf(path)
            return
        if path.lower().endswith(".svg"):
            # ...and SVGs: vector art has no pixels to trace, so it goes
            # straight in as objects (true size already known)
            w.open_svg(path)
            return
        loaded, pixmap = self._read_image(path, "Load Image")
        if loaded is None:
            return
        w._leave_dewarp_stage()   # no-op when already on the trace view

        w.project = Project()
        w.project.calibration.display_unit = w.preferred_unit()
        _c, _o = w.current_marks()
        from ..core.tiling import MARK_COLOR, MARK_OPACITY
        if not (_c.lower() == MARK_COLOR
                and abs(_o - MARK_OPACITY) < 1e-6):
            w.project.mark_color, w.project.mark_opacity = _c, _o
        w.project.set_source_image(loaded)
        w._loaded = loaded
        w._objects = []          # scene.clear() in set_photo drops the items
        w._active_index = -1
        w._polygon_counter = 0
        w.undo_stack.clear()

        w.canvas.set_photo(pixmap,
                           (loaded.pixel_width, loaded.pixel_height))
        w.objects_panel.set_margin(w.project.margin_mm)
        w.objects_panel.set_sheet_thickness(w.project.sheet_thickness_mm)
        w.act_mode_pan.setChecked(True)
        w._mode_pan()
        w._set_tools_enabled(True)
        w._refresh_object_list()
        w.set_unit(w.project.calibration.display_unit)
        w.setWindowTitle("PageWright — %s" % os.path.basename(path))
        w._project_path = None      # a fresh job has no project file yet
        if loaded.mm_per_pixel:
            # a scan says what it was scanned at
            w.project.calibration.mm_per_pixel = loaded.mm_per_pixel
            w.statusBar().showMessage(
                "Scale taken from the image: %g DPI. Calibrate to "
                "override it." % round(loaded.dpi, 2), 8000)
        w._refresh_scale_readout()
        # a freshly loaded image starts a one-page job (M1)
        w.project.pages = [PageEntry(source_path=loaded.path)]
        w.project.current_page = 0
        w._refresh_pages_panel()
        if start_dewarp:
            w.switch_tool("flatten")

    def load_project(self, path):
        w = self._w
        try:
            project = project_io.load_project(path)
        except project_io.ProjectIOError as exc:
            QMessageBox.critical(w, "Open Project", str(exc))
            return
        except (IOError, OSError) as exc:
            QMessageBox.critical(w, "Open Project", str(exc))
            return

        img_path = self._locate_image(project.source_image_path)
        if not img_path:
            return
        loaded, pixmap = self._read_image(img_path, "Open Project")
        if loaded is None:
            return
        w._leave_dewarp_stage()   # no-op when already on the trace view

        saved_w, saved_h = project.pixel_width, project.pixel_height

        w.project = project
        w.project.set_source_image(loaded)   # match actual image dims/path
        w._loaded = loaded
        w.undo_stack.clear()

        w.canvas.set_photo(pixmap,
                           (loaded.pixel_width, loaded.pixel_height))
        w._load_layers_from_project()
        # the current page's Select Area comes back with its traces
        if 0 <= project.current_page < len(project.pages):
            w._restore_page_roi(project.pages[project.current_page])
        w._polygon_counter = w._max_polygon_number()

        w._set_tools_enabled(True)
        w.act_mode_pan.setChecked(True)
        w._mode_pan()
        w.objects_panel.set_margin(w.project.margin_mm)
        w.objects_panel.set_sheet_thickness(w.project.sheet_thickness_mm)
        w.tiling_panel.from_dict(w.project.tiling)
        w.set_unit(w.project.calibration.display_unit)
        w._refresh_object_list()
        w._refresh_scale_readout()
        w._update_bbox()
        w._refresh_pages_panel()
        w.setWindowTitle("PageWright — %s" % os.path.basename(path))
        w._project_path = path
        self._add_recent(path)
        if project.mark_color:
            # a project WITH colors overrides and becomes current
            w.set_current_marks(project.mark_color,
                                project.mark_opacity
                                if project.mark_opacity is not None
                                else 0.45)

        if saved_w and (saved_w != loaded.pixel_width
                        or saved_h != loaded.pixel_height):
            QMessageBox.warning(
                w, "Open Project",
                "The source image size differs from when the project was "
                "saved; traced points may not line up.")
        w.statusBar().showMessage("Opened project %s" % path, 6000)

    def save_project(self):
        """Ctrl+S: save to the project's known file, silently, once it
        has one (set by Save As or Open). First save asks for a name."""
        w = self._w
        if w._loaded is None:
            return
        if not w._project_path:
            self.save_project_as()
            return
        self._write_project(w._project_path)

    def save_project_as(self):
        """File > Save Project As: pick name and folder; both are
        remembered - the project keeps the USER'S name (SumpArea.json)
        rather than one derived from the source image."""
        w = self._w
        if w._loaded is None:
            return
        if w._project_path:
            default_path = w._project_path
        else:
            base = os.path.splitext(
                os.path.basename(w._loaded.path or "project"))[0]
            default_path = os.path.join(os.getcwd(),
                                        base + ".tiproj.json")
        path, _ = QFileDialog.getSaveFileName(
            w, "Save Project As", default_path, PROJECT_FILTER)
        if not path:
            return
        self._write_project(path)

    def _write_project(self, path):
        w = self._w
        w._store_current_page()   # pages[] carries every page's traces
        # colors go into the file only when customized (rule: a file
        # without colors leaves the CURRENT style alone on load)
        from ..core.tiling import MARK_COLOR, MARK_OPACITY
        color, opacity = w.current_marks()
        default = (color.lower() == MARK_COLOR
                   and abs(opacity - MARK_OPACITY) < 1e-6)
        w.project.mark_color = None if default else color
        w.project.mark_opacity = None if default else opacity
        w.project.tiling = w.tiling_panel.to_dict()
        try:
            # page images still in the temp folder come to live beside
            # the project; a second save finds none and copies nothing
            moved = project_io.adopt_temp_pages(w.project, path)
            if w._loaded is not None:
                w._loaded.path = dict(moved).get(w._loaded.path,
                                                 w._loaded.path)
            project_io.save_project(w.project, path)
        except Exception as exc:
            QMessageBox.critical(w, "Save Project",
                                 "Could not save: %s" % (exc,))
            return
        w._project_path = path
        w.setWindowTitle("PageWright — %s" % os.path.basename(path))
        self._add_recent(path)
        note = ""
        if moved:
            note = "; %d page image(s) kept in %s" % (
                len(moved),
                os.path.basename(project_io.pages_folder(path)))
        w.statusBar().showMessage("Saved project %s%s" % (path, note),
                                  8000)

    # ----- recent projects --------------------------------------------------

    _MAX_RECENT = 8

    def _settings(self):
        from PySide6.QtCore import QSettings
        return QSettings("PageWright", "PageWright")

    def recent_projects(self):
        val = self._settings().value("recent_projects") or []
        if isinstance(val, str):
            val = [val]
        return list(val)[: self._MAX_RECENT]

    def _add_recent(self, path):
        lst = [p for p in self.recent_projects()
               if os.path.normcase(p) != os.path.normcase(path)]
        lst.insert(0, path)
        self._settings().setValue("recent_projects",
                                  lst[: self._MAX_RECENT])

    def clear_recent(self):
        self._settings().setValue("recent_projects", [])

    def populate_recent_menu(self, menu):
        """Fill File > Open Recent on demand (aboutToShow)."""
        menu.clear()
        entries = [p for p in self.recent_projects() if os.path.isfile(p)]
        if not entries:
            a = menu.addAction("(no recent projects)")
            a.setEnabled(False)
            return
        for path in entries:
            a = menu.addAction("%s   (%s)" % (os.path.basename(path),
                                              os.path.dirname(path)))
            a.triggered.connect(
                lambda _=False, p=path: self.load_project(p))
        menu.addSeparator()
        menu.addAction("Clear List").triggered.connect(self.clear_recent)

    # ----- helpers ---------------------------------------------------------

    def _read_image(self, path, title):
        """Load `path` and return (LoadedImage, QPixmap).

        The display pixmap is built from the ALREADY-DECODED OpenCV array
        rather than decoding the file a second time via QPixmap(path).
        For large images (esp. PNG, whose decode is slow - ~2s for an
        18 MP file) that halves load time, and it keeps the displayed
        pixels identical to the ones the dewarp/trace math uses (no EXIF
        orientation mismatch between the two decoders)."""
        w = self._w
        try:
            loaded = image_io.load_image(path)
        except IOError as exc:
            QMessageBox.critical(w, title, str(exc))
            return None, None
        # display proxy: never hand Qt the full-res (possibly 18 MP) image
        disp, _, _ = display_downscale(loaded.data)
        pixmap = ndarray_to_qpixmap(disp)
        if pixmap.isNull():
            QMessageBox.critical(w, title, "Qt could not display this image.")
            return None, None
        return loaded, pixmap

    def _locate_image(self, img_path):
        """Return a usable image path, prompting if the saved one is gone."""
        if img_path and os.path.exists(img_path):
            return img_path
        QMessageBox.warning(
            self._w, "Open Project",
            "Source image not found:\n%s\n\nPlease locate it." % (img_path,))
        img_path, _ = QFileDialog.getOpenFileName(
            self._w, "Locate Source Image", "", IMAGE_FILTER)
        return img_path
