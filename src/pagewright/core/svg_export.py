"""True-scale SVG export (Phase 4) with an optional Inkscape flavor.

The root <svg> is sized in millimetres with a matching viewBox, so the file
opens and prints at true physical size (see PLAN.md sec. 5):

  * width/height = content bounding box (across all objects' contours) plus the
    configured margin, multiplied by mm_per_pixel;
  * <g id="photo"> -- optional, the source photo base64-embedded and positioned
    to register with the vector layer; can be downscaled or cropped to the
    bounding box to keep size sane and avoid bleed past the trace;
  * <g id="trace"> -- one compound <path> per object (M..Z outer + M..Z per
    hole) with fill-rule="evenodd" so holes render as holes.

Two flavors: plain (default; any browser opens it) and inkscape (named layers +
mm namedview). build_content() returns the inner fragment in master mm
coordinates and is reused by single-file export and by tiled printing.
"""

import base64
import math

from . import geometry as geo

_INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
_SODIPODI_NS = "http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd"
_XLINK_NS = "http://www.w3.org/1999/xlink"


class ExportError(Exception):
    pass


def _num(value):
    """Compact number formatting: 3 decimals, trailing zeros stripped."""
    s = "%.3f" % (value,)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def content_bbox_px(project):
    """Union bounding box (pixels) of every contour vertex across all objects.

    Raises ExportError if there is nothing to export.
    """
    points = []
    for obj in project.objects:
        for contour in obj.contours:
            points.extend(contour.points)
    if not points:
        raise ExportError("no traced contours to export")
    return geo.bbox_of_points(points)


def _path_d(contour, ox, oy, mpp):
    """One subpath string 'M x y L x y ... Z' in mm, or '' if degenerate."""
    pts = contour.points
    if len(pts) < 3:
        return ""
    parts = []
    for i, (x, y) in enumerate(pts):
        mx = (x - ox) * mpp
        my = (y - oy) * mpp
        cmd = "M" if i == 0 else "L"
        parts.append("%s %s %s" % (cmd, _num(mx), _num(my)))
    parts.append("Z")
    return " ".join(parts)


def _object_path(obj, ox, oy, mpp, filled):
    """A single compound <path> for one object (outer + holes), or '' if empty."""
    ordered = ([c for c in obj.contours if c.role != "hole"]
               + [c for c in obj.contours if c.role == "hole"])
    subpaths = [d for d in (_path_d(c, ox, oy, mpp) for c in ordered) if d]
    if not subpaths:
        return ""
    d = " ".join(subpaths)
    style = obj.style
    fill = style.fill if filled and style.fill != "none" else (
        "#cccccc" if filled else "none")
    return (
        '    <path d="%s" fill="%s" fill-rule="evenodd" '
        'stroke="%s" stroke-width="%s" stroke-linejoin="round" />'
        % (d, fill, style.stroke, _num(style.stroke_width_mm)))


def _photo_image_tag(img, off_x, off_y, w_px, h_px, ox, oy, mpp,
                     downscale_max):
    """Build the <image> element for a (possibly cropped) raster.

    `img` is the BGR array to embed; its top-left corresponds to source-image
    pixel (off_x, off_y) and it is `w_px` x `h_px` source pixels (before any
    downscaling). It is placed in master mm space relative to origin (ox, oy).
    """
    import cv2  # lazy: only needed when embedding the photo

    if downscale_max:
        longest = max(w_px, h_px)
        if longest > downscale_max:
            scale = float(downscale_max) / float(longest)
            new_w = max(1, int(round(w_px * scale)))
            new_h = max(1, int(round(h_px * scale)))
            img = cv2.resize(img, (new_w, new_h),
                             interpolation=cv2.INTER_AREA)

    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ExportError("failed to encode embedded photo")
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    x_mm = (off_x - ox) * mpp
    y_mm = (off_y - oy) * mpp
    w_mm = w_px * mpp
    h_mm = h_px * mpp
    href = "data:image/png;base64," + b64
    return (
        '    <image x="%s" y="%s" width="%s" height="%s" '
        'preserveAspectRatio="none" xlink:href="%s" href="%s" />\n'
        % (_num(x_mm), _num(y_mm), _num(w_mm), _num(h_mm), href, href))


