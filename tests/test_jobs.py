"""Headless jobs (core/jobs.py): no Qt, no display, no stdout.

These tests are the contract that makes the CLI possible. The most
important one is test_jobs_do_not_import_qt - if that ever fails, the
headless half of the app has quietly become GUI-only.
"""

import io
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pagewright.core import jobs        # noqa: E402

SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
    'viewBox="%s">%s</svg>')
DEFAULT_INNER = '<rect x="10" y="10" width="380" height="280"/>'


def _svg(tmp_path, name="art.svg", width="400mm", height="300mm",
         viewbox="0 0 400 300", inner=DEFAULT_INNER):
    fp = tmp_path / name
    fp.write_text(SVG_TEMPLATE % (width, height, viewbox, inner),
                  encoding="utf-8")
    return str(fp)


def _png(tmp_path, name="photo.png", w=600, h=400):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((h, w, 3), 255, np.uint8)
    cv2.rectangle(img, (20, 20), (w - 20, h - 20), (0, 0, 0), 3)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp


def _read(path):
    return io.open(path, encoding="utf-8").read()


# ----- the headless contract ----------------------------------------------

def test_jobs_do_not_import_qt(tmp_path):
    """A full job must run with no Qt loaded at all.

    Checked in a FRESH interpreter: another test in this process may
    already have imported PySide6 for the GUI smoke tests, so reading
    sys.modules here would pass or fail on test ORDER rather than on
    what the job itself pulls in.
    """
    import subprocess
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    script = "; ".join([
        "import sys",
        "sys.path.insert(0, %r)" % src,
        "from pagewright.core import jobs",
        "jobs.tile(%r, out_dir=%r)" % (_svg(tmp_path),
                                       str(tmp_path / "out")),
        "leaked = [m for m in sys.modules if 'PySide6' in m]",
        "print('LEAKED' if leaked else 'CLEAN')",
    ])
    proc = subprocess.run([sys.executable, "-c", script],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "CLEAN" in proc.stdout, proc.stdout

def test_jobs_module_has_no_ui_imports():
    # Parse the real import statements rather than grepping the text -
    # the module docstring names pagewright.ui to explain the rule.
    import ast
    path = os.path.join(os.path.dirname(__file__), "..", "src",
                        "pagewright", "core", "jobs.py")
    tree = ast.parse(_read(path))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            # level 2 + "ui" would be pagewright.ui from core/
            imported.add("%s%s" % ("." * (node.level or 0),
                                   node.module or ""))
    banned = [m for m in imported
              if "PySide6" in m or m.endswith("ui") or ".ui." in m]
    assert banned == [], "jobs imports GUI modules: %s" % banned


# ----- classify / scale ----------------------------------------------------

def test_classify_knows_the_input_kinds():
    assert jobs.classify("a.svg") == "svg"
    assert jobs.classify("a.PDF") == "pdf"
    assert jobs.classify("a.png") == "image"
    assert jobs.classify("a.tiproj.json") == "project"
    # a bare .json is a project too, and must not read as an image
    assert jobs.classify("a.json") == "project"
    assert jobs.classify("a.txt") is None


def test_resolve_scale_accepts_one_spec_at_a_time():
    from pagewright.model import Project
    p = Project()
    mpp, why = jobs.resolve_scale(p, 1000, 500, dpi=254.0)
    assert mpp == pytest.approx(0.1)
    assert "254" in why
    mpp, _ = jobs.resolve_scale(p, 1000, 500, mm_per_px=0.25)
    assert mpp == pytest.approx(0.25)
    # width/height are the REAL size of the whole image
    mpp, _ = jobs.resolve_scale(p, 1000, 500, width="200mm")
    assert mpp == pytest.approx(0.2)
    mpp, _ = jobs.resolve_scale(p, 1000, 500, height="10cm")
    assert mpp == pytest.approx(0.2)
    # nothing given -> no opinion
    assert jobs.resolve_scale(p, 1000, 500) == (None, None)


def test_resolve_scale_rejects_conflicts_and_nonsense():
    from pagewright.model import Project
    p = Project()
    with pytest.raises(jobs.JobError):
        jobs.resolve_scale(p, 100, 100, dpi=300, width="10mm")
    with pytest.raises(jobs.JobError):
        jobs.resolve_scale(p, 100, 100, dpi=0)
    with pytest.raises(jobs.JobError):
        jobs.resolve_scale(p, 100, 100, mm_per_px=-1)
    with pytest.raises(jobs.JobError):
        jobs.resolve_scale(p, 100, 100, width="not a length")


# ----- load_source ---------------------------------------------------------

def test_svg_source_is_calibrated_from_the_document(tmp_path):
    src = jobs.load_source(_svg(tmp_path))
    assert src.kind == "svg"
    assert src.project.calibration.is_calibrated
    assert src.size_mm == pytest.approx((380.0, 280.0))
    assert src.image_bgr is None          # vector: no pixels
    assert "SVG" in src.calibrated_by


def test_image_source_has_no_scale_until_told(tmp_path):
    src = jobs.load_source(_png(tmp_path))
    assert src.kind == "image"
    assert not src.project.calibration.is_calibrated
    assert src.image_bgr is not None
    src2 = jobs.load_source(_png(tmp_path, "b.png"), dpi=254.0)
    assert src2.project.calibration.mm_per_pixel == pytest.approx(0.1)


def test_explicit_scale_overrides_the_svg_header(tmp_path):
    # A wrong header must be correctable from the command line.
    src = jobs.load_source(_svg(tmp_path), mm_per_px=1.0)
    assert src.project.calibration.mm_per_pixel == pytest.approx(1.0)


def test_missing_and_unsupported_files_raise_joberror(tmp_path):
    with pytest.raises(jobs.JobError):
        jobs.load_source(str(tmp_path / "nope.svg"))
    bad = tmp_path / "x.txt"
    bad.write_text("hello", encoding="utf-8")
    with pytest.raises(jobs.JobError):
        jobs.load_source(str(bad))


def test_base_name_strips_the_double_extension(tmp_path):
    from pagewright.core import project_io
    from pagewright.model import Project
    p = Project()
    p.pixel_width, p.pixel_height = 100, 100
    p.calibration.mm_per_pixel = 1.0
    fp = str(tmp_path / "job.tiproj.json")
    project_io.save_project(p, fp)
    src = jobs.load_source(fp)
    assert src.base_name == "job"


# ----- info ----------------------------------------------------------------

def test_info_reports_size_contents_and_tile_plan(tmp_path):
    r = jobs.info(_svg(tmp_path))
    assert r.kind == "svg"
    assert r.is_calibrated
    assert r.size_mm == pytest.approx((380.0, 280.0))
    assert r.object_count == 1
    assert r.contour_count == 1
    plan = r.tile_plan
    assert plan["sheets"] == plan["cols"] * plan["rows"]
    assert plan["sheets"] > 1          # 380x280 mm exceeds one Letter sheet


def test_info_predicts_the_same_sheet_count_that_tile_writes(tmp_path):
    # If these ever disagree, info is lying about the job.
    path = _svg(tmp_path)
    for page, land in (("Letter", False), ("A4", False), ("A4", True)):
        predicted = jobs.info(path, page=page, landscape=land)
        actual = jobs.tile(path, page=page, landscape=land, dry_run=True)
        assert predicted.tile_plan["sheets"] == actual.sheets, (page, land)


def test_info_on_an_uncalibrated_image_says_so(tmp_path):
    r = jobs.info(_png(tmp_path))
    assert not r.is_calibrated
    assert r.tile_plan is None
    assert r.pixel_width == 600


def test_info_writes_nothing(tmp_path):
    path = _svg(tmp_path)
    before = sorted(os.listdir(str(tmp_path)))
    jobs.info(path)
    assert sorted(os.listdir(str(tmp_path))) == before


# ----- tile ----------------------------------------------------------------

def test_tile_writes_one_svg_per_sheet(tmp_path):
    out = str(tmp_path / "tiles")
    r = jobs.tile(_svg(tmp_path), out_dir=out)
    assert r.sheets >= 4
    on_disk = sorted(os.listdir(out))
    assert len(on_disk) == r.sheets
    assert sorted(r.names) == on_disk
    letter_w = 'width="215.9mm"'
    letter_h = 'height="279.4mm"'
    for name in on_disk:
        text = _read(os.path.join(out, name))
        assert letter_w in text
        assert letter_h in text


def test_tile_honours_page_and_orientation(tmp_path):
    out = str(tmp_path / "a4")
    jobs.tile(_svg(tmp_path), out_dir=out, page="A4", landscape=True)
    text = _read(os.path.join(out, os.listdir(out)[0]))
    assert 'width="297mm"' in text
    assert 'height="210mm"' in text


def test_tile_dry_run_writes_nothing(tmp_path):
    out = str(tmp_path / "nope")
    r = jobs.tile(_svg(tmp_path), out_dir=out, dry_run=True)
    assert r.sheets > 0
    assert not os.path.exists(out)


def test_tile_is_idempotent(tmp_path):
    out = str(tmp_path / "twice")
    first = jobs.tile(_svg(tmp_path), out_dir=out)
    second = jobs.tile(_svg(tmp_path), out_dir=out)
    assert sorted(os.listdir(out)) == sorted(first.names)
    assert first.names == second.names


def test_tile_overlap_and_margin_accept_units(tmp_path):
    path = _svg(tmp_path)
    a = jobs.tile(path, overlap="10mm", dry_run=True)
    b = jobs.tile(path, overlap="1cm", dry_run=True)
    assert a.sheets == b.sheets
    assert a.plan["overlap_mm"] == pytest.approx(b.plan["overlap_mm"])
    # a bigger overlap needs at least as many sheets
    c = jobs.tile(path, overlap="40mm", dry_run=True)
    assert c.sheets >= a.sheets


def test_tile_scale_percent_changes_the_output_size(tmp_path):
    path = _svg(tmp_path)
    full = jobs.tile(path, dry_run=True)
    half = jobs.tile(path, scale_percent=50, dry_run=True)
    assert half.size_mm[0] == pytest.approx(full.size_mm[0] / 2.0)
    assert half.sheets <= full.sheets


def test_tile_refuses_an_image_with_no_scale(tmp_path):
    with pytest.raises(jobs.JobError) as exc:
        jobs.tile(_png(tmp_path), out_dir=str(tmp_path / "o"))
    # the message must say how to fix it
    assert "no scale" in str(exc.value)


def test_tile_embeds_the_photo_for_image_sources(tmp_path):
    out = str(tmp_path / "emb")
    jobs.tile(_png(tmp_path), out_dir=out, dpi=254.0)
    text = _read(os.path.join(out, os.listdir(out)[0]))
    assert "data:image/png;base64," in text


def test_tile_needs_something_to_draw(tmp_path):
    # An image with no traces and no embedded photo has no content.
    with pytest.raises(jobs.JobError):
        jobs.tile(_png(tmp_path), out_dir=str(tmp_path / "o2"),
                  dpi=254.0, embed_image=False)


def test_embed_image_needs_pixels(tmp_path):
    with pytest.raises(jobs.JobError) as exc:
        jobs.tile(_svg(tmp_path), out_dir=str(tmp_path / "o3"),
                  embed_image=True)
    assert "no pixels" in str(exc.value)


def test_tile_progress_callback_is_called(tmp_path):
    seen = []
    jobs.tile(_svg(tmp_path), out_dir=str(tmp_path / "p"),
              progress=seen.append)
    assert seen
    assert any("wrote" in m for m in seen)


def test_tile_base_name_controls_the_filenames(tmp_path):
    out = str(tmp_path / "named")
    r = jobs.tile(_svg(tmp_path), out_dir=out, base_name="pattern")
    assert all(n.startswith("pattern-r") for n in r.names)


# ----- export_svg ---------------------------------------------------------

def test_export_svg_writes_a_true_scale_document(tmp_path):
    out = str(tmp_path / "out.svg")
    r = jobs.export_svg(_svg(tmp_path), out_path=out)
    assert os.path.isfile(out)
    text = _read(out)
    assert 'width="390mm"' in text or "mm" in text
    assert r.objects == 1
    assert r.bytes_written > 0
    assert r.size_mm == pytest.approx((380.0, 280.0))


def test_export_svg_inkscape_flavour_names_its_layers(tmp_path):
    out = str(tmp_path / "ink.svg")
    jobs.export_svg(_svg(tmp_path), out_path=out, inkscape=True)
    text = _read(out)
    assert 'inkscape:label="Trace"' in text


def test_export_svg_defaults_its_output_beside_the_input(tmp_path):
    src = _svg(tmp_path, name="named.svg")
    r = jobs.export_svg(src)
    assert os.path.basename(r.path) == "named.svg"
    assert os.path.dirname(r.path) == os.path.dirname(src)


def test_export_svg_refuses_an_uncalibrated_image(tmp_path):
    with pytest.raises(jobs.JobError) as exc:
        jobs.export_svg(_png(tmp_path), out_path=str(tmp_path / "x.svg"))
    assert "no scale" in str(exc.value)


def test_export_svg_needs_something_to_draw(tmp_path):
    # an image with no traces and no embedding has no content
    with pytest.raises(jobs.JobError):
        jobs.export_svg(_png(tmp_path), out_path=str(tmp_path / "y.svg"),
                        dpi=254.0, embed_image=False)


# ----- import_svg ---------------------------------------------------------

def test_import_svg_writes_a_project_to_scale(tmp_path):
    out = str(tmp_path / "job.tiproj.json")
    r = jobs.import_svg(_svg(tmp_path), out_path=out)
    assert os.path.isfile(out)
    assert r.size_mm == pytest.approx((380.0, 280.0))
    assert r.objects == 1 and r.contours == 1
    # and the project it wrote really does load
    src = jobs.load_source(out)
    assert src.project.calibration.is_calibrated
    assert src.size_mm == pytest.approx((380.0, 280.0))


def test_import_then_export_keeps_the_size(tmp_path):
    proj = str(tmp_path / "rt.tiproj.json")
    jobs.import_svg(_svg(tmp_path), out_path=proj)
    out = str(tmp_path / "rt.svg")
    r = jobs.export_svg(proj, out_path=out)
    assert r.size_mm == pytest.approx((380.0, 280.0))


def test_import_svg_rejects_a_non_svg(tmp_path):
    bad = tmp_path / "bad.svg"
    bad.write_text("<html>nope</html>", encoding="utf-8")
    with pytest.raises(jobs.JobError):
        jobs.import_svg(str(bad), out_path=str(tmp_path / "x.json"))


# ----- flatten ------------------------------------------------------------

def _page_photo(tmp_path, name="page.png"):
    """A dark frame with a light page in it, which detect_page can find."""
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((700, 900, 3), 30, np.uint8)
    cv2.rectangle(img, (120, 90), (780, 610), (245, 245, 240), -1)
    for k in range(8):               # some text lines to refine against
        y = 150 + k * 55
        cv2.line(img, (170, y), (730, y), (40, 40, 40), 4)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp


def test_flatten_straightens_a_page_without_any_human_input(tmp_path):
    out = str(tmp_path / "flat")
    r = jobs.flatten([_page_photo(tmp_path)], out_dir=out)
    assert r.pages == 1
    assert not r.failed
    written = r.written[0][1]
    assert os.path.isfile(written)


def test_flatten_dry_run_writes_nothing(tmp_path):
    out = str(tmp_path / "nope")
    r = jobs.flatten([_page_photo(tmp_path)], out_dir=out, dry_run=True)
    assert r.pages == 1
    assert not os.path.exists(out)


def test_flatten_records_a_bad_page_and_carries_on(tmp_path):
    # One unreadable photo must not abandon the rest of the book.
    good = _page_photo(tmp_path, "good.png")
    out = str(tmp_path / "flat2")
    r = jobs.flatten([str(tmp_path / "missing.png"), good], out_dir=out)
    assert r.pages == 1
    assert len(r.failed) == 1
    assert "not found" in r.failed[0][1]


def test_flatten_fails_loudly_when_every_page_fails(tmp_path):
    with pytest.raises(jobs.JobError):
        jobs.flatten([str(tmp_path / "a.png"), str(tmp_path / "b.png")],
                     out_dir=str(tmp_path / "o"))


def test_flatten_rejects_a_bad_dpi(tmp_path):
    with pytest.raises(jobs.JobError):
        jobs.flatten([_page_photo(tmp_path)], out_dir=str(tmp_path / "o"),
                     dpi=0)


def test_flatten_needs_at_least_one_input():
    with pytest.raises(jobs.JobError):
        jobs.flatten([])


# ----- ocr ----------------------------------------------------------------

def test_ocr_reports_a_missing_engine_as_a_joberror(tmp_path):
    from pagewright.core import ocr as ocr_mod
    if ocr_mod.availability_error() is None:
        pytest.skip("Tesseract is installed here")
    with pytest.raises(jobs.JobError) as exc:
        jobs.ocr(_png(tmp_path))
    # the message must say how to fix it
    assert "pytesseract" in str(exc.value) or "Tesseract" in str(exc.value)


def test_ocr_refuses_a_vector_source(tmp_path):
    from pagewright.core import ocr as ocr_mod
    if ocr_mod.availability_error() is not None:
        pytest.skip("OCR engine not installed")
    with pytest.raises(jobs.JobError) as exc:
        jobs.ocr(_svg(tmp_path))
    assert "no pixels" in str(exc.value)


# ----- find_parts ---------------------------------------------------------

def _plan(tmp_path, name="plan.png"):
    """A sheet with three closed part outlines on it."""
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    mmpp = 0.1                      # 10 px per mm
    img = np.full((1500, 2000, 3), 255, np.uint8)
    for (x, y, w, h) in ((200, 200, 700, 500), (1100, 200, 400, 300),
                         (200, 800, 500, 400)):
        cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 0), 3)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp, mmpp


