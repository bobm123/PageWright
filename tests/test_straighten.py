"""core/straighten.py: turn a page by a small angle."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

from pagewright.core import jobs                 # noqa: E402
from pagewright.core import straighten as sg     # noqa: E402


def _tilted_page(tilt_deg, size=(400, 300)):
    """A white page with one long black line, `tilt_deg` clockwise of
    level. Returns (image, the line's two ends)."""
    w, h = size
    img = np.full((h, w, 3), 255, np.uint8)
    t = np.radians(tilt_deg)
    # 1/16 px ends (shift=4): whole pixels would round the tilt away
    p1 = (50.0, 150.0)
    p2 = (50.0 + 300 * np.cos(t), 150.0 + 300 * np.sin(t))
    cv2.line(img, (int(round(p1[0] * 16)), int(round(p1[1] * 16))),
             (int(round(p2[0] * 16)), int(round(p2[1] * 16))), (0, 0, 0),
             3, cv2.LINE_AA, 4)
    return img, (p1, p2)


def _ink_tilt(img):
    """The tilt, clockwise positive, of the ink's long axis."""
    ys, xs = np.nonzero(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 128)
    vx, vy, _x, _y = cv2.fitLine(
        np.column_stack([xs, ys]).astype(np.float32), cv2.DIST_L2, 0,
        0.01, 0.01).ravel()
    return float(np.degrees(np.arctan2(vy, vx)) + 90) % 180 - 90


def test_a_line_dropping_to_the_right_wants_a_counter_clockwise_turn():
    # y is down, so +y at the right end is a clockwise tilt
    assert sg.levelling_angle((0, 0), (100, 2)) == pytest.approx(
        -np.degrees(np.arctan2(2, 100)))
    assert sg.levelling_angle((0, 0), (100, -2)) > 0


def test_a_near_vertical_line_is_made_upright_not_level():
    a = sg.levelling_angle((10, 0), (12, 100))       # leans 1.15 deg
    assert a == pytest.approx(np.degrees(np.arctan2(2, 100)))
    # the order of the two clicks does not matter
    assert sg.levelling_angle((12, 100), (10, 0)) == pytest.approx(a)


def test_coincident_points_are_refused():
    with pytest.raises(ValueError):
        sg.levelling_angle((5, 5), (5, 5))


def test_levelling_a_tilted_line_makes_it_level():
    img, (p1, p2) = _tilted_page(0.9)
    assert _ink_tilt(img) == pytest.approx(0.9, abs=0.05)
    out, _m = sg.straighten(img, sg.levelling_angle(p1, p2))
    assert _ink_tilt(out) == pytest.approx(0.0, abs=0.05)


def test_the_matrix_says_where_a_pixel_went():
    img = np.full((60, 80, 3), 255, np.uint8)
    img[20, 30] = 0
    out, m = sg.straighten(img, 90.0)                # exact at 90
    assert out.shape[:2] == (80, 60)
    x, y = m @ np.array([30.0, 20.0, 1.0])
    assert tuple(out[int(round(y)), int(round(x))]) == (0, 0, 0)
    # clockwise: the top-left corner goes to the top-right
    assert tuple(np.round(m @ np.array([0.0, 0.0, 1.0]))) == (59.0, 0.0)


def test_the_canvas_grows_so_nothing_is_cut_off():
    img = np.zeros((100, 200, 3), np.uint8)          # ink to every edge
    out, m = sg.straighten(img, 5.0)
    assert out.shape[1] > 200 and out.shape[0] > 100
    for corner in ((0, 0), (199, 0), (0, 99), (199, 99)):
        x, y = m @ np.array([corner[0], corner[1], 1.0])
        assert -0.5 <= x <= out.shape[1] - 0.5
        assert -0.5 <= y <= out.shape[0] - 0.5
    assert tuple(out[0, 0]) == (255, 255, 255)       # new corners white


def test_zero_degrees_changes_nothing():
    img, _ = _tilted_page(3.0)
    out, _m = sg.straighten(img, 0.0)
    assert np.array_equal(out, img)


def test_grey_pages_stay_grey():
    grey = np.full((50, 70), 255, np.uint8)
    out, _m = sg.straighten(grey, 2.0)
    assert out.ndim == 2 and out[0, 0] == 255


def test_the_job_writes_a_levelled_copy(tmp_path):
    img, (p1, p2) = _tilted_page(-1.3)
    src, dst = str(tmp_path / "scan.png"), str(tmp_path / "out.png")
    cv2.imwrite(src, img)
    r = jobs.straighten(src, dst, line=(p1, p2))
    assert r.angle_deg == pytest.approx(1.3)
    out = cv2.imread(dst)
    assert (out.shape[1], out.shape[0]) == r.size
    assert _ink_tilt(out) == pytest.approx(0.0, abs=0.05)


def test_the_job_refuses_bad_requests(tmp_path):
    img, line = _tilted_page(1.0)
    src = str(tmp_path / "scan.png")
    cv2.imwrite(src, img)
    with pytest.raises(jobs.JobError, match="overwrite"):
        jobs.straighten(src, src, angle_deg=1.0)
    with pytest.raises(jobs.JobError, match="not both"):
        jobs.straighten(src, str(tmp_path / "o.png"))
    with pytest.raises(jobs.JobError, match="not both"):
        jobs.straighten(src, str(tmp_path / "o.png"), angle_deg=1.0,
                        line=line)
    with pytest.raises(jobs.JobError, match="must be an image"):
        jobs.straighten(src, str(tmp_path / "o.txt"), angle_deg=1.0)
    with pytest.raises(jobs.JobError, match="not found"):
        jobs.straighten(str(tmp_path / "nope.png"),
                        str(tmp_path / "o.png"), angle_deg=1.0)
