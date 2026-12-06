"""Main window: the coordinator.

It owns the shared state (project, loaded image, the ObjectLayer list, the
undo stack) and wires together the canvas, the side-dock panels and the
controllers. The heavy lifting lives next door:

  * app_actions.py       -- actions, menus, toolbar, canvas context menu
  * objects_panel.py     -- the polygon list / margin / size readout (view)
  * tiling_panel.py      -- the tiling controls (view)
  * project_controller.py-- import photo, save/open project
  * export_controller.py -- SVG and tiled-print export
  * editing_controller.py-- Trace Poly and marquee group delete

What stays here: mode switching, object bookkeeping, the undo/redo dispatch and
edit sink, the bounding-box / tile-grid overlays and the status readouts.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDockWidget, QFrame, QInputDialog, QLabel, QMainWindow,
    QMessageBox, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ..core import calibration as calib
from ..core import undo
from ..model import PageEntry, Project
from . import app_actions
from .canvas import Canvas
from .dewarp_stage import DewarpStageWidget
from .display import display_downscale, ndarray_to_qpixmap
from .dialogs import (CalibrationDialog, NamingSchemeDialog,
                      PreferencesDialog,
                      SheetStockDialog)
from .ocr_stage import OcrStageWidget
from .scale_stage import ScaleStageWidget
from .editing_controller import EditingController
from .export_controller import ExportController
from .objects import ObjectLayer
from .objects_panel import ObjectsPanel
from .overlay_controller import OverlayController
from .pages_panel import PagesPanel
from .project_controller import ProjectController
from .tiling_panel import TilingPanel


def _notch_summary(reports):
    """One line describing what snap_notches did to a part.

    Names the stock step from core.notches rather than spelling a
    size, which went stale once: the message still said 1/16 in
    after the default became 1/32.
    """
    from ..core import notches as nt
    step = nt.DEFAULT_STEP_MM
    inches = 25.4 / step
    name = ("1/%d in" % round(inches)) if abs(inches - round(inches)) < 0.01         else "%.2f mm" % step
    return ("squared %d, snapped %d to %s, %d left as traced, "
            "largest move %.2f mm"
            % (sum(r.squared for r in reports),
               sum(r.snapped for r in reports), name,
               sum(r.pinned + r.out_of_tolerance for r in reports),
               max((r.max_move_mm for r in reports), default=0.0)))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PageWright")
        self.resize(1440, 860)

        self.project = Project()
        self._project_path = None      # the project's file, once saved/opened
        self._loaded = None            # image_io.LoadedImage (BGR array source)
        self._objects = []             # list[ObjectLayer]
        self._active_index = -1
        self._polygon_counter = 0      # monotonic, for default polygon names

        # Undo stack for vertex/object edits (seed strokes use the canvas's own
        # stack; Ctrl+Z/Y dispatch between them by mode).
        self.undo_stack = undo.UndoStack()
        self.undo_stack.on_change(self._refresh_undo_actions)

        self.canvas = Canvas(self)
        self.dewarp_stage = DewarpStageWidget(self)
        self.dewarp_stage.applied.connect(self._on_dewarp_applied)
        self.dewarp_stage.cancelled.connect(self._leave_dewarp_stage)
        self.ocr_stage = OcrStageWidget(self)
        self.ocr_stage.cancelled.connect(lambda: self.switch_tool("trace"))
        self.scale_stage = ScaleStageWidget(self)
        self.scale_stage.cancelled.connect(lambda: self.switch_tool("trace"))
        self.scale_stage.mmPerPixelChanged.connect(self._on_scale_set)
        self.scale_stage.printRequested.connect(self.print_tiles)
        # central stack of first-class tools: trace / flatten / OCR
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self.canvas)
        self._stack.addWidget(self.dewarp_stage)
        self._stack.addWidget(self.ocr_stage)
        self._stack.addWidget(self.scale_stage)
        self.setCentralWidget(self._stack)
        self.canvas.calibrationPicked.connect(self._on_calibration_picked)
        self.canvas.cursorMoved.connect(self._on_cursor_moved)
        self.canvas.contextMenuRequested.connect(
            lambda pos: app_actions.show_canvas_menu(self, pos))
        self.canvas.seedsChanged.connect(self._refresh_undo_actions)
        self.canvas.deleteSelectionRequested.connect(
            self.delete_selected_vertices)
        self.canvas.vertexVerbRequested.connect(self._on_vertex_verb)
        self.canvas.roiSelected.connect(self._on_roi_selected)
        self.canvas.roiCleared.connect(self.clear_roi)
        self.canvas.roiEdited.connect(self._on_roi_edited)
        self.canvas.measurementEdited.connect(self._on_measurement_edited)
        self.canvas.set_measure_formatter(self._format_measure)

        self.projects = ProjectController(self)
        self.exports = ExportController(self)
        self.editing = EditingController(self)
        self.overlays = OverlayController(self)

        app_actions.build_actions(self)
        app_actions.build_menus(self)
        app_actions.build_toolbar(self)
        self._build_dock()
        self._build_statusbar()
        self._set_tools_enabled(False)
        self._refresh_undo_actions()
        self._refresh_scale_readout()

    # ----- construction ----------------------------------------------------

    def _build_dock(self):
        dock = QDockWidget("Objects", self)
        dock.setFeatures(QDockWidget.DockWidgetMovable
                         | QDockWidget.DockWidgetFloatable)
        panel = QWidget(dock)
        layout = QVBoxLayout(panel)

        self.pages_panel = PagesPanel(panel)
        self.pages_panel.pageActivated.connect(self.activate_page)
        self.pages_panel.addImagesRequested.connect(self.add_page_images)
        self.pages_panel.addFolderRequested.connect(self.add_page_folder)
        self.pages_panel.removeRequested.connect(self.remove_page)
        self.pages_panel.imageVisibilityToggled.connect(
            self.canvas.set_photo_visible)
        self.pages_panel.batchFlattenRequested.connect(self.batch_flatten)
        layout.addWidget(self.pages_panel)

        self.objects_panel = ObjectsPanel(
            self.project.margin_mm, self.trace_tolerance_mm(),
            self.trace_keep_largest(), panel)
        self.objects_panel.newRequested.connect(self.add_polygon)
        self.objects_panel.deleteRequested.connect(self.delete_active_object)
        self.objects_panel.renameRequested.connect(self.rename_active_object)
        self.objects_panel.sortRequested.connect(self.sort_objects)
        self.objects_panel.renameCommitted.connect(self._on_rename_committed)
        self.objects_panel.rowsDirty.connect(self._refresh_object_list)
        self.objects_panel.rowChanged.connect(self._on_object_row_changed)
        self.objects_panel.marginChanged.connect(self._on_margin_changed)
        self.objects_panel.traceToleranceChanged.connect(
            self.set_trace_tolerance_mm)
        self.objects_panel.traceKeepLargestChanged.connect(
            self.set_trace_keep_largest)
        self.objects_panel.visibilityToggled.connect(self._on_visibility_toggled)
        self.objects_panel.sheetThicknessChanged.connect(
            self._on_sheet_thickness_changed)
        self.objects_panel.sheetsEditRequested.connect(
            self.edit_sheet_stock)
        self.objects_panel.assignSheetRequested.connect(
            self._on_assign_sheet)
        self.objects_panel.buildChanged.connect(self._on_build_changed)
        layout.addWidget(self.objects_panel)

        self.tiling_panel = TilingPanel(panel)
        self.tiling_panel.changed.connect(self._update_tile_grid)
        self.tiling_panel.overlayToggled.connect(self.set_tiles_overlay)
        layout.addWidget(self.tiling_panel)
        layout.addStretch(1)

        panel.setLayout(layout)
        # The three panels together are taller than a 1080p screen. In
        # the dock directly, their height became the window's minimum
        # and it could not be made shorter; scrolled, it can.
        scroll = QScrollArea(dock)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(panel)
        scroll.setMinimumWidth(panel.minimumSizeHint().width()
                               + scroll.verticalScrollBar()
                               .sizeHint().width())
        dock.setWidget(scroll)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self._dock = dock                  # hidden while the dewarp stage is up
        self._dock_was_visible = True

    def _build_statusbar(self):
        self._scale_label = QLabel("", self)
        self._cursor_label = QLabel("", self)
        self.statusBar().addWidget(self._scale_label, 1)
        self.statusBar().addPermanentWidget(self._cursor_label)

    def _set_tools_enabled(self, enabled):
        for a in (self.act_zoom_in, self.act_zoom_out, self.act_fit,
                  self.act_calibrate, self.act_measure,
                  self.act_mode_pan, self.act_mode_fg,
                  self.act_mode_bg, self.act_mode_edit, self.act_run_seg,
                  self.act_clear_seeds, self.act_export,
                  self.act_export_tiles, self.act_show_bbox,
                  self.act_view_tiles,
                  self.act_save_project, self.act_save_project_as,
                  self.act_new_object,
                  self.act_mode_roi, self.act_clear_roi,
                  self.act_dewarp, self.act_print_tiles,
                  self.act_rotate_cw,
                  self.act_rotate_ccw):
            a.setEnabled(enabled)

    # ----- delegated actions -----------------------------------------------

    def open_path(self, path):
        """Open a photo or .json project by path (command-line arg)."""
        self.projects.open_path(path)

    def current_marks(self):
        """Session tile-mark style ("#rrggbb", opacity) - the CURRENT
        colors. Factory defaults unless changed in Preferences or
        overridden by opening a project that carries colors."""
        from PySide6.QtCore import QSettings
        from ..core.tiling import MARK_COLOR, MARK_OPACITY
        st = QSettings("PageWright", "PageWright")
        color = st.value("mark_color") or MARK_COLOR
        try:
            opacity = float(st.value("mark_opacity"))
        except (TypeError, ValueError):
            opacity = MARK_OPACITY
        return color, opacity

    def set_current_marks(self, color, opacity):
        """Update the session style (persists across restarts) and the
        open project so the very next print/preview uses it."""
        from PySide6.QtCore import QSettings
        from ..core.tiling import MARK_COLOR, MARK_OPACITY
        st = QSettings("PageWright", "PageWright")
        st.setValue("mark_color", color)
        st.setValue("mark_opacity", opacity)
        default = (color.lower() == MARK_COLOR
                   and abs(opacity - MARK_OPACITY) < 1e-6)
        self.project.mark_color = None if default else color
        self.project.mark_opacity = None if default else opacity

    def preferred_unit(self):
        """The Preferences default unit for NEW jobs (QSettings)."""
        from PySide6.QtCore import QSettings
        u = QSettings("PageWright", "PageWright").value("preferred_unit")
        return u if u in ("mm", "cm", "in") else "mm"

    def trace_tolerance_mm(self):
        """Trace simplification tolerance, in millimetres.

        How far a vertex may move when the traced outline is
        simplified: the real-world meaning of "Coarse..Fine". Kept in
        mm rather than pixels so the same setting gives the same
        result at any scan resolution."""
        from ..core.contours import TRACE_TOLERANCE_MM
        value = getattr(self, "_trace_tol_mm", None)
        if value is None:
            from PySide6.QtCore import QSettings
            raw = QSettings("PageWright", "PageWright").value(
                "trace_tolerance_mm")
            try:
                value = float(raw)
            except (TypeError, ValueError):
                value = TRACE_TOLERANCE_MM
            self._trace_tol_mm = value
        return value

    def set_trace_tolerance_mm(self, value_mm):
        from PySide6.QtCore import QSettings
        self._trace_tol_mm = max(0.02, float(value_mm))
        QSettings("PageWright", "PageWright").setValue(
            "trace_tolerance_mm", self._trace_tol_mm)

    def trace_keep_largest(self):
        """True when a trace keeps only the biggest shape it found.

        On a drawing sheet the trace area almost always clips parts of
        neighbouring objects; keeping one shape is what the user meant
        by seeding one object. Turn it off to trace several at once."""
        value = getattr(self, "_trace_keep_largest", None)
        if value is None:
            from PySide6.QtCore import QSettings
            raw = QSettings("PageWright", "PageWright").value(
                "trace_keep_largest")
            value = True if raw is None else str(raw).lower() in (
                "1", "true", "yes")
            self._trace_keep_largest = value
        return value

    def set_trace_keep_largest(self, on):
        from PySide6.QtCore import QSettings
        self._trace_keep_largest = bool(on)
        QSettings("PageWright", "PageWright").setValue(
            "trace_keep_largest", self._trace_keep_largest)

    def open_preferences(self):
        """File -> Preferences: app settings (brush, preferred units)."""
        mc, mo = self.current_marks()
        dlg = PreferencesDialog(self.canvas.brush_radius(),
                                self.canvas.brush_auto(),
                                self.preferred_unit(), mc, mo, self)
        if dlg.exec() == QDialog.Accepted:
            self.canvas.set_brush_radius(dlg.brush_radius())
            self.canvas.set_brush_auto(dlg.brush_auto())
            self.set_current_marks(*dlg.mark_values())
            from PySide6.QtCore import QSettings
            QSettings("PageWright", "PageWright").setValue(
                "preferred_unit", dlg.preferred_unit())
            # apply to the open job too - least surprising
            self.set_unit(dlg.preferred_unit())

    def open_photo(self):
        self.projects.open_photo()

    def rotate_working(self, clockwise):
        """R / L: rotate the working image 90 degrees. Traces and the
        Select Area rectangle rotate WITH the image (calibration mm/px
        is rotation-invariant); seed strokes are cleared."""
        if self._loaded is None:
            return
        if self._stack.currentWidget() is self.dewarp_stage:
            return                  # the stage has its own R/L handling
        import cv2
        self._sync_model()
        old_h, old_w = self._loaded.data.shape[:2]
        code = (cv2.ROTATE_90_CLOCKWISE if clockwise
                else cv2.ROTATE_90_COUNTERCLOCKWISE)
        self._loaded.data = cv2.rotate(self._loaded.data, code)
        if clockwise:
            def tp(x, y):
                return (old_h - y, x)
        else:
            def tp(x, y):
                return (y, old_w - x)
        for obj in self.project.objects:
            for c in obj.contours:
                c.points = [tp(x, y) for (x, y) in c.points]
        roi = self.canvas.roi_rect()
        new_roi = None
        if roi is not None:
            from PySide6.QtCore import QRectF
            pts = [tp(roi.left(), roi.top()), tp(roi.right(), roi.bottom())]
            xs = sorted(p[0] for p in pts)
            ys = sorted(p[1] for p in pts)
            new_roi = QRectF(xs[0], ys[0], xs[1] - xs[0], ys[1] - ys[0])
        self.project.set_source_image(self._loaded)
        disp, _, _ = display_downscale(self._loaded.data)
        self.canvas.set_photo(ndarray_to_qpixmap(disp),
                              (self._loaded.pixel_width,
                               self._loaded.pixel_height))
        self._load_layers_from_project()
        if new_roi is not None:
            self.canvas.set_roi(new_roi)
        self.undo_stack.clear()
        self._refresh_object_list()
        self._update_bbox()
        self._update_tile_grid()
        self._refresh_scale_readout()
        self.statusBar().showMessage(
            "Rotated 90 deg %s - traces and area follow the image; "
            "seed strokes cleared." % ("CW" if clockwise else "CCW"), 5000)

    def _current_tool_name(self):
        cur = self._stack.currentWidget()
        if cur is self.dewarp_stage:
            return "flatten"
        if cur is self.ocr_stage:
            return "ocr"
        if cur is self.scale_stage:
            return "scale"
        return "trace"

    def switch_tool(self, name):
        """Hub switching between the first-class tools: 'trace',
        'flatten', 'ocr'. All operate on the shared working image; switch
        at will."""
        if name != "trace" and self._loaded is None:
            self.statusBar().showMessage(
                "Load or paste an image first.", 4000)
            self._sync_tool_checks(self._current_tool_name())
            return
        if name == "trace":
            self._leave_dewarp_stage()
        elif name == "flatten":
            self.dewarp_page()
        elif name == "ocr":
            self.enter_ocr()
        elif name == "scale":
            self.enter_scale()
        self._sync_tool_checks(name)

    def _sync_tool_checks(self, name):
        for act, key in ((self.act_tool_trace, "trace"),
                         (self.act_tool_flatten, "flatten"),
                         (self.act_tool_ocr, "ocr"),
                         (self.act_tool_scale, "scale")):
            act.blockSignals(True)
            act.setChecked(key == name)
            act.blockSignals(False)

    def enter_ocr(self):
        """OCR tool: recognize text on the working image (whole image
        or the Select Area rectangle)."""
        if self._loaded is None:
            return
        if self._stack.currentWidget() is self.ocr_stage:
            return
        region = self.exports._tile_region()   # Select Area, if set
        self.ocr_stage.set_source_image(self._loaded.data, region)
        self._stack.setCurrentWidget(self.ocr_stage)
        self._set_tools_enabled(False)
        # Record the dock state only when leaving the TRACE view. When
        # hopping between two non-trace tools (Trace -> OCR -> Flatten,
        # ...) the dock is ALREADY hidden here, and recording that would
        # latch the flag False - returning to Trace then never brought
        # the Objects/Pages/Tiling panes back.
        if self._stack.currentWidget() is self.canvas:
            self._dock_was_visible = self._dock.isVisible()
        self._dock.hide()

    def enter_scale(self):
        """Scale tool: set the document's real-world size (sometimes the
        only thing a document needs)."""
        if self._loaded is None:
            return
        if self._stack.currentWidget() is self.scale_stage:
            return
        c = self.project.calibration
        self.scale_stage.set_source_image(
            self._loaded.data,
            c.mm_per_pixel if c.is_calibrated else None)
        self._stack.setCurrentWidget(self.scale_stage)
        self._set_tools_enabled(False)
        # printing/preview stay available - they are the point here
        self.act_print_tiles.setEnabled(True)
        # Record the dock state only when leaving the TRACE view. When
        # hopping between two non-trace tools (Trace -> OCR -> Flatten,
        # ...) the dock is ALREADY hidden here, and recording that would
        # latch the flag False - returning to Trace then never brought
        # the Objects/Pages/Tiling panes back.
        if self._stack.currentWidget() is self.canvas:
            self._dock_was_visible = self._dock.isVisible()
        self._dock.hide()

    def _on_scale_set(self, mpp):
        """The Scale tool set mm/px: apply to the project so tiling,
        exports and readouts all follow."""
        self.project.calibration.mm_per_pixel = float(mpp)
        self._pin_page_scale()
        self._refresh_scale_readout()
        self._update_bbox()

    def _pin_page_scale(self):
        """Record the scale just set as the current page's own, so it
        comes back with the page and outranks the DPI in its file."""
        pages, i = self.project.pages, self.project.current_page
        if 0 <= i < len(pages):
            pages[i].mm_per_pixel = self.project.calibration.mm_per_pixel
        self._update_tile_grid()

    # ----- multi-page job (M1) ---------------------------------------------
    def _refresh_pages_panel(self):
        self.pages_panel.set_pages(
            [pg.source_path or "" for pg in self.project.pages],
            self.project.current_page)

    def _store_current_page(self):
        """Serialize the on-canvas state into the current page entry."""
        from ..core import project_io as pio
        if not self.project.pages:
            return
        self._sync_model()
        i = self.project.current_page
        if 0 <= i < len(self.project.pages):
            pg = self.project.pages[i]
            if self._loaded:
                pg.source_path = self._loaded.path
            pg.objects = pio.objects_to_list(self.project.objects)
            r = self.canvas.roi_rect()
            pg.roi = ([r.x(), r.y(), r.width(), r.height()]
                      if r is not None else None)
            pg.measurements = self.canvas.measurements()

    def add_derived_pages(self, images, stem, names=None, at_index=None,
                          activate=False, mm_per_px=None):
        """Insert BGR images as new pages derived from an existing one
        (M3): flatten results, spread L/R pages, tile regions. Written
        to temp PNGs (Save Project moves them beside the project);
        inserted right after `at_index` (default: the current page).
        `mm_per_px` is the new pages' scale, written into the files and
        kept on the pages. Returns the new PageEntry list."""
        import os
        import tempfile
        from ..core import image_io
        if not images:
            return []
        self._store_current_page()
        if at_index is None:
            at_index = self.project.current_page
        tmp_dir = tempfile.mkdtemp(prefix="pagewright_derived_")
        entries = []
        for k, img in enumerate(images):
            tag = (names[k] if names and k < len(names)
                   else ("%02d" % (k + 1) if len(images) > 1 else ""))
            fname = ("%s_%s.png" % (stem, tag)) if tag else "%s.png" % stem
            fp = os.path.join(tmp_dir, fname)
            try:
                image_io.write_image(fp, img, mm_per_px)
            except (IOError, OSError):
                continue
            entries.append(PageEntry(source_path=fp,
                                     mm_per_pixel=mm_per_px))
        for j, e in enumerate(entries):
            self.project.pages.insert(at_index + 1 + j, e)
        self._refresh_pages_panel()
        if activate and entries:
            self.activate_page(at_index + 1)
        return entries

    def batch_flatten(self):
        """Pages panel 'Flatten Checked' (M3): apply the Flatten
        tool's outline to every checked page. Each page's outline is
        SEEDED from the previous page's (same binding, similar opening
        angle -> similar curves) and refined against that page's own
        text lines; results are inserted as derived pages after their
        sources. Spread outlines yield two pages (L, R) each."""
        import os
        import cv2
        from PySide6.QtWidgets import QApplication, QProgressDialog
        from ..core import jobs
        rows = self.pages_panel.checked_rows()
        if not rows:
            QMessageBox.information(
                self, "Flatten Checked",
                "Tick the checkbox on each page you want flattened, "
                "then try again.")
            return
        model = self.dewarp_stage.current_outline()
        src_wh = self.dewarp_stage.source_wh()
        if model is None or src_wh is None:
            QMessageBox.information(
                self, "Flatten Checked",
                "First set up a Book Page outline in the Flatten tool "
                "(one- or two-page) - it becomes the seed that is "
                "carried from page to page.")
            return
        self._store_current_page()
        prog = QProgressDialog("Flattening pages...", "Cancel",
                               0, len(rows), self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prev_model, prev_wh = model, src_wh
        done, errors, offset = 0, [], 0
        for n, row in enumerate(rows):
            prog.setValue(n)
            QApplication.processEvents()
            if prog.wasCanceled():
                break
            i = row + offset
            pg = self.project.pages[i]
            img = cv2.imread(pg.source_path, cv2.IMREAD_COLOR)
            if img is None:
                errors.append("%s: could not read image"
                              % os.path.basename(pg.source_path or "?"))
                continue
            try:
                # same per-page transform the headless `flatten` runs
                outs, refined, page_wh = jobs.flatten_page(
                    img, seed_model=prev_model, seed_wh=prev_wh)
            except Exception as exc:
                errors.append("%s: %s"
                              % (os.path.basename(pg.source_path or "?"),
                                 exc))
                continue
            stem = os.path.splitext(
                os.path.basename(pg.source_path or "page"))[0] + "_flat"
            names = ["L", "R"] if len(outs) == 2 else None
            entries = self.add_derived_pages(outs, stem, names=names,
                                             at_index=i)
            offset += len(entries)
            # the refined model seeds the NEXT page
            prev_model, prev_wh = refined, page_wh
            done += 1
        prog.setValue(len(rows))
        self._refresh_pages_panel()
        msg = "Flattened %d page(s); results were added as new pages." \
              % done
        if errors:
            msg += "\n\nProblems:\n" + "\n".join(errors[:8])
        QMessageBox.information(self, "Flatten Checked", msg)

    def _restore_page_roi(self, pg):
        """Re-apply a page's saved Select Area and rulers (set_photo
        cleared them). Ruler labels re-format in the CURRENT units."""
        roi = pg.roi
        if roi:
            from PySide6.QtCore import QRectF
            self.canvas.set_roi(QRectF(*roi))
        self.canvas.set_measurements(pg.measurements)

    def activate_page(self, index):
        """Switch the working image to page `index`, preserving the
        job-wide calibration/tiling and each page's traces."""
        from ..core import project_io as pio
        if not (0 <= index < len(self.project.pages)):
            return
        if index == self.project.current_page and self._loaded is not None:
            return
        self._store_current_page()
        pg = self.project.pages[index]
        path = pg.source_path
        loaded, pixmap = self.projects._read_image(path or "", "Open Page")
        if loaded is None:
            return
        self.switch_tool("trace")
        self.project.current_page = index
        self.project.set_source_image(loaded)
        # the page's own scale, else what its file says, else the job's
        mpp = pg.mm_per_pixel or loaded.mm_per_pixel
        if mpp:
            self.project.calibration.mm_per_pixel = mpp
        self._loaded = loaded
        self.undo_stack.clear()
        self.canvas.set_photo(pixmap,
                              (loaded.pixel_width, loaded.pixel_height))
        self.project.objects = pio.objects_from_list(pg.objects)
        self._load_layers_from_project()
        self._restore_page_roi(pg)
        self._polygon_counter = self._max_polygon_number()
        self._set_tools_enabled(True)
        self.act_mode_pan.setChecked(True)
        self._mode_pan()
        self._refresh_object_list()
        self._refresh_scale_readout()
        self._update_bbox()
        self._update_tile_grid()
        self._refresh_pages_panel()
        self.statusBar().showMessage(
            "Page %d of %d." % (index + 1, len(self.project.pages)), 4000)

    def _append_pages(self, paths):
        added = [p for p in paths if p]
        # Pages are raster sources. An SVG has no pixels to trace, so it
        # is imported as objects instead - say so rather than failing
        # later with "could not read image".
        vectors = [p for p in added if p.lower().endswith(".svg")]
        if vectors:
            added = [p for p in added if not p.lower().endswith(".svg")]
            self.statusBar().showMessage(
                "Skipped %d SVG file(s): use File > Open SVG to import "
                "vector art." % len(vectors), 8000)
        if not added:
            return
        first_job_page = not self.project.pages and self._loaded is None
        self.project.pages.extend(
            PageEntry(source_path=p) for p in added)
        self._refresh_pages_panel()
        self.statusBar().showMessage(
            "Added %d page(s); double-click a page to open it."
            % len(added), 5000)
        if first_job_page:
            self.activate_page(0)

    def add_page_images(self):
        from PySide6.QtWidgets import QFileDialog
        from .project_controller import PAGE_FILTER
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add Images", "", PAGE_FILTER)
        self._append_pages(paths)

    def add_page_folder(self):
        import os
        from PySide6.QtWidgets import QFileDialog
        from ..core.project_io import natural_key
        d = QFileDialog.getExistingDirectory(self, "Add Folder of Images")
        if not d:
            return
        exts = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
        names = sorted((n for n in os.listdir(d)
                        if n.lower().endswith(exts)), key=natural_key)
        self._append_pages([os.path.join(d, n) for n in names])

    def remove_page(self, index):
        if not (0 <= index < len(self.project.pages)) \
                or len(self.project.pages) <= 1:
            self.statusBar().showMessage(
                "A job keeps at least one page.", 4000)
            return
        cur = self.project.current_page
        del self.project.pages[index]
        if index < cur or cur >= len(self.project.pages):
            self.project.current_page = max(0, cur - 1)
        if index == cur:
            self.project.current_page = min(index,
                                            len(self.project.pages) - 1)
            self._refresh_pages_panel()
            self.activate_page(self.project.current_page)
        else:
            self._refresh_pages_panel()

    def import_pdf(self, path=None):
        """File -> Import PDF: rasterize chosen pages (M2). Rendered
        pages have a KNOWN physical size, so the job calibration is set
        from the render DPI when not already calibrated."""
        import os
        import tempfile
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from ..core import pdf_import
        from .pdf_import_dialog import PdfImportDialog
        err = pdf_import.availability_error()
        if err:
            QMessageBox.warning(self, "Import PDF", err)
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Import PDF", "", "PDF (*.pdf)")
            if not path:
                return
        try:
            sizes = pdf_import.page_sizes_mm(path)
        except Exception as exc:
            QMessageBox.critical(self, "Import PDF",
                                 "Could not read the PDF: %s" % (exc,))
            return
        dlg = PdfImportDialog(sizes, self)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        indices, dpi = dlg.values()
        if not indices:
            return
        stem = os.path.splitext(os.path.basename(path))[0]
        tmp_dir = tempfile.mkdtemp(prefix="pagewright_pdf_")
        from ..core import image_io
        out = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i in indices:
                bgr = pdf_import.render_page(path, i, dpi)
                fp = os.path.join(tmp_dir, "%s-p%03d.png" % (stem, i + 1))
                image_io.write_image(fp, bgr, 25.4 / float(dpi))
                out.append(fp)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import PDF",
                                 "Rendering failed: %s" % (exc,))
            return
        QApplication.restoreOverrideCursor()
        self._append_pages(out)
        for pg in self.project.pages:       # each page knows its size
            if pg.source_path in out:
                pg.mm_per_pixel = 25.4 / float(dpi)
        if not self.project.calibration.is_calibrated:
            self.project.calibration.mm_per_pixel = 25.4 / float(dpi)
            self._refresh_scale_readout()
            self._update_tile_grid()
        self.statusBar().showMessage(
            "Imported %d PDF page(s) at %d DPI - true size known, so the "
            "scale is calibrated. Save the project to keep the page "
            "images." % (len(out), dpi), 8000)

    # A vector job's stand-in bitmap is capped on its longest side: at
    # PX_PER_MM=10 a 2 m banner would otherwise be 20000 px (1.2 GB).
    # The cap only coarsens the blank backdrop - geometry is vector and
    # the calibration is rescaled to match, so printed size is exact.
    SVG_SHEET_MAX_PX = 4000

    def _blank_working_image(self, path):
        """A white LoadedImage the size of the imported artwork.

        Rescales the project calibration when the sheet is capped, so
        mm_per_pixel * pixel_width still equals the true width."""
        import numpy as np
        from ..core.image_io import LoadedImage
        w_px = max(1, int(self.project.pixel_width))
        h_px = max(1, int(self.project.pixel_height))
        longest = max(w_px, h_px)
        if longest > self.SVG_SHEET_MAX_PX:
            k = float(self.SVG_SHEET_MAX_PX) / float(longest)
            new_w = max(1, int(round(w_px * k)))
            new_h = max(1, int(round(h_px * k)))
            # keep real-world size: fewer pixels => more mm per pixel
            mpp = self.project.calibration.mm_per_pixel or 1.0
            self.project.calibration.mm_per_pixel = mpp * (float(w_px)
                                                           / float(new_w))
            for obj in self.project.objects:
                for c in obj.contours:
                    c.points = [(x * k, y * k) for (x, y) in c.points]
            w_px, h_px = new_w, new_h
        data = np.full((h_px, w_px, 3), 255, np.uint8)
        return LoadedImage(path=path, data=data)

    def open_svg(self, path=None):
        """File -> Open SVG: import existing vector art as a job.

        An SVG already carries its real-world size, so this needs no
        photo and no calibration gesture - the document's width/height
        (or viewBox) sets mm_per_pixel directly and tiled printing works
        at 1:1 immediately. Curves are flattened to polylines, which is
        the model's only geometry (see core/svg_import)."""
        import os
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        from ..core import jobs
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open SVG", "", "SVG drawing (*.svg);;All files (*)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            # shared with the CLI, so the sheet comes out the same size
            # whichever way the SVG was opened
            imported, size_mm, _mpp = jobs.project_from_svg(path)
        except jobs.JobError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Open SVG", str(exc))
            return
        except (IOError, OSError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Open SVG", str(exc))
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

        self._leave_dewarp_stage()
        self.switch_tool("trace")
        # A vector job has no photo: the canvas shows an empty scene the
        # size of the artwork, and the traces are the content.
        self.project = imported
        self.project.calibration.display_unit = self.preferred_unit()
        # A vector job still needs a LoadedImage-shaped working image:
        # the export/tiling controllers key off _loaded for the base
        # filename, the page size and the optional embedded bitmap, and
        # bail out entirely when it is None. A white sheet the size of
        # the artwork satisfies all of that and prints as blank paper
        # (the traces are the content). Allocated once, lazily small
        # drawings stay cheap; huge ones are capped by SVG_SHEET_MAX_PX.
        self._loaded = self._blank_working_image(path)
        self.project.pixel_width = self._loaded.pixel_width
        self.project.pixel_height = self._loaded.pixel_height
        self._objects = []
        self._active_index = -1
        self._polygon_counter = 0
        self.undo_stack.clear()
        self.canvas.show_blank(self.project.pixel_width,
                               self.project.pixel_height)
        self._load_layers_from_project()
        self._polygon_counter = self._max_polygon_number()
        self.project.pages = [PageEntry(source_path=path)]
        self.project.current_page = 0
        self._refresh_pages_panel()
        self._set_tools_enabled(True)
        self.act_mode_pan.setChecked(True)
        self._mode_pan()
        self._refresh_object_list()
        self.set_unit(self.project.calibration.display_unit)
        self._refresh_scale_readout()
        self._update_bbox()
        self._update_tile_grid()
        self._project_path = None
        self.setWindowTitle("PageWright - %s" % os.path.basename(path))
        objects = self.project.objects
        n_c = sum(len(o.contours) for o in objects)
        self.statusBar().showMessage(
            "Imported %s: %d object(s), %d shape(s), %.1f x %.1f mm - "
            "already to scale, so Print Tiles is ready."
            % (os.path.basename(path), len(objects), n_c,
               size_mm[0], size_mm[1]), 10000)

    def paste_image(self):
        """Edit -> Paste Image (Ctrl+V): start from a screenshot or any
        image on the clipboard."""
        from PySide6.QtWidgets import QApplication
        qimg = QApplication.clipboard().image()
        if qimg.isNull():
            self.statusBar().showMessage(
                "The clipboard has no image to paste.", 4000)
            return
        import os
        import tempfile
        import numpy as np
        import cv2
        qimg = qimg.convertToFormat(qimg.Format.Format_RGB888)
        h, w = qimg.height(), qimg.width()
        buf = np.frombuffer(qimg.constBits(), np.uint8)
        arr = buf.reshape(h, qimg.bytesPerLine())[:, :w * 3]
        bgr = arr.reshape(h, w, 3)[:, :, ::-1].copy()
        tmp_dir = tempfile.mkdtemp(prefix="pagewright_paste_")
        path = os.path.join(tmp_dir, "clipboard.png")
        if not cv2.imwrite(path, bgr):
            self.statusBar().showMessage("Could not save the pasted "
                                         "image.", 4000)
            return
        self.projects.load_photo(path)
        self.statusBar().showMessage(
            "Pasted %d x %d image from the clipboard (temporary file - "
            "use Save/Export to keep results)." % (w, h), 6000)

    def dewarp_page(self):
        """Flatten tool: switch the central view to the dewarp stage
        (left: photo + outline, right: live flattened preview)."""
        if self._loaded is None:
            return
        if self._stack.currentWidget() is self.dewarp_stage:
            return
        dpi = self._loaded.dpi or 300
        self.dewarp_stage.set_source_image(self._loaded.data, dpi=dpi)
        self._stack.setCurrentWidget(self.dewarp_stage)
        # trace-view tools act on the hidden canvas; disable while staged,
        # and hide the Objects/Tiling dock (it belongs to the trace view)
        self._set_tools_enabled(False)
        # Record the dock state only when leaving the TRACE view. When
        # hopping between two non-trace tools (Trace -> OCR -> Flatten,
        # ...) the dock is ALREADY hidden here, and recording that would
        # latch the flag False - returning to Trace then never brought
        # the Objects/Pages/Tiling panes back.
        if self._stack.currentWidget() is self.canvas:
            self._dock_was_visible = self._dock.isVisible()
        self._dock.hide()
        self._sync_tool_checks("flatten")
        self.statusBar().showMessage(
            "Flatten Page: place the outline on the left; the right pane "
            "previews the result. Use Flattened Image to adopt it.", 8000)

    def _leave_dewarp_stage(self):
        if self._stack.currentWidget() in (self.dewarp_stage,
                                           self.ocr_stage,
                                           self.scale_stage):
            if self._dock_was_visible:
                self._dock.show()
        self._stack.setCurrentWidget(self.canvas)
        self._set_tools_enabled(self._loaded is not None)
        if hasattr(self, "act_tool_trace"):
            self._sync_tool_checks("trace")

    def _on_dewarp_applied(self):
        """Adopt the flattened image as the new working image.

        It is written to a temp PNG and re-imported through the normal
        photo path, so all downstream state (project, calibration,
        objects) resets cleanly around the new pixels. NOTE: the temp file
        is the new source reference until the user saves; a future
        revision should offer to save it somewhere permanent (and/or keep
        the original alongside)."""
        result = self.dewarp_stage.result_image()
        if result is None:
            self._leave_dewarp_stage()
            return
        import os
        import tempfile
        import cv2
        stem = "flattened"
        if self._loaded is not None and self._loaded.path:
            stem = os.path.splitext(os.path.basename(self._loaded.path))[0]
        tmp_dir = tempfile.mkdtemp(prefix="pagewright_dewarp_")
        out_path = os.path.join(tmp_dir, "%s_flat.png" % stem)
        if not cv2.imwrite(out_path, result):
            QMessageBox.critical(self, "Flatten Page",
                                 "Could not write the flattened image.")
            return
        self._leave_dewarp_stage()
        if self.project.pages:
            # M3: the flattened image becomes a DERIVED page after the
            # source photo (which stays in the job), and we switch to it.
            os.remove(out_path)     # add_derived_pages writes its own
            flat_dpi = self.dewarp_stage.output_dpi()
            self.add_derived_pages(
                [result], stem + "_flat", activate=True,
                mm_per_px=(25.4 / float(flat_dpi)) if flat_dpi else None)
        else:
            # no job yet (should not happen in practice): legacy path
            self.projects.load_photo(out_path, start_dewarp=False)
        # The dewarp stage rendered at a known DPI with a known mm size,
        # so the adopted image's real-world scale is already determined -
        # carry it into the project calibration (fixes 'not calibrated'
        # and wildly wrong tile counts after flattening).
        dpi = self.dewarp_stage.output_dpi()
        if dpi and self._loaded is not None:
            self.project.calibration.mm_per_pixel = 25.4 / float(dpi)
            self._refresh_scale_readout()
            self._update_tile_grid()
        self.statusBar().showMessage(
            "Flattened image is now the working image; scale calibrated "
            "from the dewarp output (%d DPI). Save the project to "
            "keep it." % dpi, 8000)

    def new_project(self):
        """File > New Project: back to an empty workspace."""
        resp = QMessageBox.question(
            self, "New Project",
            "Start a new empty project?\nUnsaved changes will be lost.",
            QMessageBox.Yes | QMessageBox.Cancel)
        if resp != QMessageBox.Yes:
            return
        self._leave_dewarp_stage()
        self.project = Project()
        self._project_path = None
        self._loaded = None
        self._objects = []
        self._active_index = -1
        self._polygon_counter = 0
        self.undo_stack.clear()
        self.canvas.clear_all()
        self._set_tools_enabled(False)
        self._refresh_object_list()
        self._refresh_pages_panel()
        self._refresh_scale_readout()
        self._update_bbox()
        self.setWindowTitle("PageWright")
        self.statusBar().showMessage(
            "New project - load or paste an image to begin.", 6000)

    def save_project_file_as(self):
        self.projects.save_project_as()

    def save_project_file(self):
        self.projects.save_project()

    def open_project_file(self):
        self.projects.open_project()

    def export_svg(self):
        self.exports.export_svg()

    def export_tiles(self):
        self.exports.export_tiles()

    def print_tiles(self):
        self.exports.print_tiles()

    def print_preview_tiles(self):
        self.exports.print_preview_tiles()

    def run_segmentation(self):
        self.editing.run_segmentation()

    def delete_selected_vertices(self):
        self.editing.delete_selected_vertices()

    def align_selected_vertices(self, axis):
        self.editing.align_selected_vertices(axis)

    def square_selected_vertices(self):
        self.editing.square_selected_vertices()

    def quad_selected_vertices(self):
        self.editing.quad_selected_vertices()

    def _on_vertex_verb(self, verb):
        if verb == "square":
            self.square_selected_vertices()
        elif verb == "quad":
            self.quad_selected_vertices()
        else:
            self.align_selected_vertices(verb)

    def clear_seeds(self):
        self.canvas.clear_seeds()

    # ----- layers from the model -------------------------------------------

    def _build_layer_from_model(self, model_obj):
        """Create an on-canvas ObjectLayer from a model.TracedObject."""
        layer = ObjectLayer(self.canvas.scene_obj(), model_obj.name,
                            edit_sink=self)
        layer.style = model_obj.style
        layer.build = getattr(model_obj, "build", layer.build).copy()
        for c in model_obj.contours:
            layer.add_contour(c.points, role=c.role, closed=c.closed)
        return layer

    def _load_layers_from_project(self):
        """Rebuild on-canvas ObjectLayers from self.project.objects."""
        self._objects = [self._build_layer_from_model(o)
                         for o in self.project.objects]
        self._active_index = 0 if self._objects else -1

    def _max_polygon_number(self):
        """Largest N among existing 'Polygon N' names (0 if none)."""
        best = 0
        for layer in self._objects:
            name = layer.name
            if name.startswith("Polygon "):
                tail = name[len("Polygon "):].strip()
                if tail.isdigit():
                    best = max(best, int(tail))
        return best

    def _sync_model(self):
        self.project.objects = [layer.to_model()
                                for layer in self._objects
                                if not layer.is_empty()]

    # ----- calibration -----------------------------------------------------

    def start_measure(self):
        """Tools -> Measure: a two-click on-canvas ruler."""
        self.switch_tool("trace")
        self.canvas.start_measure()
        self.statusBar().showMessage(
            "Measure: click both ends of a distance (Ctrl locks to "
            "0/45/90 degrees, wheel zooms). Drag an end dot to change a "
            "ruler, or drag its line to move it; right-click a ruler to "
            "delete it. Right-click elsewhere to finish.", 10000)

    def _format_measure(self, length_px):
        """Ruler label text: current units when calibrated, else px."""
        mpp = self.project.calibration.mm_per_pixel
        if not mpp:
            return "%.0f px" % length_px
        return calib.format_length(length_px * mpp,
                                   self.project.calibration.display_unit)

    def start_calibration(self):
        if not self.canvas.has_photo():
            return
        self.statusBar().showMessage(
            "Calibration: click two points on a feature of known length.", 0)
        self.canvas.start_calibration()

    def _on_calibration_picked(self, p0, p1):
        self.statusBar().clearMessage()
        self.act_mode_pan.setChecked(True)
        pixel_distance = calib.pixel_distance(
            (p0.x(), p0.y()), (p1.x(), p1.y()))
        dlg = CalibrationDialog(pixel_distance, self)
        if dlg.exec() != QDialog.Accepted:
            return
        value, unit = dlg.values()
        try:
            mpp = calib.mm_per_pixel(
                (p0.x(), p0.y()), (p1.x(), p1.y()), value, unit)
        except ValueError as exc:
            QMessageBox.warning(self, "Calibrate Scale", str(exc))
            return
        self.project.calibration.mm_per_pixel = mpp
        self._pin_page_scale()
        self.set_unit(unit)
        self._refresh_scale_readout()
        self._update_bbox()

    # ----- modes -----------------------------------------------------------

    def _mode_pan(self):
        self.canvas.enter_pan_mode()
        self._refresh_editability()
        self._update_bbox()
        self._refresh_undo_actions()

    def _mode_seed_fg(self):
        self.canvas.start_seed_mode("fg")
        self._refresh_editability()
        self._refresh_undo_actions()
        self.statusBar().showMessage(
            "Paint inside the object (foreground seeds).", 4000)

    def _mode_seed_bg(self):
        self.canvas.start_seed_mode("bg")
        self._refresh_editability()
        self._refresh_undo_actions()
        self.statusBar().showMessage(
            "Paint outside the object (background seeds).", 4000)

    def _mode_edit(self):
        self.canvas.enter_edit_mode()
        self._refresh_editability()
        self._refresh_undo_actions()
        self.statusBar().showMessage(
            "Edit: drag handles to move, right-click to delete, "
            "double-click an edge to add a vertex, drag a box to "
            "select then Delete to remove several.", 6000)

    def _mode_roi(self):
        self.canvas.start_roi_mode()
        self._refresh_editability()
        self._refresh_undo_actions()
        self.statusBar().showMessage(
            "Drag a box to zoom to it; tracing AND tiling are limited to "
            "that area (click once to clear it).", 6000)

    def _on_roi_selected(self, rect):
        """A trace area was dragged out: zoom so it fills the window
        (centered) and go back to panning."""
        self.canvas.zoom_to_rect(rect)
        self.act_mode_pan.setChecked(True)
        self._mode_pan()
        self._update_tile_grid()      # tiling follows the selected area
        self.statusBar().showMessage(
            "Area set (%d x %d px): Trace Poly and the print tiles now "
            "use only this region." % (round(rect.width()),
                                       round(rect.height())), 6000)

    def _on_roi_edited(self, rect):
        """The area was resized by dragging an edge: keep the view still,
        just refresh the tiling that depends on it."""
        self._update_tile_grid()
        self.statusBar().showMessage(
            "Area resized to %d x %d px." % (round(rect.width()),
                                             round(rect.height())), 4000)

    def clear_roi(self):
        self.canvas.clear_roi()
        self._update_tile_grid()      # back to traces / whole image
        self.statusBar().showMessage(
            "Area cleared; tracing and tiling use the whole image.", 4000)

    def _is_edit_mode(self):
        return self.act_mode_edit.isChecked()

    def _in_seed_mode(self):
        return self.act_mode_fg.isChecked() or self.act_mode_bg.isChecked()

    # ----- undo / redo (context dispatch) ----------------------------------

    def _do_undo(self):
        if self._in_seed_mode():
            self.canvas.undo_seed()
        else:
            self.undo_stack.undo()
            self._update_bbox()
        self._refresh_undo_actions()

    def _do_redo(self):
        if self._in_seed_mode():
            self.canvas.redo_seed()
        else:
            self.undo_stack.redo()
            self._update_bbox()
        self._refresh_undo_actions()

    def _refresh_undo_actions(self):
        if self._in_seed_mode():
            cu = self.canvas.has_photo() and self.canvas.can_undo_seed()
            cr = self.canvas.has_photo() and self.canvas.can_redo_seed()
            ulabel = rlabel = "seed stroke"
        else:
            cu = self.undo_stack.can_undo()
            cr = self.undo_stack.can_redo()
            ulabel = self.undo_stack.undo_label()
            rlabel = self.undo_stack.redo_label()
        self.act_undo.setEnabled(cu)
        self.act_redo.setEnabled(cr)
        self.act_undo.setToolTip(("Undo " + ulabel).strip() if cu else "Undo")
        self.act_redo.setToolTip(("Redo " + rlabel).strip() if cr else "Redo")

    # ----- edit sink (called by EditableContour) ---------------------------

    def record_move(self, contour, index, old_xy, new_xy):
        self.undo_stack.push(undo.FnCommand(
            "move vertex",
            undo=lambda: contour.move_vertex(index, old_xy[0], old_xy[1]),
            redo=lambda: contour.move_vertex(index, new_xy[0], new_xy[1])))

    def record_insert(self, contour, index, xy):
        self.undo_stack.push(undo.FnCommand(
            "add vertex",
            undo=lambda: contour.delete_vertex(index),
            redo=lambda: contour.insert_vertex_at(index, xy[0], xy[1])))

    def record_select(self, contour):
        """A click landed on `contour`: make its part the active one.

        Setting the panel row drives the rest - the row change handler
        owns _active_index, editability and the build panel, so there is
        one path into selection whichever way the user got there."""
        for i, layer in enumerate(self._objects):
            if contour in layer.contours:
                if i != self._active_index:
                    self.objects_panel.set_current_row(i)
                    self.statusBar().showMessage(
                        "Selected '%s'." % (layer.name,), 4000)
                return

    def record_delete(self, contour, index, xy):
        self.undo_stack.push(undo.FnCommand(
            "delete vertex",
            undo=lambda: contour.insert_vertex_at(index, xy[0], xy[1]),
            redo=lambda: contour.delete_vertex(index)))

    def _restore_measurement(self, fn, *args):
        """Run a ruler mutation and re-store the page.

        Undo/redo must write the page entry back too: rulers live only
        on the canvas, so an undone edit that is not re-stored would be
        resurrected by the next page switch or save."""
        fn(*args)
        self._store_current_page()

    def _on_measurement_edited(self, index, before, after):
        """A ruler endpoint was dragged, or the whole ruler moved.

        The canvas has ALREADY applied the change (the drag was live),
        so this only records the undo step and re-stores the page."""
        set_m = self.canvas.set_measurement
        self.undo_stack.push(undo.FnCommand(
            "move measurement",
            undo=lambda: self._restore_measurement(set_m, index, before),
            redo=lambda: self._restore_measurement(set_m, index, after)))
        self._store_current_page()

    def delete_measurement(self, index):
        """Right-click 'Delete This Measurement', as an undoable step."""
        quad = self.canvas.measurement_at(index)
        if quad is None:
            return
        self.canvas.remove_measurement(index)
        self.undo_stack.push(undo.FnCommand(
            "delete measurement",
            undo=lambda: self._restore_measurement(
                self.canvas.insert_measurement, index, quad),
            redo=lambda: self._restore_measurement(
                self.canvas.remove_measurement, index)))
        self._store_current_page()

    # ----- object management -----------------------------------------------

    def add_polygon(self):
        """New Polygon: create a polygon and start marking inside it."""
        if not self.canvas.has_photo():
            return
        self.new_object()
        self.act_mode_fg.setChecked(True)
        self._mode_seed_fg()

    def new_object(self):
        if not self.canvas.has_photo():
            return
        # Monotonic counter so deleting a polygon never reuses a name.
        self._polygon_counter += 1
        name = "Polygon %d" % (self._polygon_counter,)
        layer = ObjectLayer(self.canvas.scene_obj(), name, edit_sink=self)
        self._objects.append(layer)
        self._active_index = len(self._objects) - 1
        self._refresh_object_list()
        self._refresh_editability()

    def find_parts(self):
        """Tools > Find Parts: trace every closed outline on the sheet.

        The batch counterpart to painting seeds one part at a time. A
        drawn part is a closed loop of ink, so the sheet already says
        where the parts are; this is the same core the `find-parts`
        subcommand uses, which until now was the only way to reach it.

        Adds the parts as new objects rather than replacing what is
        there, so a sheet can be worked in passes - run it, keep what
        it found, then paint seeds for the ones it missed.
        """
        from PySide6.QtWidgets import QApplication, QMessageBox
        from ..core import find_parts as fp
        from ..model import Contour, TracedObject
        if self._loaded is None:
            return
        mpp = self.project.calibration.mm_per_pixel
        if not mpp:
            QMessageBox.information(
                self, "Find Parts",
                "Calibrate the scale first - every size this uses to "
                "tell a part from a stray mark is in millimetres.")
            return

        image = self._loaded.data
        x0 = y0 = 0
        rect = self.canvas.roi_rect()
        if rect is not None:        # Select Area limits the search
            x0 = max(0, int(rect.left()))
            y0 = max(0, int(rect.top()))
            x1 = min(self._loaded.pixel_width, int(rect.right()))
            y1 = min(self._loaded.pixel_height, int(rect.bottom()))
            if x1 - x0 > 8 and y1 - y0 > 8:
                image = image[y0:y1, x0:x1]
            else:
                x0 = y0 = 0

        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                found = fp.find_parts(
                    image, mpp, trace=True,
                    tolerance_mm=self.trace_tolerance_mm())
            finally:
                QApplication.restoreOverrideCursor()
        except ValueError as exc:
            QMessageBox.warning(self, "Find Parts", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Find Parts",
                                 "Find Parts failed: %s" % (exc,))
            return

        if not found:
            QMessageBox.information(
                self, "Find Parts",
                "No closed outlines found. A part whose outline a "
                "dimension line crosses never seals, so it cannot be "
                "found this way - trace those by painting seeds.")
            return

        self._sync_model()
        start = len(self._objects)
        models = []
        for k, cand in enumerate(found):
            pts = [(x + x0, y + y0) for x, y in cand.outline]
            obj = TracedObject(name="Part %d" % (start + k + 1))
            obj.contours.append(Contour(points=pts, closed=True))
            models.append(obj)

        self._add_layers(models)
        # Structural change: old edit commands point at contours that
        # are no longer the active object's, as Trace Poly does.
        self.undo_stack.clear()
        self.undo_stack.push(undo.FnCommand(
            "find parts",
            undo=lambda: self._truncate_layers(start),
            redo=lambda: self._add_layers(models)))

        total = sum(len(c.outline) for c in found)
        self.statusBar().showMessage(
            "Found %d part(s), %d points. Name them and set a plane to "
            "build them in CAD; parts a dimension line crosses are not "
            "found and still need seeds." % (len(found), total), 10000)

    def _add_layers(self, models):
        """Append object layers from models, selecting the first."""
        first = len(self._objects)
        for obj in models:
            self._objects.append(self._build_layer_from_model(obj))
        self._active_index = first if self._objects else -1
        self._sync_model()
        self._refresh_object_list()
        self._refresh_editability()
        self._update_bbox()
        self._update_tile_grid()

    def _truncate_layers(self, count):
        """Drop every layer from `count` on - the undo of _add_layers."""
        while len(self._objects) > count:
            self._objects[-1].remove()
            del self._objects[-1]
        self._active_index = min(self._active_index, len(self._objects) - 1)
        self._sync_model()
        self._refresh_object_list()
        self._refresh_editability()
        self._update_bbox()
        self._update_tile_grid()

    def clean_up_notches(self):
        """Tools > Clean Up Notches: square and 1/16 in-snap the active
        object, as one undo step.

        A separate action rather than part of tracing: it reshapes
        geometry on the assumption that the straight bits are stock
        notches, which is true of a model-aircraft former and false of
        most other drawings. Needs a calibrated scale - without one
        there is no 1/16 inch to snap to."""
        from PySide6.QtWidgets import QMessageBox
        from ..core import notches as nt
        if self._active_index < 0 or self._active_index >= len(self._objects):
            self.statusBar().showMessage("Select an object first.", 4000)
            return
        mpp = self.project.calibration.mm_per_pixel
        if not mpp:
            QMessageBox.information(
                self, "Clean Up Notches",
                "Calibrate the scale first - snapping to 1/16 in needs "
                "to know how big a pixel is.")
            return
        layer = self._objects[self._active_index]
        before = [list(c.points()) for c in layer.contours]
        reports = []
        after = []
        for pts in before:
            new_pts, report = nt.snap_notches(pts, mpp)
            after.append(new_pts)
            reports.append(report)
        total_snapped = sum(r.snapped for r in reports)
        total_axis = sum(r.axis_edges for r in reports)
        if not total_axis:
            self.statusBar().showMessage(
                "No square notch edges found in '%s' - nothing to clean "
                "up." % layer.name, 6000)
            return
        self._apply_contour_points(layer, after)
        self.undo_stack.push(undo.FnCommand(
            "clean up notches",
            undo=lambda: self._apply_contour_points(layer, before),
            redo=lambda: self._apply_contour_points(layer, after)))
        skipped = sum(r.out_of_tolerance for r in reports)
        worst = max((r.max_move_mm for r in reports), default=0.0)
        self.statusBar().showMessage(
            "%s on '%s'." % (_notch_summary(reports), layer.name), 9000)

    def clean_up_notches_all(self):
        """Tools > Clean Up Notches on EVERY part, as one undo step.

        A printwood sheet holds thirty to sixty parts and the action
        works on the active one, so cleaning a sheet meant thirty
        rounds of select-then-invoke. One undo step rather than
        thirty, because the user is deciding about the SHEET: if the
        result is wrong, it is wrong as a batch.

        The summary is per part, not a total, because a bulk
        operation that reports only "cleaned 10 parts" hides the one
        that went wrong.
        """
        from PySide6.QtWidgets import QMessageBox
        from ..core import notches as nt
        if not self._objects:
            self.statusBar().showMessage("Nothing to clean up.", 4000)
            return
        mpp = self.project.calibration.mm_per_pixel
        if not mpp:
            QMessageBox.information(
                self, "Clean Up Notches",
                "Calibrate the scale first - snapping to stock sizes "
                "needs to know how big a pixel is.")
            return

        jobs = []          # (layer, before, after, reports)
        for layer in self._objects:
            before = [list(c.points()) for c in layer.contours]
            if not before:
                continue
            after, reports = [], []
            for pts in before:
                new_pts, report = nt.snap_notches(pts, mpp)
                after.append(new_pts)
                reports.append(report)
            if sum(r.axis_edges for r in reports):
                jobs.append((layer, before, after, reports))
        if not jobs:
            self.statusBar().showMessage(
                "No square notch edges found on any part.", 6000)
            return

        def _apply(which):
            for layer, before, after, _r in jobs:
                self._apply_contour_points(
                    layer, before if which == "before" else after)

        _apply("after")
        self.undo_stack.push(undo.FnCommand(
            "clean up notches on %d parts" % len(jobs),
            undo=lambda: _apply("before"),
            redo=lambda: _apply("after")))

        # Per part, not a total: a bulk operation that reports only
        # "cleaned 10 parts" hides the one that went wrong. Kept off
        # a modal dialog, which would interrupt after every run and
        # cannot be read by a test or a script - the lines are left
        # on the window for whoever wants them, and the status bar
        # names the biggest mover, which is the one worth looking at.
        self.last_notch_report = [
            (layer.name, _notch_summary(reports))
            for layer, _b, _a, reports in jobs]
        worst_part, worst_mm = "", 0.0
        for layer, _b, _a, reports in jobs:
            m = max((r.max_move_mm for r in reports), default=0.0)
            if m > worst_mm:
                worst_part, worst_mm = layer.name, m
        self.statusBar().showMessage(
            "Cleaned %d part(s); largest move %.2f mm on '%s'."
            % (len(jobs), worst_mm, worst_part), 9000)

    def _transform_active(self, label, fn):
        """Apply a geometry transform to the active object, undoably.

        A parts sheet is a nesting: the draughtsman turned and
        mirrored parts to save material, so a traced outline often
        does not sit the way the part does on the aeroplane. Putting
        that right HERE means the user sees the result against the
        drawing, instead of the correction being carried as a
        placement setting by whatever reads the file later."""
        if not (0 <= self._active_index < len(self._objects)):
            self.statusBar().showMessage("Select an object first.", 4000)
            return
        layer = self._objects[self._active_index]
        before = [list(c.points()) for c in layer.contours]
        if not before:
            self.statusBar().showMessage(
                "'%s' has no outline to transform." % layer.name, 5000)
            return
        after = fn(before)
        self._apply_contour_points(layer, after)
        self.undo_stack.push(undo.FnCommand(
            label,
            undo=lambda: self._apply_contour_points(layer, before),
            redo=lambda: self._apply_contour_points(layer, after)))
        self.statusBar().showMessage(
            "%s '%s'." % (label.capitalize(), layer.name), 5000)

    def rotate_active_cw(self):
        from ..core import transform as tx
        self._transform_active("rotated 90 CW",
                               lambda lp: tx.rotate(lp, 1))

    def rotate_active_ccw(self):
        from ..core import transform as tx
        self._transform_active("rotated 90 CCW",
                               lambda lp: tx.rotate(lp, 3))

    def flip_active_horizontal(self):
        from ..core import transform as tx
        self._transform_active("flipped horizontally",
                               lambda lp: tx.flip(lp, horizontal=True))

    def flip_active_vertical(self):
        from ..core import transform as tx
        self._transform_active("flipped vertically",
                               lambda lp: tx.flip(lp, horizontal=False))

    def duplicate_active_object(self):
        """Copy the active object as a new part, offset so it is
        visible rather than hidden exactly under the original.

        The sheet prints two of many parts - a left and a right rib -
        and a model needs more copies still. Tracing each one again
        is wasted work when a copy and a flip says the same thing."""
        from ..core import transform as tx
        if not (0 <= self._active_index < len(self._objects)):
            self.statusBar().showMessage("Select an object first.", 4000)
            return
        src = self._objects[self._active_index]
        model_obj = src.to_model()
        self._polygon_counter += 1
        model_obj.name = "%s copy" % src.name
        # a visible nudge: a tenth of the part, at least 10 px
        pts = [list(c.points()) for c in src.contours]
        if pts:
            xs = [x for lp in pts for x, _y in lp]
            step = max(10.0, (max(xs) - min(xs)) / 10.0)
            moved = tx.translate(pts, step, step)
            for contour, loop in zip(model_obj.contours, moved):
                contour.points = [(float(x), float(y)) for x, y in loop]
        index = self._active_index + 1
        self._insert_layer_from_model(index, model_obj)
        # Structural change, as delete_active_object does.
        self.undo_stack.clear()
        self.statusBar().showMessage(
            "Duplicated '%s' as '%s'." % (src.name, model_obj.name), 6000)
    def _apply_contour_points(self, layer, point_lists):
        """Replace a layer's contour points and refresh what depends on
        them. Used by Clean Up Notches and by its undo."""
        # move_vertex is the existing primitive the undo stack already
        # uses, so this stays consistent with vertex editing rather
        # than introducing a second way to change a contour.
        for contour, pts in zip(layer.contours, point_lists):
            for i, (x, y) in enumerate(pts):
                if i < contour.vertex_count():
                    contour.move_vertex(i, float(x), float(y))
        self._sync_model()
        self._update_bbox()
        self._update_tile_grid()
        self._refresh_scale_readout()

    def delete_active_object(self):
        if self._active_index < 0:
            return
        index = self._active_index
        snapshot = self._objects[index].to_model()
        self._remove_layer_at(index)
        # Structural change: keep the history simple and free of stale targets.
        self.undo_stack.clear()
        self.undo_stack.push(undo.FnCommand(
            "delete object",
            undo=lambda: self._insert_layer_from_model(index, snapshot),
            redo=lambda: self._remove_layer_at(index)))

    def _remove_layer_at(self, index):
        if not (0 <= index < len(self._objects)):
            return
        self._objects[index].remove()
        del self._objects[index]
        if self._active_index >= len(self._objects):
            self._active_index = len(self._objects) - 1
        self._refresh_object_list()
        self._refresh_editability()
        self._update_bbox()

    def _insert_layer_from_model(self, index, model_obj):
        layer = self._build_layer_from_model(model_obj)
        index = max(0, min(index, len(self._objects)))
        self._objects.insert(index, layer)
        self._active_index = index
        self._refresh_object_list()
        self._refresh_editability()
        self._update_bbox()

    def rename_active_object(self):
        if self._active_index < 0:
            return
        current = self._objects[self._active_index].name
        name, ok = QInputDialog.getText(
            self, "Rename Object", "Name:", text=current)
        if ok and name.strip():
            self._objects[self._active_index].name = name.strip()
            self._refresh_object_list()

    def _on_rename_committed(self, layer, name):
        """An in-place rename from clicking a row's name."""
        layer.name = name
        self._refresh_object_list()

    def edit_sheet_stock(self):
        """Stock...: edit the named sheets this model is cut from."""
        dlg = SheetStockDialog(self.project.sheets, self)
        if dlg.exec() != SheetStockDialog.Accepted:
            return
        renames = dlg.renames()
        self.project.sheets = dlg.sheets()
        # Parts point at sheets by name, so a rename has to be carried
        # over or every part on that sheet would silently fall back to
        # the sheet-wide default.
        if renames:
            for layer in self._objects:
                new_name = renames.get(layer.build.sheet)
                if new_name:
                    layer.build.sheet = new_name
        self.objects_panel.set_sheets(self.project.sheets)
        self._refresh_build_panel()
        self.statusBar().showMessage(
            "%d sheet(s) of stock." % (len(self.project.sheets),), 5000)

    def sort_objects(self):
        """Order the parts list by name, numerically.

        Reorders the real layer list, not a view of it, because
        rows ARE indices into it everywhere else (assignment takes
        row numbers) and the saved file keeps this order - which is
        the point: a sorted list is how a duplicate name shows
        itself."""
        from ..core.project_io import natural_key
        if len(self._objects) < 2:
            return
        before = list(self._objects)
        active = (self._objects[self._active_index]
                  if 0 <= self._active_index < len(self._objects)
                  else None)
        after = sorted(before, key=lambda lyr: natural_key(lyr.name))
        if after == before:
            self.statusBar().showMessage(
                "Already in order." , 4000)
            return

        def apply(order):
            self._objects = list(order)
            # the active PART stays active, wherever it landed
            self._active_index = (self._objects.index(active)
                                  if active is not None else -1)
            self._refresh_object_list()
            self._refresh_editability()
            self._refresh_build_panel()

        apply(after)
        self.undo_stack.push(undo.FnCommand(
            "sort parts", undo=lambda: apply(before),
            redo=lambda: apply(after)))
        dupes = self._duplicate_names()
        msg = "%d part(s) sorted by name." % (len(self._objects),)
        if dupes:
            msg += "  Repeated name(s): " + ", ".join(dupes)
        self.statusBar().showMessage(msg, 8000)

    def _duplicate_names(self):
        """Names used by more than one part, in list order.

        Reported rather than fixed: which of two parts called 6 is
        really 7 is a question only the plan can answer."""
        seen, dupes = set(), []
        for layer in self._objects:
            key = (layer.name or "").strip().lower()
            if key in seen:
                if layer.name not in dupes:
                    dupes.append(layer.name)
            seen.add(key)
        return dupes

    def stitch_pages(self):
        """Tools > Stitch Pages: join two scans of one drawing.

        Two pages ticked in the Pages panel are offered as A and B, in
        that order; otherwise the current image is page A. The
        project's scale (if calibrated) is offered as the pages' for the
        seam check. Add as Page puts the joined image after the
        current page; Save writes a file and opens it on request."""
        import os
        from ..core.jobs import IMAGE_EXTS
        from .stitch_dialog import StitchDialog
        path_a = self.project.source_image_path
        if not (path_a and os.path.isfile(path_a)
                and path_a.lower().endswith(IMAGE_EXTS)):
            path_a = None
        path_b = None
        rows = self.pages_panel.checked_rows()
        if len(rows) == 2:
            path_a, path_b = (self.project.pages[r].source_path
                              for r in rows)
        dlg = StitchDialog(self, path_a=path_a, path_b=path_b,
                           mm_per_px=self.project.calibration.mm_per_pixel)
        dlg.exec()
        if dlg.page_path:
            self._add_result_page(dlg.page_path, dlg.mm_per_px())
        elif dlg.opened_path:
            self.open_path(dlg.opened_path)

    def _add_result_page(self, path, mm_per_px=None):
        """Put an image a page tool wrote into the job, after the
        current page, and switch to it. With no job yet it starts one.
        `mm_per_px` is the page's own scale; None leaves that to the
        DPI in the file."""
        if not self.project.pages:
            self.projects.load_photo(path)
            if mm_per_px and self._loaded is not None:
                self.project.calibration.mm_per_pixel = mm_per_px
                self._pin_page_scale()
                self._refresh_scale_readout()
            return
        self._store_current_page()
        at = self.project.current_page + 1
        self.project.pages.insert(
            at, PageEntry(source_path=path, mm_per_pixel=mm_per_px))
        self._refresh_pages_panel()
        self.activate_page(at)

    def straighten_page(self):
        """Tools > Straighten Page: turn a scan that lay askew.

        The current image, if there is one, is offered as the page.
        Add as Page puts the result after the current page, at the
        current page's scale when that is the page that was turned;
        Save writes a file and opens it on request."""
        import os
        from ..core.jobs import IMAGE_EXTS
        from .straighten_dialog import StraightenDialog
        path = self.project.source_image_path
        if not (path and os.path.isfile(path)
                and path.lower().endswith(IMAGE_EXTS)):
            path = None
        dlg = StraightenDialog(self, path=path)
        dlg.exec()
        if dlg.page_path:
            # turning keeps the scale: the turned page's own, if it is
            # the current page, else whatever its file declares
            same = path and dlg.path() and os.path.samefile(path, dlg.path())
            self._add_result_page(
                dlg.page_path,
                self.project.calibration.mm_per_pixel if same else None)
        elif dlg.opened_path:
            self.open_path(dlg.opened_path)

    def edit_naming_scheme(self):
        """Tools > Part Numbering: what this plan's numbers mean.

        Recorded per project because plans disagree - this sheet
        numbers its formers 1..10 and uses F and T for longerons,
        where the usual convention would stand a longeron on end.
        Only consulted for parts with no plane of their own."""
        dlg = NamingSchemeDialog(self.project.name_planes, self)
        if dlg.exec() != NamingSchemeDialog.Accepted:
            return
        planes = dlg.name_planes()
        # Nothing recorded means 'use the usual convention', which
        # is None rather than an empty dict - an empty dict would
        # mean 'no name implies anything', a different claim.
        self.project.name_planes = planes or None
        if not planes:
            self.statusBar().showMessage(
                "Part numbering: the usual convention (F = former, "
                "R = rib).", 6000)
            return
        shown = ", ".join(
            "%s = %s" % (key or "(number)", value or "nothing")
            for key, value in sorted(planes.items()))
        self.statusBar().showMessage("Part numbering: " + shown, 9000)

    def _on_assign_sheet(self, rows, name):
        """Put every selected part on sheet `name` ("" clears it)."""
        layers = [self._objects[r] for r in rows
                  if 0 <= r < len(self._objects)]
        if not layers:
            return
        before = [(lyr, lyr.build.sheet) for lyr in layers]
        target = name or None

        def apply(value):
            for lyr in layers:
                lyr.build.sheet = value
            self._refresh_build_panel()

        def undo_fn():
            for lyr, old in before:
                lyr.build.sheet = old
            self._refresh_build_panel()

        apply(target)
        self.undo_stack.push(undo.FnCommand(
            "assign sheet", undo=undo_fn, redo=lambda: apply(target)))
        sheet = self.project.sheet_named(target)
        mm = None if sheet is None else sheet.thickness_mm
        self.statusBar().showMessage(
            "%d part(s) %s%s." % (
                len(layers),
                ("on " + target) if target else "cleared of sheet stock",
                "" if mm is None else " (%g mm)" % mm), 6000)

    def _on_sheet_thickness_changed(self, mm):
        """Sheet stock: the default thickness for every unset part."""
        self.project.sheet_thickness_mm = mm
        self._refresh_build_panel()

    def _on_build_changed(self, field, value):
        """Write one placement field onto the SELECTED layer.

        Onto the layer, not the model: _sync_model rebuilds
        project.objects from the layers, so a value written to the
        model would be discarded at the next export.
        """
        if not (0 <= self._active_index < len(self._objects)):
            return
        setattr(self._objects[self._active_index].build, field, value)
        self._refresh_build_panel()

    def _refresh_build_panel(self):
        """Show the selected layer's build settings, or clear them."""
        layer = (self._objects[self._active_index]
                 if 0 <= self._active_index < len(self._objects) else None)
        self.objects_panel.set_build(
            None if layer is None else layer.build,
            sheet_mm=self.project.sheet_thickness_mm)

    def _on_object_row_changed(self, row):
        if 0 <= row < len(self._objects):
            self._active_index = row
            self._refresh_editability()
            self._refresh_build_panel()

    def _refresh_object_list(self):
        self.objects_panel.set_layers(self._objects, self._active_index)
        self._refresh_build_panel()

    def _on_visibility_toggled(self, layer, visible):
        layer.set_visible(visible)
        self._refresh_editability()

    def _refresh_editability(self):
        edit = self._is_edit_mode()
        for i, layer in enumerate(self._objects):
            # Visibility is owned by the per-object toggle; here we only decide
            # which object exposes its draggable vertex handles.
            layer.set_editable(edit and i == self._active_index)

    # ----- overlays / scale (delegated to OverlayController) ---------------

    def effective_mm_per_pixel(self, scale):
        return self.overlays.effective_mm_per_pixel(scale)

    def _update_bbox(self):
        self.overlays.update_bbox()

    def _update_tile_grid(self, *args):
        self.overlays.update_tile_grid()

    def set_tiles_overlay(self, on):
        self.overlays.set_tiles_overlay(on)

    def _on_margin_changed(self, value):
        self.project.margin_mm = float(value)
        self._update_bbox()

    # ----- readouts --------------------------------------------------------

    def set_unit(self, unit):
        self.project.calibration.display_unit = unit
        for u, action in self.act_units.items():
            action.setChecked(u == unit)
        self.canvas.refresh_measure_labels()   # rulers follow the unit
        self._refresh_scale_readout()

    def _refresh_scale_readout(self):
        c = self.project.calibration
        if not c.is_calibrated:
            if self.project.source_image_path:
                self._scale_label.setText(
                    "%d × %d px  —  not calibrated"
                    % (self.project.pixel_width, self.project.pixel_height))
            else:
                self._scale_label.setText("No photo loaded")
            return
        unit = c.display_unit
        size = self.project.real_size_mm()
        w = calib.from_mm(size[0], unit)
        h = calib.from_mm(size[1], unit)
        mpp_unit = calib.from_mm(c.mm_per_pixel, unit)
        self._scale_label.setText(
            "%d × %d px   |   %.5g %s/px   |   real size %.4g × %.4g %s"
            % (self.project.pixel_width, self.project.pixel_height,
               mpp_unit, unit, w, h, unit))

    def _on_cursor_moved(self, scene_pt):
        if not self.canvas.has_photo():
            return
        x, y = scene_pt.x(), scene_pt.y()
        c = self.project.calibration
        if c.is_calibrated:
            unit = c.display_unit
            mx = calib.from_mm(x * c.mm_per_pixel, unit)
            my = calib.from_mm(y * c.mm_per_pixel, unit)
            self._cursor_label.setText(
                "x %.0f, y %.0f px  (%.3g, %.3g %s)" % (x, y, mx, my, unit))
        else:
            self._cursor_label.setText("x %.0f, y %.0f px" % (x, y))