def test_find_parts_locates_the_outlines(tmp_path):
    path, mmpp = _plan(tmp_path)
    r = jobs.find_parts(path, mm_per_px=mmpp)
    assert r.count == 3
    areas = [c.area_mm2 for c in r.candidates]
    assert areas == sorted(areas, reverse=True)


def test_find_parts_can_trace_and_save_a_project(tmp_path):
    path, mmpp = _plan(tmp_path)
    out = str(tmp_path / "parts.tiproj.json")
    r = jobs.find_parts(path, mm_per_px=mmpp, out_path=out)
    assert os.path.isfile(out)
    assert all(c.outline for c in r.candidates)
    # the project it wrote is a real one the other jobs can use
    info = jobs.info(out)
    assert info.object_count == 3
    assert info.is_calibrated
    assert info.object_names == ["Part 1", "Part 2", "Part 3"]


def test_find_parts_output_feeds_straight_into_tile(tmp_path):
    # The point of the command: raster plan in, printable tiles out,
    # with no human marking anything.
    path, mmpp = _plan(tmp_path)
    proj = str(tmp_path / "p.tiproj.json")
    jobs.find_parts(path, mm_per_px=mmpp, out_path=proj)
    tiles = jobs.tile(proj, out_dir=str(tmp_path / "t"))
    assert tiles.sheets >= 1


