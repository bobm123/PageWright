"""CLI front end (cli.py): argv in, text out, exit codes.

cli.run takes injectable streams and returns an exit code instead of
calling sys.exit, so these tests drive the real command path without a
subprocess and without touching stdout.
"""

import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pagewright import cli        # noqa: E402

SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
    'viewBox="%s">%s</svg>')


def _svg(tmp_path, name="art.svg", width="400mm", height="300mm",
         viewbox="0 0 400 300",
         inner='<rect x="10" y="10" width="380" height="280"/>'):
    fp = tmp_path / name
    fp.write_text(SVG_TEMPLATE % (width, height, viewbox, inner),
                  encoding="utf-8")
    return str(fp)


def _png(tmp_path, name="photo.png", w=600, h=400):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((h, w, 3), 255, np.uint8)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp


def _run(argv):
    """Run a command, returning (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(argv, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


# ----- info ---------------------------------------------------------------

def test_info_prints_a_readable_report(tmp_path):
    code, out, _err = _run(["info", _svg(tmp_path)])
    assert code == cli.EXIT_OK
    assert "svg" in out
    assert "380.0 mm x 280.0 mm" in out
    assert "tile plan" in out
    assert "sheet(s)" in out


def test_info_json_is_machine_readable(tmp_path):
    code, out, _err = _run(["info", _svg(tmp_path), "--json"])
    assert code == cli.EXIT_OK
    data = json.loads(out)
    assert data["kind"] == "svg"
    assert data["calibrated"] is True
    assert data["size_mm"] == pytest.approx([380.0, 280.0])
    assert data["tile_plan"]["sheets"] >= 4


def test_info_reports_an_uncalibrated_image(tmp_path):
    code, out, _err = _run(["info", _png(tmp_path)])
    assert code == cli.EXIT_OK
    assert "NOT CALIBRATED" in out
    assert "--dpi" in out               # tells the user the way out


def test_info_accepts_a_scale_flag(tmp_path):
    code, out, _err = _run(["info", _png(tmp_path), "--dpi", "254"])
    assert code == cli.EXIT_OK
    assert "NOT CALIBRATED" not in out
    assert "60.0 mm x 40.0 mm" in out   # 600x400 px at 0.1 mm/px


def test_info_page_flag_changes_the_plan(tmp_path):
    path = _svg(tmp_path)
    _c1, letter, _e1 = _run(["info", path, "--json"])
    _c2, a4, _e2 = _run(["info", path, "--page", "A4", "--json"])
    assert json.loads(letter)["tile_plan"]["page"] == "Letter"
    assert json.loads(a4)["tile_plan"]["page"] == "A4"


# ----- tile ---------------------------------------------------------------

def test_tile_writes_the_sheets_and_reports(tmp_path):
    out_dir = str(tmp_path / "tiles")
    code, out, err = _run(["tile", _svg(tmp_path), "-o", out_dir])
    assert code == cli.EXIT_OK
    assert "written to" in out
    assert "sheet(s)" in out
    assert "wrote" in err               # progress goes to stderr
    assert len(os.listdir(out_dir)) >= 4


def test_tile_quiet_says_nothing_on_success(tmp_path):
    out_dir = str(tmp_path / "q")
    code, out, err = _run(["tile", _svg(tmp_path), "-o", out_dir, "-q"])
    assert code == cli.EXIT_OK
    assert out == ""
    assert err == ""
    assert os.listdir(out_dir)


def test_tile_dry_run_writes_nothing(tmp_path):
    out_dir = str(tmp_path / "dry")
    code, out, _err = _run(["tile", _svg(tmp_path), "-o", out_dir, "-n"])
    assert code == cli.EXIT_OK
    assert "dry run" in out
    assert not os.path.exists(out_dir)


def test_tile_missing_scale_fails_with_guidance(tmp_path):
    code, out, err = _run(["tile", _png(tmp_path),
                           "-o", str(tmp_path / "x")])
    assert code == cli.EXIT_ERROR
    assert "--dpi" in err
    assert out == ""                    # errors do not pollute stdout


def test_tile_missing_file_fails_cleanly(tmp_path):
    code, _out, err = _run(["tile", str(tmp_path / "nope.svg")])
    assert code == cli.EXIT_ERROR
    assert "not found" in err


def test_tile_units_on_overlap(tmp_path):
    path = _svg(tmp_path)
    c1, o1, _e1 = _run(["tile", path, "-n", "--overlap", "10mm"])
    c2, o2, _e2 = _run(["tile", path, "-n", "--overlap", "1cm"])
    assert (c1, c2) == (cli.EXIT_OK, cli.EXIT_OK)
    assert o1.splitlines()[0] == o2.splitlines()[0]


def test_tile_rejects_a_bad_length(tmp_path):
    code, _out, err = _run(["tile", _svg(tmp_path), "-n",
                            "--overlap", "soon"])
    assert code == cli.EXIT_ERROR
    assert "--overlap" in err


# ----- parser / dispatch --------------------------------------------------

def test_no_subcommand_prints_help():
    code, out, _err = _run([])
    assert code == cli.EXIT_OK
    assert "COMMAND" in out


def test_commands_tuple_matches_the_parser():
    # main.py dispatches on COMMANDS, so a command missing from it would
    # be swallowed by the GUI parser instead of running.
    parser = cli.build_parser()
    actions = [a for a in parser._actions
               if getattr(a, "choices", None) and a.dest == "command"]
    assert actions, "no subparsers found"
    assert set(actions[0].choices) == set(cli.COMMANDS)


def test_conflicting_scale_flags_are_a_usage_error(tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(["info", _svg(tmp_path), "--dpi", "300", "--width", "10mm"])
    assert exc.value.code == 2


def test_cli_never_imports_qt(tmp_path):
    """The CLI must work on a machine with no display.

    Run in a FRESH interpreter - the GUI smoke tests import PySide6
    into this same process, so sys.modules here reflects test order,
    not what the CLI needs.
    """
    import subprocess
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    script = "; ".join([
        "import sys",
        "sys.path.insert(0, %r)" % src,
        "from pagewright import cli",
        "cli.run(['tile', %r, '-o', %r, '-q'])"
        % (_svg(tmp_path), str(tmp_path / "noqt")),
        "leaked = [m for m in sys.modules if 'PySide6' in m]",
        "print('LEAKED' if leaked else 'CLEAN')",
    ])
    proc = subprocess.run([sys.executable, "-c", script],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "CLEAN" in proc.stdout, proc.stdout

# ----- main.py dispatch ---------------------------------------------------

def test_wants_cli_recognises_subcommands():
    from pagewright.main import _wants_cli
    assert _wants_cli(["info", "x.svg"])
    assert _wants_cli(["tile", "x.svg"])
    assert _wants_cli(["--debug", "info", "x.svg"])
    # a plain file argument is the GUI, not a command
    assert not _wants_cli(["photo.png"])
    assert not _wants_cli([])
    # --help belongs to the GUI parser, which documents both halves
    assert not _wants_cli(["--help"])
    assert not _wants_cli(["-h"])


def test_main_runs_a_command_without_starting_qt(tmp_path, monkeypatch,
                                                 capsys):
    # The real entry point, exercised as a user would call it.
    from pagewright import main as main_mod
    svg = _svg(tmp_path)
    monkeypatch.setattr(sys, "argv", ["pagewright", "info", svg])
    code = main_mod.main()
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert "380.0 mm" in captured.out
    # (that this needs no Qt is asserted in a clean interpreter by
    #  test_cli_never_imports_qt)


def test_top_level_help_lists_the_subcommands():
    from pagewright.main import _parse_args
    # _parse_args builds the GUI parser; its epilog must name the
    # headless commands or they are undiscoverable.
    import contextlib
    buf = io.StringIO()
    with contextlib.suppress(SystemExit):
        with contextlib.redirect_stdout(buf):
            _parse_args(["--help"])
    text = buf.getvalue()
    for command in cli.COMMANDS:
        assert command in text


# ----- export-svg / import-svg --------------------------------------------

def test_export_svg_command(tmp_path):
    out = str(tmp_path / "out.svg")
    code, stdout, _err = _run(["export-svg", _svg(tmp_path), "-o", out])
    assert code == cli.EXIT_OK
    assert os.path.isfile(out)
    assert "object(s)" in stdout
    assert "380.0 mm" in stdout


def test_import_svg_command_writes_a_loadable_project(tmp_path):
    out = str(tmp_path / "job.tiproj.json")
    code, stdout, _err = _run(["import-svg", _svg(tmp_path), "-o", out])
    assert code == cli.EXIT_OK
    assert os.path.isfile(out)
    assert "written to" in stdout
    # the project round-trips through the other commands
    code2, info_out, _e2 = _run(["info", out, "--json"])
    assert code2 == cli.EXIT_OK
    assert json.loads(info_out)["calibrated"] is True


def test_the_whole_chain_runs_from_the_command_line(tmp_path):
    # import -> tile, which is the point of having these commands.
    proj = str(tmp_path / "chain.tiproj.json")
    assert _run(["import-svg", _svg(tmp_path), "-o", proj, "-q"])[0] == 0
    tiles = str(tmp_path / "tiles")
    assert _run(["tile", proj, "-o", tiles, "-q"])[0] == 0
    assert len(os.listdir(tiles)) >= 4


def test_export_svg_without_a_scale_fails_with_guidance(tmp_path):
    code, _out, err = _run(["export-svg", _png(tmp_path),
                            "-o", str(tmp_path / "x.svg")])
    assert code == cli.EXIT_ERROR
    assert "--dpi" in err


# ----- flatten ------------------------------------------------------------

def _page_photo(tmp_path, name="page.png"):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((700, 900, 3), 30, np.uint8)
    cv2.rectangle(img, (120, 90), (780, 610), (245, 245, 240), -1)
    for k in range(8):
        y = 150 + k * 55
        cv2.line(img, (170, y), (730, y), (40, 40, 40), 4)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp


def test_flatten_command(tmp_path):
    out = str(tmp_path / "flat")
    code, stdout, _err = _run(["flatten", _page_photo(tmp_path), "-o", out])
    assert code == cli.EXIT_OK
    assert "1 page(s) flattened" in stdout
    assert len(os.listdir(out)) == 1


def test_flatten_dry_run_writes_nothing(tmp_path):
    out = str(tmp_path / "dry")
    code, stdout, _err = _run(["flatten", _page_photo(tmp_path),
                               "-o", out, "-n"])
    assert code == cli.EXIT_OK
    assert "dry run" in stdout
    assert not os.path.exists(out)


def test_flatten_reports_skipped_pages_and_exits_non_zero(tmp_path):
    # A script needs to know some pages did not make it.
    out = str(tmp_path / "part")
    code, stdout, err = _run(["flatten", str(tmp_path / "missing.png"),
                              _page_photo(tmp_path), "-o", out])
    assert code == cli.EXIT_ERROR
    assert "skipped" in err
    assert "1 page(s) flattened" in stdout
    assert len(os.listdir(out)) == 1       # the good one still landed


# ----- ocr ----------------------------------------------------------------

def test_ocr_without_an_engine_fails_cleanly(tmp_path):
    from pagewright.core import ocr as ocr_mod
    if ocr_mod.availability_error() is None:
        pytest.skip("Tesseract is installed here")
    code, out, err = _run(["ocr", _png(tmp_path)])
    assert code == cli.EXIT_ERROR
    assert out == ""                       # errors stay off stdout
    assert "pytesseract" in err or "Tesseract" in err


# ----- the registry stays in step -----------------------------------------

def test_every_command_has_a_handler():
    # COMMANDS drives main.py's dispatch, so a command listed there with
    # no handler would be swallowed by the GUI parser instead of running.
    assert set(cli.COMMANDS) == set(cli._HANDLERS)


# ----- find-parts ---------------------------------------------------------

def _plan(tmp_path, name="plan.png"):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((1500, 2000, 3), 255, np.uint8)
    for (x, y, w, h) in ((200, 200, 700, 500), (1100, 200, 400, 300),
                         (200, 800, 500, 400)):
        cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 0), 3)
    fp = str(tmp_path / name)
    cv2.imwrite(fp, img)
    return fp


def test_find_parts_command(tmp_path):
    code, stdout, _err = _run(["find-parts", _plan(tmp_path),
                               "--mm-per-px", "0.1"])
    assert code == cli.EXIT_OK
    assert "3 part(s)" in stdout
    assert "mm2" in stdout


def test_find_parts_json_gives_an_agent_what_it_needs(tmp_path):
    code, stdout, _err = _run(["find-parts", _plan(tmp_path),
                               "--mm-per-px", "0.1", "--trace", "--json"])
    assert code == cli.EXIT_OK
    data = json.loads(stdout)
    assert data["count"] == 3
    part = data["parts"][0]
    # enough to act on without a second call
    for key in ("bbox", "centroid", "area_mm2", "size_mm", "outline"):
        assert key in part
    assert len(part["bbox"]) == 4
    assert part["outline"] and len(part["outline"]) >= 4


def test_find_parts_saves_a_project_that_tiles(tmp_path):
    proj = str(tmp_path / "parts.tiproj.json")
    assert _run(["find-parts", _plan(tmp_path), "--mm-per-px", "0.1",
                 "-o", proj, "-q"])[0] == cli.EXIT_OK
    assert os.path.isfile(proj)
    tiles = str(tmp_path / "tiles")
    assert _run(["tile", proj, "-o", tiles, "-q"])[0] == cli.EXIT_OK
    assert os.listdir(tiles)


def test_find_parts_without_a_scale_fails_with_guidance(tmp_path):
    code, _out, err = _run(["find-parts", _plan(tmp_path)])
    assert code == cli.EXIT_ERROR
    assert "--dpi" in err

def test_scale_guidance_names_the_flags_only_on_the_cli(tmp_path):
    """The job layer serves the GUI too, so it says "supply one"; the
    flags are named here, by cli._hint."""
    code, _out, err = _run(["export-svg", _png(tmp_path)])
    assert code == cli.EXIT_ERROR
    assert "no scale" in err and "--mm-per-px" in err


# ----- export-recipe -----------------------------------------------------

def _traced_project(tmp_path, thickness=None):
    """A saved project with one traced part, for the recipe route."""
    from pagewright.core import project_io
    from pagewright.model import Build, Contour, Project, TracedObject
    p = Project()
    p.pixel_width, p.pixel_height = 400, 300
    p.calibration.mm_per_pixel = 0.5
    p.sheet_thickness_mm = thickness
    o = TracedObject(name="Former 3",
                     build=Build(plane="YZ", station_mm=40.0))
    o.contours.append(Contour(points=[(10, 10), (110, 10), (110, 90),
                                      (10, 90)]))
    p.objects.append(o)
    path = str(tmp_path / "parts.tiproj.json")
    project_io.save_project(p, path)
    return path


def test_export_recipe_command(tmp_path):
    out = str(tmp_path / "r" / "recipe.json")
    code, stdout, _err = _run(["export-recipe",
                               _traced_project(tmp_path, 1.6),
                               "-o", out])
    assert code == cli.EXIT_OK
    assert "1 part(s)" in stdout
    assert os.path.isfile(out)


def test_export_recipe_takes_a_fraction_for_the_stock(tmp_path):
    """1/16 in is how balsa is sold and what the plan prints."""
    import json
    out = str(tmp_path / "r2" / "recipe.json")
    assert _run(["export-recipe", _traced_project(tmp_path), "-o", out,
                 "--thickness", "1/16in", "-q"])[0] == cli.EXIT_OK
    with open(out, encoding="utf-8") as fh:
        doc = json.load(fh)
    dist = doc["timeline"][1]["extrude"]["extentOne"]["distance"]
    assert dist["value"] == pytest.approx(0.15875)      # cm


def test_export_recipe_without_a_thickness_fails_and_says_so(tmp_path):
    code, _out, err = _run(["export-recipe", _traced_project(tmp_path),
                            "-o", str(tmp_path / "r3" / "recipe.json")])
    assert code == cli.EXIT_ERROR
    assert "thickness" in err


# ----- import-dxf --------------------------------------------------------

def _dxf_file(tmp_path, name="part.dxf"):
    """A 40x30 mm square with a 5 mm hole, as SolidCraft writes them."""
    body = ""
    for x0, y0, x1, y1 in ((0, 0, 40, 0), (40, 0, 40, 30),
                           (40, 30, 0, 30), (0, 30, 0, 0)):
        body += ("0\nLINE\n8\n0\n10\n%f\n20\n%f\n11\n%f\n21\n%f\n"
                 % (x0, y0, x1, y1))
    body += "0\nCIRCLE\n8\n0\n10\n20.0\n20\n15.0\n40\n5.0\n"
    text = ("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
            "0\nSECTION\n2\nENTITIES\n" + body + "0\nENDSEC\n0\nEOF\n")
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_import_dxf_command(tmp_path):
    out = str(tmp_path / "back.tiproj.json")
    code, stdout, _err = _run(["import-dxf", _dxf_file(tmp_path),
                               "-o", out])
    assert code == cli.EXIT_OK
    assert "2 loop(s)" in stdout and "40.0 x 30.0 mm" in stdout
    assert os.path.isfile(out)


def test_a_reimported_part_tiles(tmp_path):
    """The point of the return leg: a part modified in CAD prints as a
    1:1 pattern again."""
    proj = str(tmp_path / "back.tiproj.json")
    assert _run(["import-dxf", _dxf_file(tmp_path), "-o", proj,
                 "-q"])[0] == cli.EXIT_OK
    tiles = str(tmp_path / "t")
    assert _run(["tile", proj, "-o", tiles, "-q"])[0] == cli.EXIT_OK
    assert os.listdir(tiles)


def test_detail_controls_how_many_points_a_curve_costs(tmp_path):
    """These plans were drawn with a French curve, so the user picks
    how much fidelity is worth paying for."""
    import json
    counts = {}
    for detail in ("0.05", "0.5"):
        out = str(tmp_path / ("d%s.tiproj.json" % detail))
        assert _run(["import-dxf", _dxf_file(tmp_path), "-o", out,
                     "--detail", detail, "-q"])[0] == cli.EXIT_OK
        with open(out, encoding="utf-8") as fh:
            doc = json.load(fh)
        hole = doc["objects"][0]["contours"][1]
        counts[detail] = len(hole["points"])
    assert counts["0.05"] > counts["0.5"]


# ----- stitch ---------------------------------------------------------------

def _two_pages(tmp_path):
    """Two 100 x 80 pages of one drawing: a 60 px bar that starts on A
    at x=70 and, with B at dx=90, ends on B at x=40."""
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    a = np.full((80, 100, 3), 255, np.uint8)
    b = np.full((80, 100, 3), 255, np.uint8)
    a[40:43, 70:100] = 0
    b[40:43, 0:41] = 0
    pa, pb = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    cv2.imwrite(pa, a)
    cv2.imwrite(pb, b)
    return pa, pb


def test_stitch_writes_the_image_and_a_stitch_file(tmp_path):
    pa, pb = _two_pages(tmp_path)
    out = str(tmp_path / "spread.png")
    code, stdout, _ = _run(["stitch", pa, pb, "--offset", "90", "0",
                            "-o", out])
    assert code == cli.EXIT_OK
    assert "(190 x 80 px)" in stdout
    assert os.path.isfile(out)
    with open(str(tmp_path / "spread.stitch.json"), encoding="utf-8") as fh:
        doc = json.load(fh)
    assert doc["page_b"] == "b.png"
    assert doc["placement"]["dx"] == 90.0


def test_a_seam_check_that_holds_passes(tmp_path):
    pa, pb = _two_pages(tmp_path)
    code, stdout, _ = _run(["stitch", pa, pb, "--offset", "90", "0",
                            "--check", "70", "41", "40", "41", "60mm",
                            "--mm-per-px", "1", "-o",
                            str(tmp_path / "s.png")])
    assert code == cli.EXIT_OK
    assert "60.00 mm measured" in stdout and "ok" in stdout


def test_a_seam_check_that_fails_exits_non_zero_but_still_writes(tmp_path):
    pa, pb = _two_pages(tmp_path)
    out = str(tmp_path / "s.png")
    code, stdout, stderr = _run(["stitch", pa, pb, "--offset", "80", "0",
                                 "--check", "70", "41", "40", "41", "60",
                                 "--mm-per-px", "1", "-o", out])
    assert code == cli.EXIT_ERROR
    assert "OUT" in stdout and "beyond" in stderr
    assert os.path.isfile(out)


def test_a_seam_check_needs_a_scale(tmp_path):
    pa, pb = _two_pages(tmp_path)
    code, _, stderr = _run(["stitch", pa, pb, "--check", "1", "1", "1",
                            "1", "5in", "-o", str(tmp_path / "s.png")])
    assert code == cli.EXIT_ERROR
    assert "--dpi or --mm-per-px" in stderr


def test_stitch_from_a_stitch_file_reruns_and_rechecks(tmp_path):
    pa, pb = _two_pages(tmp_path)
    out = str(tmp_path / "s.png")
    assert _run(["stitch", pa, pb, "--offset", "90", "0", "--check",
                 "70", "41", "40", "41", "60", "--mm-per-px", "1",
                 "-o", out, "-q"])[0] == cli.EXIT_OK
    side = str(tmp_path / "s.stitch.json")
    # the recorded check is re-measured at a corrected-wrong offset
    code, stdout, _ = _run(["stitch", "--from", side, "--offset", "85",
                            "0", "-o", str(tmp_path / "t.png")])
    assert code == cli.EXIT_ERROR
    assert "55.00 mm measured" in stdout
    # and with nothing overridden it writes back where it came from
    assert _run(["stitch", "--from", side, "-q"])[0] == cli.EXIT_OK


def test_stitch_will_not_overwrite_a_source_page(tmp_path):
    pa, pb = _two_pages(tmp_path)
    code, _, stderr = _run(["stitch", pa, pb, "-o", pa])
    assert code == cli.EXIT_ERROR
    assert "overwrite" in stderr


# ----- straighten ---------------------------------------------------------

def _skewed_page(tmp_path):
    """A page with a bar from (20, 40) to (120, 44): 2.29 deg clockwise."""
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    img = np.full((80, 140, 3), 255, np.uint8)
    cv2.line(img, (20, 40), (120, 44), (0, 0, 0), 2, cv2.LINE_AA)
    fp = str(tmp_path / "skew.png")
    cv2.imwrite(fp, img)
    return fp


def test_straighten_by_an_angle_writes_a_larger_copy(tmp_path):
    src, dst = _skewed_page(tmp_path), str(tmp_path / "s.png")
    code, out, _ = _run(["straighten", src, "--angle", "-2.29", "-o", dst])
    assert code == cli.EXIT_OK
    assert "2.290 deg counter-clockwise" in out
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    got = cv2.imread(dst)
    assert got.shape[1] > 140 and got.shape[0] > 80


def test_straighten_by_a_line_levels_it(tmp_path):
    src, dst = _skewed_page(tmp_path), str(tmp_path / "s.png")
    code, out, _ = _run(["straighten", src, "--line", "20", "40", "120",
                         "44", "-o", dst, "-q"])
    assert code == cli.EXIT_OK and out == ""
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    ys, xs = np.nonzero(cv2.imread(dst, cv2.IMREAD_GRAYSCALE) < 128)
    left, right = xs < xs.mean(), xs >= xs.mean()
    assert abs(ys[left].mean() - ys[right].mean()) < 0.3


def test_straighten_will_not_overwrite_its_source(tmp_path):
    src = _skewed_page(tmp_path)
    code, _, stderr = _run(["straighten", src, "--angle", "1", "-o", src])
    assert code == cli.EXIT_ERROR
    assert "overwrite" in stderr


def test_export_svg_region_flag(tmp_path):
    out = str(tmp_path / "area.svg")
    code, stdout, _err = _run(
        ["export-svg", _png(tmp_path), "-o", out, "--dpi", "254",
         "--region", "100", "50", "300", "150"])
    assert code == cli.EXIT_OK
    assert "30.0 mm x 20.0 mm" in stdout
    assert 'width="30mm" height="20mm"' in io.open(
        out, encoding="utf-8").read()
