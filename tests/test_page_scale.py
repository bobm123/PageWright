"""A page's scale travels with it: read from a scan's header, written
into the pages the app makes, kept per page, and the page images kept
beside the project (PLAN 16.51)."""

import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

from pagewright.core import image_io, jobs, project_io   # noqa: E402
from pagewright.model import PageEntry, Project           # noqa: E402

MPP_200 = 25.4 / 200.0


def _scan(path, dpi=200, size=(200, 120)):
    """A white page with a level bar, declaring `dpi` (None: no DPI)."""
    img = np.full((size[1], size[0], 3), 255, np.uint8)
    cv2.line(img, (20, 60), (180, 60), (0, 0, 0), 2)
    image_io.write_image(str(path), img, (25.4 / dpi) if dpi else None)
    return str(path)


# ----- core: the header ------------------------------------------------------

def test_a_png_keeps_the_scale_it_was_written_with(tmp_path):
    fp = _scan(tmp_path / "a.png", dpi=200)
    loaded = image_io.load_image(fp)
    assert loaded.dpi == pytest.approx(200.0, abs=0.01)
    assert loaded.mm_per_pixel == pytest.approx(MPP_200, rel=1e-5)
    assert loaded.data.shape == (120, 200, 3)      # still a valid PNG


def test_a_png_with_no_density_has_no_scale(tmp_path):
    fp = _scan(tmp_path / "a.png", dpi=None)
    assert image_io.read_dpi(fp) is None
    assert image_io.load_image(fp).mm_per_pixel is None


@pytest.mark.parametrize("dpi", [72, 96])
def test_a_placeholder_density_is_not_a_scale(tmp_path, dpi):
    fp = _scan(tmp_path / "a.png", dpi=dpi)
    loaded = image_io.load_image(fp)
    assert loaded.dpi == pytest.approx(dpi, abs=0.05)   # read...
    assert loaded.mm_per_pixel is None                  # ...not trusted


def test_a_jpeg_density_is_read(tmp_path):
    fp = str(tmp_path / "a.jpg")
    cv2.imwrite(fp, np.full((40, 60, 3), 255, np.uint8))
    assert image_io.read_dpi(fp) is None           # OpenCV writes none
    data = bytearray(open(fp, "rb").read())
    assert data[6:11] == b"JFIF\0"
    data[13:18] = struct.pack(">BHH", 1, 300, 300)
    open(fp, "wb").write(bytes(data))
    assert image_io.read_dpi(fp) == 300.0
    data[13:18] = struct.pack(">BHH", 2, 100, 100)      # per cm
    open(fp, "wb").write(bytes(data))
    assert image_io.read_dpi(fp) == pytest.approx(254.0)


def test_a_file_that_is_not_an_image_has_no_density(tmp_path):
    fp = tmp_path / "a.txt"
    fp.write_text("not an image")
    assert image_io.read_dpi(str(fp)) is None
    assert image_io.read_dpi(str(tmp_path / "missing.png")) is None


# ----- core: the jobs --------------------------------------------------------

def test_info_takes_a_scans_scale_from_its_header(tmp_path):
    result = jobs.info(_scan(tmp_path / "a.png", dpi=200))
    assert result.is_calibrated
    assert result.mm_per_pixel == pytest.approx(MPP_200, rel=1e-5)


def test_a_scale_flag_outranks_the_header(tmp_path):
    result = jobs.info(_scan(tmp_path / "a.png", dpi=200), dpi=300)
    assert result.mm_per_pixel == pytest.approx(25.4 / 300.0)


def test_straightening_keeps_the_scale(tmp_path):
    out = str(tmp_path / "out.png")
    jobs.straighten(_scan(tmp_path / "a.png", dpi=200), out, angle_deg=1.0)
    assert image_io.load_image(out).mm_per_pixel == pytest.approx(
        MPP_200, rel=1e-5)