def test_find_parts_needs_a_scale(tmp_path):
    path, _mmpp = _plan(tmp_path)
    with pytest.raises(jobs.JobError) as exc:
        jobs.find_parts(path)
    assert "no scale" in str(exc.value)


def test_find_parts_refuses_a_vector_source(tmp_path):
    with pytest.raises(jobs.JobError) as exc:
        jobs.find_parts(_svg(tmp_path))
    assert "no pixels" in str(exc.value)


def test_find_parts_limit_is_honoured(tmp_path):
    path, mmpp = _plan(tmp_path)
    assert jobs.find_parts(path, mm_per_px=mmpp, limit=2).count == 2

# ----- source_from_project (the GUI seam) --------------------------------

def test_source_from_project_needs_no_file(tmp_path):
    """The GUI holds a live project, not a path. If this needed a file,
    the window would have to save to a temp file to reach the job
    layer - which is why it kept its own copy of the rules instead."""
    src = jobs.load_source(_svg(tmp_path))
    live = jobs.source_from_project(src.project)
    assert live.path is None
    assert live.project is src.project
    out = str(tmp_path / "live.svg")
    result = jobs.export_svg_source(live, out_path=out)
    assert os.path.isfile(out)
    assert result.objects == len(src.project.objects)


def test_export_svg_source_enforces_the_same_rules_as_the_cli(tmp_path):
    """Same validation whichever front end calls it: that is the whole
    point of the split."""
    src = jobs.load_source(_png(tmp_path))      # a photo has no scale
    live = jobs.source_from_project(src.project, image_bgr=src.image_bgr)
    with pytest.raises(jobs.JobError) as exc:
        jobs.export_svg_source(live, out_path=str(tmp_path / "n.svg"))
    assert "no scale" in str(exc.value)


