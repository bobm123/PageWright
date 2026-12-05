"""Straighten a page: rotate it by a small angle.

A flatbed scan needs no flattening, but the sheet rarely lies square
on the glass, and a degree of skew is enough to spoil a join
(core/stitch.py can turn page B to meet page A, but nothing turns
page A).

The angle is given, or read off a line that should be level or
upright: the frame of a drawing, a datum line, the edge of the sheet.
It is never searched for. A plan is full of long lines that are NOT
square to the sheet (a tapered wing, a swept spar), so "the commonest
long line" is not the page's skew.

Conventions are those of core/stitch.py: points are FILE pixels with
pixel centres on integers, and an angle is positive CLOCKWISE on
screen (y down), the sense of Qt's `setRotation`.

The canvas grows to hold the whole turned page, filled with white, so
nothing is cut off. Scale is not changed.
"""

import math

import cv2
import numpy as np


def levelling_angle(p1, p2):
    """The rotation, in degrees clockwise, that brings the line through
    `p1` and `p2` to horizontal or vertical, whichever is nearer.

    Always in [-45, 45). Raises ValueError if the points coincide."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if dx == 0 and dy == 0:
        raise ValueError("the two points are the same")
    tilt = math.degrees(math.atan2(dy, dx))      # clockwise from +x
    return -((tilt + 45.0) % 90.0 - 45.0)


def matrix(size, angle_deg):
    """(2x3 matrix from file pixels to output pixels, output (w, h))
    for a page of `size` (w, h) turned `angle_deg` clockwise about its
    centre, on a canvas grown to hold all of it."""
    w, h = size
    t = math.radians(angle_deg)
    c, s = math.cos(t), math.sin(t)
    out_w = int(math.ceil(w * abs(c) + h * abs(s) - 1e-9))
    out_h = int(math.ceil(w * abs(s) + h * abs(c) - 1e-9))
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    ox, oy = (out_w - 1) / 2.0, (out_h - 1) / 2.0
    m = np.array([[c, -s, ox - c * cx + s * cy],
                  [s, c, oy - s * cx - c * cy]], dtype=np.float64)
    return m, (out_w, out_h)


def straighten(img, angle_deg):
    """`img` turned `angle_deg` clockwise. Returns (image, the 2x3
    matrix from the original's pixels to the result's)."""
    m, size = matrix((img.shape[1], img.shape[0]), angle_deg)
    if angle_deg == 0:
        return img.copy(), m
    white = (255,) * (img.shape[2] if img.ndim == 3 else 1)
    out = cv2.warpAffine(img, m, size, flags=cv2.INTER_CUBIC,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=white)
    return out, m