def build_content(project, image_bgr=None, embed_photo=True,
                  downscale_max=None, filled=False, as_layers=False,
                  annotations=None,
                  mm_per_pixel=None, crop_photo=False, region_px=None,
                  allow_image_bbox=False, return_geometry=False):
    """Build the inner photo+trace fragment and return (content, w_mm, h_mm).

    Coordinates use master mm space with origin (0, 0) at the top-left of the
    margin box. `as_layers` adds Inkscape layer attributes to the groups.
    `annotations` is an optional dict of on-screen overlays to export on
    their own layer: "measurements" [[x0, y0, x1, y1] image px, ...],
    "roi" [x, y, w, h] image px (the Select Area), and "grid_mm"
    (xs, ys) master-mm tile-grid line positions.

    `mm_per_pixel` overrides the project's calibration (used by tiling to apply
    a scale factor or an uncalibrated default). `crop_photo` embeds only the
    part of the photo inside the content bounding box (so it doesn't bleed past
    the trace in tiled prints). Raises ExportError if uncalibrated without an
    override, or if there are no contours.
    """
    mpp = mm_per_pixel
    if mpp is None:
        calib = project.calibration
        if not calib.is_calibrated:
            raise ExportError(
                "calibrate the scale before exporting (mm/px unknown)")
        mpp = calib.mm_per_pixel

    if region_px is not None:
        # Explicit content region (e.g. the Select Area rectangle): tile
        # exactly this part of the image. The photo is cropped to it so
        # tiles don't bleed surrounding image into margins/overlap.
        x0, y0, x1, y1 = region_px
        bbox = geo.bbox_of_points([(float(x0), float(y0)),
                                   (float(x1), float(y1))])
        crop_photo = True
    else:
        try:
            bbox = content_bbox_px(project)
        except ExportError:
            # No traces: fall back to the WHOLE IMAGE as the content
            # (image-only export/tiling - e.g. printing a flattened page
            # at scale). allow_image_bbox permits this for callers that
            # embed the photo themselves (per-tile crops in tiling).
            usable = (project.pixel_width and project.pixel_height
                      and (allow_image_bbox
                           or (embed_photo and image_bgr is not None)))
            if not usable:
                raise
            bbox = geo.bbox_of_points(
                [(0.0, 0.0),
                 (float(project.pixel_width),
                  float(project.pixel_height))])
    margin_px = project.margin_mm / mpp
    ox = bbox.min_x - margin_px
    oy = bbox.min_y - margin_px
    w_mm = (bbox.width + 2.0 * margin_px) * mpp
    h_mm = (bbox.height + 2.0 * margin_px) * mpp

    if as_layers:
        photo_attrs = (' inkscape:groupmode="layer" inkscape:label="Photo"'
                       ' sodipodi:insensitive="true"')
        trace_attrs = (' inkscape:groupmode="layer" inkscape:label="Trace"')
        anno_attrs = (' inkscape:groupmode="layer"'
                      ' inkscape:label="Annotations"')
        meas_attrs = (' inkscape:groupmode="layer"'
                      ' inkscape:label="Measurements"')
    else:
        photo_attrs = ""
        trace_attrs = ""
        anno_attrs = ""
        meas_attrs = ""

    out = []
    if embed_photo:
        if image_bgr is None:
            raise ExportError("embed_photo requested but no image was provided")
        pw, ph = project.pixel_width, project.pixel_height
        if crop_photo:
            # Embed only the bounding-box region so the photo doesn't extend
            # past the trace into page whitespace when tiled.
            cx0 = max(0, int(math.floor(bbox.min_x)))
            cy0 = max(0, int(math.floor(bbox.min_y)))
            cx1 = min(pw, int(math.ceil(bbox.max_x)))
            cy1 = min(ph, int(math.ceil(bbox.max_y)))
            if cx1 > cx0 and cy1 > cy0:
                sub = image_bgr[cy0:cy1, cx0:cx1]
                out.append('  <g id="photo"%s>\n' % photo_attrs)
                out.append(_photo_image_tag(sub, cx0, cy0, cx1 - cx0,
                                            cy1 - cy0, ox, oy, mpp,
                                            downscale_max))
                out.append('  </g>\n')
        else:
            out.append('  <g id="photo"%s>\n' % photo_attrs)
            out.append(_photo_image_tag(image_bgr, 0, 0, pw, ph,
                                        ox, oy, mpp, downscale_max))
            out.append('  </g>\n')

    out.append('  <g id="trace"%s>\n' % trace_attrs)
    for obj in project.objects:
        path = _object_path(obj, ox, oy, mpp, filled)
        if path:
            out.append(path + "\n")
    out.append('  </g>\n')
    meas = _measurements_group(project, annotations, ox, oy, mpp,
                               meas_attrs)
    if meas:
        out.append(meas)
    anno = _annotations_group(project, annotations, ox, oy, mpp,
                              anno_attrs)
    if anno:
        out.append(anno)
    if return_geometry:
        # ox/oy: image-px position of the content origin; with mpp they
        # map master mm <-> image px. bx*/by*: the content bounding box
        # in image px (photo crops are clamped to it so the embedded
        # image never extends past the traced/selected content).
        return "".join(out), w_mm, h_mm, {
            "ox": ox, "oy": oy, "mpp": mpp,
            "bx0": bbox.min_x, "by0": bbox.min_y,
            "bx1": bbox.max_x, "by1": bbox.max_y}
    return "".join(out), w_mm, h_mm


