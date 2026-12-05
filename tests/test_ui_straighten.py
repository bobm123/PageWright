"""Tools > Straighten Page (ui/straighten_dialog.py), offscreen."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

pytest.importorskip("PySide6")
np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _page(tmp_path):
    """200 x 120 with a bar from (20, 60) to (180, 64): 1.43 deg
    clockwise of level."""
    img = np.full((120, 200, 3), 255, np.uint8)
    cv2.line(img, (20, 60), (180, 64), (0, 0, 0), 2, cv2.LINE_AA)
    fp = str(tmp_path / "scan.png")
    cv2.imwrite(fp, img)
    return fp


def _dialog(tmp_path):
    _app()
    from pagewright.ui.straighten_dialog import StraightenDialog
    return StraightenDialog(None, path=_page(tmp_path))


TILT = float(np.degrees(np.arctan2(4, 160)))


def test_keys_turn_the_page(tmp_path):
    from PySide6.QtCore import Qt
    d = _dialog(tmp_path)
    assert d.key(Qt.Key_BracketRight, Qt.NoModifier)
    assert d.key(Qt.Key_BracketLeft, Qt.ShiftModifier)
    assert not d.key(Qt.Key_A, Qt.NoModifier)
    assert d.angle() == pytest.approx(0.05 - 0.5)
    assert d._item.rotation() == pytest.approx(d.angle())


def test_two_clicks_on_a_line_level_it(tmp_path):
    d = _dialog(tmp_path)
    d.arm_pick()
    d.pick(d._item.mapToScene(20.0, 60.0))
    assert d.picking()
    d.pick(d._item.mapToScene(180.0, 64.0))
    assert not d.picking()
    assert d.angle() == pytest.approx(-TILT, abs=1e-3)   # counter-clockwise


def test_levelling_again_after_a_turn_gives_the_same_answer(tmp_path):
    """The clicks are read in the page's own pixels, so a page that has
    already been turned is not turned twice."""
    d = _dialog(tmp_path)
    d.set_angle(7.0)
    d.arm_pick()
    d.pick(d._item.mapToScene(20.0, 60.0))
    d.pick(d._item.mapToScene(180.0, 64.0))
    assert d.angle() == pytest.approx(-TILT, abs=1e-3)


def test_the_same_point_twice_is_refused(tmp_path):
    d = _dialog(tmp_path)
    d.arm_pick()
    pt = d._item.mapToScene(20.0, 60.0)
    d.pick(pt)
    d.pick(pt)
    assert d.picking() and d.angle() == 0.0


def test_save_writes_what_the_cli_would(tmp_path):
    from pagewright import cli
    d = _dialog(tmp_path)
    d.set_angle(-1.4)
    out = str(tmp_path / "gui.png")
    result = d.save_to(out)
    assert result.angle_deg == pytest.approx(-1.4)
    cli_out = str(tmp_path / "cli.png")
    assert cli.run(["straighten", d._path, "--angle", "-1.4", "-o",
                    cli_out, "-q"]) == cli.EXIT_OK
    assert np.array_equal(cv2.imread(out), cv2.imread(cli_out))


def test_the_view_turns_the_way_the_saved_image_does(tmp_path):
    """Qt's setRotation and core/straighten must agree on the sense: a
    point right of centre goes DOWN under a positive angle in both."""
    from pagewright.core import straighten as sg
    d = _dialog(tmp_path)
    d.set_angle(10.0)
    before = d._item.mapToScene(100.0, 60.0)          # the centre
    after = d._item.mapToScene(190.0, 60.0)
    assert after.y() > before.y()
    m, _size = sg.matrix((200, 120), 10.0)
    assert (m @ np.array([190.0, 60.0, 1.0]))[1] > \
        (m @ np.array([100.0, 60.0, 1.0]))[1]


def test_the_main_window_offers_straighten_page(tmp_path, monkeypatch):
    _app()
    from pagewright.ui.main_window import MainWindow
    from pagewright.ui import straighten_dialog
    seen = {}

    def fake_exec(self):
        seen["path"] = self._path
        return 0
    monkeypatch.setattr(straighten_dialog.StraightenDialog, "exec",
                        fake_exec)
    w = MainWindow()
    titles = [a.text() for m in w.menuBar().actions() if m.menu()
              for a in m.menu().actions()]
    assert "Strai&ghten Page…" in titles
    w.straighten_page()
    assert seen == {"path": None}        # no image open, nothing offered