def test_stitching_keeps_page_as_scale_and_checks_with_it(tmp_path):
    from pagewright.core import stitch as st
    a = _scan(tmp_path / "a.png", dpi=200)
    b = _scan(tmp_path / "b.png", dpi=200)
    out = str(tmp_path / "out.png")
    # B placed 100 px right of A: (150, 60) on A to (150, 60) on B is
    # 100 px, which at 200 DPI is half an inch
    result = jobs.stitch(a, b, out, placement=st.Placement(dx=100),
                         checks=[((150, 60), (150, 60), "0.5in")])
    assert result.checks[0]["error"] == pytest.approx(0.0, abs=1e-4)
    assert image_io.load_image(out).mm_per_pixel == pytest.approx(
        MPP_200, rel=1e-5)


def test_a_seam_check_with_no_scale_anywhere_is_still_refused(tmp_path):
    a = _scan(tmp_path / "a.png", dpi=None)
    b = _scan(tmp_path / "b.png", dpi=None)
    with pytest.raises(jobs.JobError, match="scale"):
        jobs.stitch(a, b, str(tmp_path / "out.png"),
                    checks=[((150, 60), (50, 60), "1in")])


# ----- core: the project -----------------------------------------------------

def test_a_pages_own_scale_round_trips_and_is_absent_when_unset():
    assert "mm_per_pixel" not in PageEntry(source_path="a.png").to_dict()
    d = PageEntry(source_path="a.png", mm_per_pixel=0.127).to_dict()
    assert PageEntry.from_dict(d).mm_per_pixel == 0.127


def _project_with_temp_pages(tmp_path):
    temp = tmp_path / "temp"
    paths = []
    for name in ("one", "two"):
        (temp / name).mkdir(parents=True)
        paths.append(_scan(temp / name / "page.png"))    # same file name
    keep = _scan(tmp_path / "mine.png")
    project = Project()
    project.pages = [PageEntry(source_path=p) for p in paths + [keep]]
    project.source_image_path = paths[1]
    project.current_page = 1
    return project, str(temp), paths, keep


def test_saving_adopts_pages_held_in_the_temp_folder(tmp_path):
    project, temp, paths, keep = _project_with_temp_pages(tmp_path)
    proj = str(tmp_path / "job" / "plan.tiproj.json")
    os.makedirs(os.path.dirname(proj))
    moved = project_io.adopt_temp_pages(project, proj, temp_dir=temp)
    folder = str(tmp_path / "job" / "plan_pages")
    assert [new for _old, new in moved] == [
        os.path.join(folder, "page.png"), os.path.join(folder, "page-2.png")]
    assert [pg.source_path for pg in project.pages] == [
        os.path.join(folder, "page.png"), os.path.join(folder, "page-2.png"),
        keep]                                    # the user's own file stays
    assert project.source_image_path == os.path.join(folder, "page-2.png")
    assert all(os.path.isfile(pg.source_path) for pg in project.pages)
    assert all(os.path.isfile(p) for p in paths)      # copied, not moved


def test_adopting_twice_copies_nothing_more(tmp_path):
    project, temp, _paths, keep = _project_with_temp_pages(tmp_path)
    proj = str(tmp_path / "plan.tiproj.json")
    project_io.adopt_temp_pages(project, proj, temp_dir=temp)
    assert project_io.adopt_temp_pages(project, proj, temp_dir=temp) == []
    # even when the project itself lives under the temp folder, the
    # pages already in its folder are not copied again
    moved = project_io.adopt_temp_pages(project, proj,
                                        temp_dir=str(tmp_path))
    assert [old for old, _new in moved] == [keep]
    assert sorted(os.listdir(str(tmp_path / "plan_pages"))) == [
        "mine.png", "page-2.png", "page.png"]


# ----- the window ------------------------------------------------------------

def _window():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pagewright.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    return MainWindow()