def _measurements_group(project, annotations, ox, oy, mpp, attrs):
    """Measurement rulers as their OWN SVG group/layer (teal, labelled
    in the project's display unit).

    Separate from _annotations_group so a consumer can toggle rulers
    independently of the Select Area and tile grid - in Inkscape they
    are two layers, not one. Empty -> no group."""
    if not annotations:
        return ""
    from . import calibration as _calib
    unit = project.calibration.display_unit or "mm"

    def M(x, y):        # image px -> master mm
        return (x - ox) * mpp, (y - oy) * mpp

    body = []
    for q in annotations.get("measurements") or []:
        (x0, y0), (x1, y1) = M(q[0], q[1]), M(q[2], q[3])
        length_mm = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        body.append(
            '    <line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#00d2d2" '
            'stroke-width="0.4" />\n'
            % (_num(x0), _num(y0), _num(x1), _num(y1)))
        body.append(
            '    <text x="%s" y="%s" font-family="sans-serif" '
            'font-size="4" fill="#00d2d2">%s</text>\n'
            % (_num((x0 + x1) / 2.0), _num((y0 + y1) / 2.0 - 1.0),
               _calib.format_length(length_mm, unit)))
    if not body:
        return ""
    return ('  <g id="measurements"%s>\n' % attrs) + "".join(body) \
        + '  </g>\n'


def _annotations_group(project, annotations, ox, oy, mpp, attrs):
    """On-screen overlays as their own SVG group/layer: the Select Area
    (dashed green) and the tile grid (dashed magenta). Rulers live in
    their own layer (see _measurements_group). Empty -> no group."""
    if not annotations:
        return ""

    def M(x, y):        # image px -> master mm
        return (x - ox) * mpp, (y - oy) * mpp

    body = []
    roi = annotations.get("roi")
    if roi:
        (rx, ry), (rw, rh) = M(roi[0], roi[1]), (roi[2] * mpp, roi[3] * mpp)
        body.append(
            '    <rect x="%s" y="%s" width="%s" height="%s" fill="none" '
            'stroke="#22cc66" stroke-width="0.4" '
            'stroke-dasharray="3,2" />\n'
            % (_num(rx), _num(ry), _num(rw), _num(rh)))
    grid = annotations.get("grid_mm")
    if grid:
        xs, ys = grid
        x_lo, x_hi = min(xs), max(xs)
        y_lo, y_hi = min(ys), max(ys)
        for x in xs:
            body.append(
                '    <line x1="%s" y1="%s" x2="%s" y2="%s" '
                'stroke="#ff00ff" stroke-width="0.3" '
                'stroke-dasharray="2,2" />\n'
                % (_num(x), _num(y_lo), _num(x), _num(y_hi)))
        for y in ys:
            body.append(
                '    <line x1="%s" y1="%s" x2="%s" y2="%s" '
                'stroke="#ff00ff" stroke-width="0.3" '
                'stroke-dasharray="2,2" />\n'
                % (_num(x_lo), _num(y), _num(x_hi), _num(y)))
    if not body:
        return ""
    return ('  <g id="annotations"%s>\n' % attrs) + "".join(body) \
        + '  </g>\n'


def build_svg(project, image_bgr=None, embed_photo=True,
              downscale_max=None, filled=False, inkscape=False,
              annotations=None,
              crop_photo=False, region_px=None):
    """Build and return the full SVG document text for `project`.

    inkscape=True emits the Inkscape flavor (named layers + namedview).
    `region_px` (x0, y0, x1, y1) limits the document to that part of
    the image, with the photo cropped to it; see build_content.
    """
    content, w_mm, h_mm = build_content(
        project, image_bgr=image_bgr, embed_photo=embed_photo,
        downscale_max=downscale_max, filled=filled, as_layers=inkscape,
        annotations=annotations,
        crop_photo=crop_photo, region_px=region_px)

    out = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>\n')
    if inkscape:
        out.append(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="%s" xmlns:inkscape="%s" xmlns:sodipodi="%s" '
            'width="%smm" height="%smm" viewBox="0 0 %s %s">\n'
            % (_XLINK_NS, _INKSCAPE_NS, _SODIPODI_NS,
               _num(w_mm), _num(h_mm), _num(w_mm), _num(h_mm)))
        out.append(
            '  <sodipodi:namedview inkscape:document-units="mm" units="mm" '
            'showgrid="false" />\n')
    else:
        out.append(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="%s" '
            'width="%smm" height="%smm" viewBox="0 0 %s %s">\n'
            % (_XLINK_NS, _num(w_mm), _num(h_mm), _num(w_mm), _num(h_mm)))

    out.append(content)
    out.append('</svg>\n')
    return "".join(out)