def test_export_svg_source_carries_the_measurement_layer(tmp_path):
    """annotations is GUI-only (there are no headless rulers yet), so
    the shared path has to accept it rather than the GUI forking."""
    src = jobs.load_source(_svg(tmp_path))
    live = jobs.source_from_project(src.project)
    out = str(tmp_path / "ann.svg")
    jobs.export_svg_source(
        live, out_path=out, inkscape=True,
        annotations={"measurements": [(0.0, 0.0, 100.0, 0.0)]})
    text = io.open(out, encoding="utf-8").read()
    assert 'id="measurements"' in text


# ----- export_svg, one region of the page ---------------------------------

def _embedded_photo_size(text):
    """(width, height) in pixels of the photo embedded in an SVG."""
    import base64
    import re
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    b64 = re.search(r'href="data:image/png;base64,([^"]+)"', text).group(1)
    img = cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8),
                       cv2.IMREAD_COLOR)
    return img.shape[1], img.shape[0]


def test_export_svg_of_a_region_is_that_region_and_no_more(tmp_path):
    # 254 dpi is 0.1 mm a pixel: 200 x 100 px is 20 x 10 mm, and the
    # page adds the 5 mm margin on every side.
    out = str(tmp_path / "area.svg")
    r = jobs.export_svg(_png(tmp_path), out_path=out, dpi=254,
                        region_px=(100, 50, 300, 150))
    text = _read(out)
    assert 'width="30mm" height="20mm"' in text
    assert r.size_mm == pytest.approx((30.0, 20.0))
    assert _embedded_photo_size(text) == (200, 100)
    assert r.objects == 0                # a page with no traces is allowed
    assert '<g id="trace">' in text      # the empty layer is still there


def test_export_svg_region_is_held_inside_the_image(tmp_path):
    # corners given backwards and past the edge of a 600 x 400 image
    out = str(tmp_path / "edge.svg")
    jobs.export_svg(_png(tmp_path), out_path=out, dpi=254,
                    region_px=(900, 400, 500, 300))
    assert _embedded_photo_size(_read(out)) == (100, 100)


def test_export_svg_refuses_a_region_off_the_image(tmp_path):
    with pytest.raises(jobs.JobError) as exc:
        jobs.export_svg(_png(tmp_path), out_path=str(tmp_path / "no.svg"),
                        dpi=254, region_px=(700, 0, 800, 100))
    assert "region" in str(exc.value)