def test_a_loaded_scan_is_calibrated_from_its_header(tmp_path):
    w = _window()
    w.projects.load_photo(_scan(tmp_path / "a.png", dpi=200))
    assert w.project.calibration.mm_per_pixel == pytest.approx(
        MPP_200, rel=1e-5)
    w.projects.load_photo(_scan(tmp_path / "b.png", dpi=None))
    assert not w.project.calibration.is_calibrated


def test_each_page_keeps_its_own_scale(tmp_path):
    w = _window()
    w.projects.load_photo(_scan(tmp_path / "a.png", dpi=200))
    w._append_pages([_scan(tmp_path / "b.png", dpi=300),
                     _scan(tmp_path / "c.png", dpi=None)])
    w._on_scale_set(0.5)                  # by hand, on page 1
    w.activate_page(1)                    # its file says 300 DPI
    assert w.project.calibration.mm_per_pixel == pytest.approx(
        25.4 / 300, rel=1e-5)
    w.activate_page(2)                    # no claim: the job's carries on
    assert w.project.calibration.mm_per_pixel == pytest.approx(
        25.4 / 300, rel=1e-5)
    w.activate_page(0)                    # the hand value outranks 200 DPI
    assert w.project.calibration.mm_per_pixel == 0.5


def test_add_as_page_puts_the_straightened_page_after_its_source(tmp_path):
    w = _window()
    w.projects.load_photo(_scan(tmp_path / "a.png", dpi=200))
    w._append_pages([_scan(tmp_path / "b.png", dpi=200)])
    from pagewright.ui.straighten_dialog import StraightenDialog
    dlg = StraightenDialog(w, path=w.project.source_image_path)
    dlg.set_angle(1.0)
    dlg._add_page()
    assert dlg.page_path and os.path.isfile(dlg.page_path)
    w._add_result_page(dlg.page_path, w.project.calibration.mm_per_pixel)
    names = [os.path.basename(pg.source_path) for pg in w.project.pages]
    assert names == ["a.png", "a-straight.png", "b.png"]
    assert w.project.current_page == 1
    assert w.project.pixel_width > 200            # the canvas grew
    assert w.project.calibration.mm_per_pixel == pytest.approx(
        MPP_200, rel=1e-5)


def test_stitch_add_as_page_carries_the_dialogs_scale(tmp_path):
    w = _window()
    from pagewright.ui.stitch_dialog import StitchDialog
    dlg = StitchDialog(w, path_a=_scan(tmp_path / "a.png", dpi=200),
                       path_b=_scan(tmp_path / "b.png", dpi=200))
    assert dlg.mm_per_px() == pytest.approx(MPP_200, rel=1e-5)
    dlg._add_page()
    assert os.path.basename(dlg.page_path) == "a+b.png"
    w._add_result_page(dlg.page_path, dlg.mm_per_px())    # starts a job
    assert len(w.project.pages) == 1
    assert w.project.calibration.mm_per_pixel == pytest.approx(
        MPP_200, rel=1e-5)


def test_saving_the_project_brings_derived_pages_beside_it(tmp_path):
    w = _window()
    w.projects.load_photo(_scan(tmp_path / "a.png", dpi=200))
    img = np.full((50, 80, 3), 255, np.uint8)
    w.add_derived_pages([img], "a_flat", activate=True, mm_per_px=0.1)
    temp_path = w.project.source_image_path
    proj = str(tmp_path / "job.tiproj.json")
    w.projects._write_project(proj)
    kept = os.path.join(str(tmp_path / "job_pages"), "a_flat.png")
    assert w.project.pages[1].source_path == kept
    assert w._loaded.path == kept and temp_path != kept
    again = project_io.load_project(proj)
    assert again.source_image_path == kept
    assert again.pages[1].mm_per_pixel == 0.1
    assert image_io.load_image(kept).mm_per_pixel == pytest.approx(
        0.1, rel=1e-4)
