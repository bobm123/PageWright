"""Image loading and basic metadata.

Uses OpenCV (cv2) so the same calls port directly to the C++ API.
"""

import os
import struct
import zlib

import cv2

# Densities that mean "nobody set this": the JFIF and screen defaults.
# A phone photo says 72 and a screenshot says 96, and neither is a
# statement about paper.
PLACEHOLDER_DPI = (72.0, 96.0)


class LoadedImage:
    """An image loaded from disk together with its pixel dimensions.

    `data` is a BGR `numpy.ndarray` (OpenCV's native order). `dpi` is
    what the file's header says, or None. A scanner writes the truth
    there, so `mm_per_pixel` offers it as the page's scale; a
    calibration made by hand still outranks it.
    """

    def __init__(self, path, data, dpi=None):
        self.path = path
        self.data = data
        self.dpi = dpi

    @property
    def pixel_width(self):
        return int(self.data.shape[1])

    @property
    def pixel_height(self):
        return int(self.data.shape[0])

    @property
    def mm_per_pixel(self):
        """The scale the file's DPI gives, or None if it carries none
        or only a placeholder (72, 96)."""
        return mm_per_px_from_dpi(self.dpi)

    def __repr__(self):
        return "LoadedImage(%r, %dx%d)" % (
            os.path.basename(self.path), self.pixel_width, self.pixel_height)


def load_image(path):
    """Load an image from `path`. Raises IOError if it cannot be read."""
    # IMREAD_COLOR drops any alpha channel and gives a consistent 3-channel BGR
    # image, which is what the segmentation engines expect downstream.
    data = cv2.imread(path, cv2.IMREAD_COLOR)
    if data is None:
        raise IOError("could not read image: %s" % (path,))
    return LoadedImage(path=path, data=data, dpi=read_dpi(path))


def mm_per_px_from_dpi(dpi):
    """mm per pixel for a header DPI, or None when there is none or it
    is a placeholder."""
    if not dpi or dpi <= 0:
        return None
    if any(abs(dpi - d) < 0.5 for d in PLACEHOLDER_DPI):
        return None
    return 25.4 / float(dpi)


def read_dpi(path):
    """The DPI a PNG (pHYs) or JPEG (JFIF) header declares, or None.

    None too for any other format, an unreadable file, a density given
    only as an aspect ratio, or one that differs between the axes."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except (IOError, OSError):
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return _png_dpi(head)
    if head[:2] == b"\xff\xd8":
        return _jfif_dpi(head)
    return None


def _png_dpi(head):
    pos = 8
    while pos + 8 <= len(head):
        length, kind = struct.unpack(">I4s", head[pos:pos + 8])
        if kind == b"pHYs" and length == 9 and pos + 17 <= len(head):
            x, y, unit = struct.unpack(">IIB", head[pos + 8:pos + 17])
            if unit != 1 or x != y or not x:
                return None
            return x * 0.0254               # pixels per metre
        if kind in (b"IDAT", b"IEND"):
            return None
        pos += 12 + length
    return None


def _jfif_dpi(head):
    if head[2:4] != b"\xff\xe0" or head[6:11] != b"JFIF\0":
        return None
    unit, x, y = struct.unpack(">BHH", head[13:18])
    if x != y or not x:
        return None
    if unit == 1:
        return float(x)
    if unit == 2:
        return x * 2.54                     # pixels per cm
    return None


def write_image(path, img, mm_per_px=None):
    """Write `img` to `path`, format by extension. Raises IOError.

    A PNG is given its scale as a pHYs chunk when `mm_per_px` is
    known, so the page still knows its size when it is opened again.
    Other formats are written without one."""
    ext = os.path.splitext(path)[1].lower()
    ok, buf = cv2.imencode(ext or ".png", img)
    if not ok:
        raise IOError("the image encoder refused %s" % (path,))
    data = buf.tobytes()
    if ext == ".png" and mm_per_px and mm_per_px > 0:
        ppm = int(round(1000.0 / mm_per_px))
        body = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
        chunk = (struct.pack(">I", 9) + body
                 + struct.pack(">I", zlib.crc32(body) & 0xffffffff))
        data = data[:33] + chunk + data[33:]     # after IHDR
    with open(path, "wb") as f:
        f.write(data)
