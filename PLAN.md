# PageWright — Project Plan

A desktop GUI tool for tracing the outlines of objects in photographs and exporting
**true-scale SVG** files, with ruler-based calibration and tiled large-format printing.

> **Project location:** `D:\Projects\ClaudeSessions\PageWright`
> **Python package:** `pagewright`
> **Origin:** began as `TraceImage`; copied and rebranded into this repo
> on 2026-07-22 to serve as the unified studio shell (see section 13).
> **Status (2026-12-06):** Phases 0-7 complete (carried over from
> TraceImage); studio hub (Trace / Flatten / Scale / OCR, multi-page
> jobs, PDF import) and the headless CLI (section 16.1, eleven
> subcommands) are built. Current work is the plan-to-parts pipeline
> (sections 16.6 onward): notches, nesting, edge tracing, hints,
> cross-checks, arcs, and PlaneCraft placement. Page stitching is
> built (section 16.49), and page straightening (16.50); a page's
> scale now travels with it (16.51). Export SVG can be limited to
> the Select Area (16.52). 779 tests pass.

---

## 1. Goal

Given a photograph of a roughly flat object (optionally pre-corrected by the sibling
`dewarp` app), let the user:

1. Calibrate real-world scale by measuring a known feature (e.g. a ruler) in the image.
2. Trace one or more object outlines, starting from a click-inside / click-outside
   automatic guess and refining by hand.
3. Export a vector SVG sized to the object's *real* dimensions (in millimetres), with
   the source photo optionally embedded as a background layer.
4. Print that SVG at **1:1 scale** across multiple standard printer pages, with
   registration marks so the tiles can be assembled accurately.

---

## 2. Technology choices and rationale

A future port to C or C++ is anticipated, so every major dependency is a C/C++ library
accessed through a thin Python binding. The Python code should translate with little
more than syntax changes.

| Concern | Library | Why it ports cleanly |
|---|---|---|
| Image processing | **OpenCV** (`cv2`) | C++ library; Python calls map ~1:1 onto the C++ API. |
| GUI | **Qt** via **PySide6** | Qt is C++; PySide6 mirrors the C++ API. LGPL license. |
| Numerics | **NumPy** | Pixel data interops with `cv::Mat`; keep idioms simple for porting. |

**Deliberately avoided in core logic:** scikit-image, Pillow-specific tricks, and clever
NumPy broadcasting — these are Python-only and would not survive a port. Geometry, SVG
generation, and tiling are plain arithmetic and port trivially.

---

## 3. Interactive segmentation approach

The source image is assumed fairly high-contrast, but glare and shadow may degrade parts
of the boundary, so the workflow is automatic-first, manual-always-available:

1. User paints/clicks **foreground (inside)** and **background (outside)** seeds.
2. Seeds initialise a GrabCut mask (`GC_FGD` / `GC_BGD` / probable variants for the rest).
3. **GrabCut** runs and returns a binary mask. (Watershed is kept as an alternate engine.)
4. `findContours` with `RETR_CCOMP` extracts the outer boundary **and interior holes**
   (hierarchy preserved).
5. `approxPolyDP` (Douglas–Peucker) simplifies each contour to an editable polygon.
6. User refines: add/move/delete vertices, add more seeds and re-run on problem areas,
   and (later feature) fit smooth Bézier curves.

This is exactly what handles "a wall with windows" or letters like **O, P, B** — an outer
loop plus one or more interior loops — and "two paths next to each other" as multiple
disjoint contours under one object.

---

## 4. Data model

All geometry is stored in **pixel coordinates** (the source of truth, matching the photo)
and converted to millimetres only at export time.

```
Project
  source_image: path, pixel_width, pixel_height, (optional DPI)
  calibration: mm_per_pixel, display_unit (mm | cm | in)
  margin_mm: float
  objects: [TracedObject]

TracedObject
  name / label
  contours: [Contour]          # 1 outer + 0..n holes, or several disjoint loops
  style: stroke / fill settings

Contour
  points: [(x_px, y_px)]       # ordered
  closed: bool
  role: outer | hole
  representation: polyline | bezier
  bezier_handles: optional, per-point
```

Coordinate convention: origin top-left, **y increases downward** — consistent across the
photo, Qt's scene, and SVG, so no axis flipping is needed.

---

## 5. SVG output specification

- Root `<svg>` with `width="{W}mm"`, `height="{H}mm"`, and a `viewBox` whose numbers equal
  the millimetre extents, so the file opens and prints at true physical size.
- `W`, `H` = object bounding box (across all contours) **plus the configured margin**,
  multiplied by `mm_per_pixel`.
- **Background layer** `<g id="photo">` — the source photo base64-embedded in an `<image>`,
  positioned and scaled to register with the vector layer. Toggling the layer's visibility
  (or omitting the group) gives the "with / without photo" option. An option to downscale
  the embedded copy keeps file size reasonable.
- **Vector layer** `<g id="trace">` — one `<path>` per object using compound subpaths
  (`M … Z` for the outer loop, `M … Z` per hole) with `fill-rule="evenodd"` so holes
  render as holes. Default style: stroked outline, no fill; filled mode available.

---

## 6. Calibration

- User clicks two points on a known feature; the pixel distance `d_px` is measured.
- User enters the real distance and unit; it is normalised to mm.
- `mm_per_pixel = d_real_mm / d_px`.
- The current scale and the resulting real image size are shown; re-calibration is allowed.
- Unit conversions for display: cm = mm / 10, in = mm / 25.4. Internal math stays in mm.

The single-scale model assumes a flat subject shot straight-on. Perspective/lens
correction is delegated to the upstream `dewarp` app and intentionally **not** duplicated.

---

## 7. Tiled printing specification

Inputs: master SVG real size (W×H mm), page size (Letter 215.9×279.4 mm or A4 210×297 mm),
orientation (portrait/landscape), printable margin, and overlap.

1. Printable area per page = page size − printer margins.
2. Tile step = printable area − overlap.
3. Tile counts = `ceil((dimension − overlap) / step)` in each axis.
4. For each tile, emit a page-sized SVG containing the correct slice of the master content,
   plus:
   - a **rectangle** outlining this tile's live (non-overlap) area;
   - a **page number / grid label** (e.g. `R2-C3`);
   - **diamond registration marks** placed along each edge *within the overlap band*, at
     positions fixed in master coordinates so adjacent tiles' diamonds coincide when the
     sheets are overlapped;
   - the photo background included or omitted per the toggle.
5. Output: one SVG per tile (`tile_r1_c1.svg`, …); the OS / printer driver handles printing.

> Note: true 1:1 output depends on printing with "fit to page" / auto-scaling **off**.
> The registration diamonds double as a scale check — if they don't line up at the stated
> overlap, scaling was applied somewhere.

---

## 8. Module / file layout

```
PageWright/
  README.md
  PLAN.md
  requirements.txt
  src/pagewright/
    __init__.py
    main.py              # entry point, launches the Qt app
    model.py             # Project / TracedObject / Contour
    core/
      image_io.py        # load image, pixel dims, DPI
      calibration.py     # two-point scale, unit conversion
      segmentation.py    # GrabCut / Watershed wrappers, seed mask
      contours.py        # findContours + hierarchy, approxPolyDP, smoothing
      geometry.py        # bounding box, margin, pixel<->mm transforms
      svg_export.py      # SVG builder, embedded photo layer, compound paths
      tiling.py          # page tiling, registration marks, per-tile SVG
    ui/
      main_window.py     # window, toolbars, menus
      canvas.py          # QGraphicsView/Scene: photo + editable overlays
      dialogs.py         # calibration, tiling/print, units, export
  tests/
  samples/
  output/                # generated SVGs (git-ignored)
```

The UI uses `QGraphicsScene`/`QGraphicsView` for smooth zoom/pan over a large photo, with
the photo as a background pixmap item and contours as editable polygon items with
draggable vertex handles.

---

## 9. Milestones

- **Phase 0 — Scaffold:** repo, dependencies, app skeleton that loads a photo with
  zoom/pan.
- **Phase 1 — Calibration:** two-point measurement, unit selection, live scale + real-size
  readout.
- **Phase 2 — Segmentation:** seed marking, GrabCut, contour extraction + simplification,
  editable polygons, refine loop (re-seed, add/move/delete vertices).
- **Phase 3 — Object model:** multiple contours with holes and disjoint pieces; bounding
  box + margin UI.
- **Phase 4 — SVG export:** mm-scaled output, embedded photo layer toggle, compound paths.
- **Phase 5 — Tiled printing:** page size/orientation/overlap, per-tile rectangle, page
  number, registration diamonds, photo on/off.
- **Phase 6 — Polish:** ✅ save/load project (JSON). ✅ command/undo-redo stack
  (`core/undo.py`) covering vertex move/add/delete and object delete; Ctrl+Z/Y
  dispatch by mode (seed strokes while seeding, edit commands otherwise). ✅ marquee
  (rubber-band) multi-vertex selection in Edit Vertices mode with group deletion via
  Delete (one undo step, respecting the per-contour minimum). Remaining: folding
  object-create / Trace-Poly into the undo history (currently those clear the stack).
  (Bézier smoothing deprioritized in favor of the Inkscape export flavor, which lets
  users adjust control points in Inkscape directly.)
- **Phase 7 — Port readiness:** ✅ audited `core/` for Python-only idioms (none found —
  only library bindings need C++ equivalents: NumPy→cv::Mat, json→a JSON lib, base64
  helper, closures→std::function) and sketched the C++/Qt structure. See
  [`PORTING.md`](PORTING.md).

---

## 10. Risks and mitigations

- **GrabCut struggles on glare/shadow** → mitigated by the re-seed loop and full manual
  vertex editing; Watershed available as an alternate engine.
- **Printer auto-scaling breaks 1:1** → mm-based SVG + visible registration diamonds let
  the user detect and correct it.
- **Large embedded photos bloat the SVG** → option to downscale the embedded background
  copy without affecting the vector geometry.
- **NumPy/Python idioms leaking into core logic** → code review against the "ports cleanly"
  rule; keep heavy lifting in OpenCV calls.

---

## 11. Dependencies

```
opencv-python>=4.8
numpy>=1.24
PySide6>=6.6
```

---

## 12. Handoff notes (for the Cowork / Code session)

- Confirm the stack imports before coding:
  `python -c "import cv2, numpy, PySide6"`
- Begin at **Phase 0 → Phase 1**: app skeleton with photo load + zoom/pan, then the
  two-point calibration, since every downstream feature depends on `mm_per_pixel`.
- The sibling `dewarp` app (also under `D:\Projects`) handles perspective/flattening
  upstream; do **not** duplicate that here. If its calibration UI or conventions should be
  reused, open this project in the same context as `dewarp` so its code is visible.

---

## 13. Roadmap: unified capture-to-OCR studio (mirrored from dewarp/CLAUDE.md, 2026-07-13)

Long-term goal (Robert): ONE utility that does what `dewarp`, `BookScan`
(`D:\Projects\ClaudeSessions\BookScan`) and PageWright (this project) do,
plus OCR, with a consistent UI. Target workflow, end to end:

    dewarp a book's pages (flat or curved)
      -> size and scale them (calibration, mm/DPI)
      -> perform OCR and capture patterns (text out, figures traced)

Evidence this is the natural shape: PageWright's own sample projects
(`IMG_*_dewarp.tiproj.json`) already consume dewarp's output - the pipeline
exists today as manual file handoffs between three apps.

What each piece brings:
- **dewarp**: quad + single-page spline dewarp, mm/DPI output sizing,
  input-DPI awareness (tkinter, `lib/` modules)
- **BookScan** `book_dewarp.py`: two-page spread detection (silhouette/
  text/hybrid strategies), text-line model refinement, raster refinement,
  synthetic ground-truth test harness (tkinter)
- **PageWright (formerly TraceImage)**: most mature UI of the three
  (PySide6/Qt), ruler calibration, GrabCut segmentation + editable polygon
  tracing, true-scale SVG export, tiled 1:1 printing, `.tiproj.json`
  project files, undo/redo command stack. This repo IS that codebase,
  copied and rebranded to be the studio shell.
- **NEW**: OCR stage (tesseract via `pytesseract` is the obvious engine;
  BookScan already used tesseract as a quality oracle)

### Decisions already made (Robert, 2026-07-13)

1. **UI toolkit: PageWright is the studio shell.** PageWright began as
   the TraceImage codebase (PySide6/Qt) and was copied + rebranded into
   this repo (2026-07-22) to be the studio. dewarp/BookScan features get
   ported in as pipeline stages; the tk UIs retire gradually.
   **Hard requirement:** keep the Left-Right pane structure (original
   photo left, live dewarped result right) for the dewarp stage once it's
   ported in - that layout is what makes interactive dewarping work in the
   source apps. (Rebranding pass: DONE - TraceImage -> PageWright.)
2. **Project file**: extend `.tiproj.json` (see `model.py` / `Project` in
   section 4 above) to hold the whole pipeline - source photo, page
   outline models, dewarp results, calibration, traces, OCR text - so a
   job is resumable at any stage. This is additive to the existing schema,
   not a breaking change.
3. **Shared core**: dewarp's and BookScan's numeric cores are already
   GUI-free and proven portable (`book_model.py` vendoring worked); unify
   them as one library package this project imports, alongside
   `core/` here - stop maintaining two/three copies of the spline/dewarp
   math.
4. **Webapp story**: PySide6 will not run in a browser; a separate Pyodide
   webapp (currently prototyped from dewarp, `feature/webapp` branch)
   stays a thin front-end over the same shared core - not this Qt app.

### Suggested phasing (each step useful on its own)

- **P1** merge dewarp's `feature/book-spline`; BookScan refactor debts
  that make code sharing clean (`OutlineModel` dataclass, module split)
- **P2** unified core library (spline model, detection strategies, dewarp,
  refinement) consumed by BOTH tk apps + this project
- **P3** dewarp stage inside PageWright (open photo -> page outline ->
  dewarped image becomes the working image for calibration/trace) -
  this is the first phase that actually touches this codebase
- **P4** OCR stage (`pytesseract`): per-page text export, region OCR;
  "capture patterns" = existing trace tools here applied to
  figures/diagrams
- **P5** batch/book mode: many photos -> ordered pages -> searchable PDF
  (page images + OCR text layer)

Book-spline idea for batch mode: when working through an entire book, the
spline curves are likely similar from one page to the next (same binding,
similar opening angle). Seed each new page's outline from the previous
page's model (per side - left and right pages of a spread differ from
each other but recur), then run only the cheap text/silhouette refinement
instead of detection from scratch. Faster, and keeps output geometry
consistent across the book. Possible extension: fit a per-book prior
(average model + small per-page correction) once a few pages are
confirmed.

### What this means for PageWright's own roadmap (sections 9-10 above)

Phases 0-7 above stand as-is and are not blocked by the studio plan -
they're the UI and export machinery the studio will build on. P3 (dewarp
stage inside PageWright) is the first studio phase that lands in this
repo; when it starts, add it here as **Phase 8** and update the Layout
(section 8) and README Status accordingly. Until then, this section is a
pointer, not new work in flight.

Full detail and session-handoff notes for the dewarp/BookScan side of this
plan live in `dewarp/CLAUDE.md` (see "Roadmap: unified capture-to-OCR
studio" and the "Session Handoff" section below it) and
`BookScan/HANDOFF.md`.

---

## 14. UX backlog

- **Trace Poly: complexity / point-count control.** The traced polygon's
  vertex count is set by the `approxPolyDP` tolerance `epsilon_px` in
  `ui/editing_controller.py` (auto-derived from region size). Add a user
  control (Coarse..Fine slider or a target point count) so the smoothness
  vs fidelity trade-off is adjustable per object without re-seeding. See
  the `TODO(ui)` at the `epsilon_px` line.
- **Dewarp stage follow-ups.** The Flatten Page dialog (`ui/dewarp_stage.py`)
  currently writes the flattened image to a temp file and adopts it as the
  working image; offer to save it permanently (and/or keep the original).
  Add the curved-page spline mode (the mode selector reserves a slot) using
  `core.dewarp.PageModel` / `dewarp_page` / `refine_with_text`.
- **Workflow hub (DONE).** Trace / Flatten / OCR are co-equal tools in a
  toolbar switcher over one shared working image, with Print Tiles one
  click away; loading no longer force-enters Flatten. Paste Image
  (Ctrl+V) starts a job from the clipboard. Context menus trimmed per
  window. OCR is the P4 basic version (pytesseract; whole image or the
  Select Area; copy/save text) - follow-ons: language choice, positioned
  text regions, searchable-PDF output (P5).
- **Scale as a first-class tool (PLANNED).** Scaling may be the ONLY
  thing a document needs: load -> calibrate -> set true size -> print or
  save. The pieces exist but are scattered (calibrate in Trace/Flatten,
  scale % in the tiling panel, mm sizes in the Flatten spinners). Add a
  SCALE tool to the hub switcher: the image with the two-point calibrate
  gesture front and center, an editable real-size readout (unit-aware
  Width/Height fields driving one mm/px scalar, so aspect is inherently
  true), an output DPI choice, and direct Print Tiles... / Save Scaled
  Image... buttons. Internally it is a thin stage over the existing
  calibration + tiling/print machinery - no new math.
- **Two-page (book spread) dewarp mode.** DONE: Book - Two Page mode
  uses a full SpreadModel (BookScan port, bitwise-verified): 6 anchors
  incl. spine_top/spine_bot, 4 corner-to-spine edges with draggable
  spine tangent handles; each page dewarps independently and Apply
  offers Left / Right / Both. Outline JSON interchanges with BookScan's
  *_points.json. Possible follow-ons: BookScan's smarter spread
  detection (spine-dip cues) instead of split-at-mid seeding; batch
  book mode (seed each page from the previous outline, roadmap P5).
  The richer two-page core already exists in BookScan
  (`book_dewarp.py` OutlineModel: 6 anchors incl. spine_top/spine_bot +
  4 edges) - the studio plan (section 13, P1/P2) is to unify that with the
  ported single-page `core.dewarp` so PageWright can consume it. Until then
  the V-fold break is the workaround.


---

- Polygon trace color from the context menu: right-click a polygon
  (or the active object) and pick its stroke color. The model already
  stores a per-object Style.stroke, so this is UI only - a color
  submenu or QColorDialog wired to the active TracedObject, refresh
  canvas + SVG export picks it up for free. (Robert, 2026-08-11)

- Themes vs mark colors (noted 2026-09-15): today, opening a project
  that carries custom tile-mark colors silently overrides the current
  session style (Robert approved; Preferences > Reset to default is
  the way back). IF the app ever grows THEMES (light / dark / follow
  system), that silent override starts fighting the theme - so at
  that point, replace it with a small "Load custom color scheme?"
  dialog shown only when opening a project WOULD change the current
  color selections (offer: use the project's colors / keep mine).
  Until themes exist, the silent override is the right simplicity.

## 15. Multi-page jobs (design sketch, not yet built)

Scenarios to support: a directory of book/magazine scan images; a
multi-page PDF with only some pages worth processing; a single large
image (or PDF page) that gets TILED and whose output pages then need
per-page post-processing (some OCR, some tracing).

### Concept: Job = ordered list of Pages

- A **Page** owns: a source reference (image file / PDF file + page
  number + render DPI / clipboard capture / DERIVED from another page,
  e.g. a tile or a flattened result), the working image, and per-page
  state: outline model (page or spread), traces, OCR text, calibration
  (inheritable job-wide since a scan session usually has one scale),
  and status flags (flattened? traced? OCR'd? printed?).
- The current single-image app is the degenerate one-page job; all
  existing tools keep operating on the CURRENT page unchanged.

### Sources

- **Folder of images**: natural-sort file names -> pages.
- **Multi-page PDF**: rasterize via PyMuPDF (fitz) at a chosen DPI;
  a page-picker dialog selects which pages become job pages (covers
  idea #005). PDF vector content is rasterized - this stays an
  image-processing app.
- **Derived pages**: any tool output can be RE-ENQUEUED as a new page
  (the flattened image, each page of a dewarped spread, each print
  tile). That is the 'multiple pages out, post-process some' loop:
  tile a large sheet -> outputs become pages -> OCR page 3, trace
  page 5.

### UI

- A **Pages panel** (dock, thumbnail filmstrip): current page
  highlighted, checkboxes for batch selection, reorder by drag,
  add/remove. Double-click switches the working image; every stage
  (Trace/Flatten/OCR/Print) follows the current page.
- **Batch actions** on the checked pages: apply the current flatten
  outline (seeding each page's outline from the previous page's, the
  book-spline reuse idea from section 13/P5), batch flatten, batch
  OCR, batch export/tiles.

### Persistence

- Extend .tiproj.json (section 13 decision #2 anticipated this):
  top-level pages[] with per-page source ref + state; the current
  single-page schema loads as a one-page job. Jobs are resumable at
  any stage.

### Outputs

- Per-page exports with numbered naming (<job>-p03-flat.png, ...).
- Combined **searchable PDF** (page images + OCR text layer) as the
  book-scan endgame = roadmap P5.

### Phasing (each useful alone)

- **M1** Pages panel + folder-of-images loading + per-page state in the
  project file (single-page tools untouched).
- **M2** PDF import (PyMuPDF) with page picker + render-DPI choice.
- **M3** Derived pages (re-enqueue flatten/spread/tile outputs) +
  batch apply with outline propagation. DONE 2026-08-11 (core/batch.py,
  tiling.tile_crop_rects, Flatten Checked, Add as Pages; outline
  persistence + quad-seed batch + thumbnails deferred).
- **M4** Searchable-PDF output (P5 complete).
- **M5** **Stitch two pages side by side**, rotating either to bring
  them into line. Requested 2026-11-26 from ModelCraft, where the
  Pogo fuselage plan spans magazine pages 16-17 and the two scans
  had to be joined BY HAND before tracing could start. A part traced
  across the seam is one part, and a bad join puts a kink in a
  fuselage side that nothing downstream can distinguish from one the
  draughtsman drew. Brief, with what the hand-stitch reveals about
  the alignment problem: `REQUEST-PageStitching.md`.

---

## 16. CLI tiers and the VectorCraft comparison (2026-10-16)

Two related findings, pinned here so they survive the session.

### 16.1 Tiered plan for command-line coverage

Prompted by ArtCraft exposing every GUI action on the command line.
The obstacle in PageWright was never Qt coupling - `core/` has zero Qt
imports and a full job (SVG import -> tile -> export -> save) runs with
no Qt modules loaded. The obstacle is that MainWindow methods fuse
validate / ask-options / ask-path / compute into one method. Of ~90
MainWindow methods only 10 touch a dialog.

- **Tier 1 - job layer + subcommands. COMPLETE 2026-10-22.**
  `core/jobs.py` (Qt-free by contract, asserted by a test in a clean
  interpreter) plus `cli.py` with all six commands: `info`, `tile`,
  `export-svg`, `import-svg`, `flatten`, `ocr`. `main.py` dispatches
  before importing PySide6. Scale for raster inputs comes from
  `--dpi` / `--mm-per-px` / `--width` / `--height`; SVG and PDF carry
  their own. `flatten` is the one that earns the whole tier: page
  detection needs no human, so a folder of book photographs is
  straightened unattended, seeding each page from the previous one.
  Finishing it turned up a real bug in `core/batch.py` -
  `seed_and_refine` returned `(model, ok)` on success but a bare model
  on failure, so `flatten_with_model` died with "tuple object has no
  attribute edges". That broke the GUI's Flatten Checked too, which
  matches HANDOFF's note that batch flatten was never test-driven.
- **Tier 2 - GUI calls the same job layer. COMPLETE 2026-11-03,**
  scoped down; see sec. 16.5.
- **Tier 3 - full action registry with introspection** (~1 week+).
  NOT RECOMMENDED. Covering all 39 QActions mostly exposes mode
  toggles that are meaningless without a canvas, and it contradicts
  sec. 6's "no plugin registry for four concrete tools, one author".

Qt-only capabilities that cannot go headless: printing (QPrinter) and
preview rasterizing (QSvgRenderer). Genuinely human-only: seed
painting, vertex dragging, two-point calibration, quad corner drags.
The automatic equivalents (`dewarp.detect_page`,
`segmentation.grabcut_mask` over a prepared mask) are batch-usable.

### 16.2 VectorCraft overlap (checked against their docs, 2026-10-16)

VectorCraft (getartcraft.com, storytold/vectorcraft, Rust, alpha,
~65% "ready for real work") covers more of this workflow than
expected, INCLUDING tiled printing.

| Workflow step | VectorCraft | Note |
|---|---|---|
| Place photo | `file.place` | yes |
| 4-point flatten (flat quad) | Free Transform tool, modes `free` / `perspective` / `distort` via `tool.setOption` | yes, by hand |
| Spline flatten (book curl) | nothing equivalent | **ours alone** |
| Calibrate mm/px from a photo | Dimension tool; document units | different model |
| Trace outline | Image Trace, 13 presets, Create Strokes | auto, not seeded |
| Edit vertices | Pen / Direct Selection, real Beziers | **better than ours** |
| Measure | Dimension tool: lengths, angles, radii that FOLLOW the art | **better than ours** |
| True-scale SVG/PDF export | first-class | yes |
| Tiled printing | Print Tiling, listed done | yes |

What stays uniquely ours: the spline book flatten with text-line
refinement and batch outline propagation; interactive GrabCut tracing
of one object out of a cluttered photo; the single-scalar
mm_per_pixel calibration model built around photographing real
objects.

Worth stealing later (see "better than ours" above):
- **Live dimensions** - measurements that re-measure when the art
  moves, rather than the static rulers added 2026-09-17.
- **Bezier contours** - `Contour` is polyline-only, which is why SVG
  import must flatten curves (sec. 16.3 of svg_import's docstring).
  This is the deepest model change on the list.

Their agent story is Tier 3 done properly: a JSON control channel
(`--control 7979`) plus an MCP server where every menu item, tool
gesture, panel and dialog is drivable. If that holds up, a plausible
future is PageWright as the headless FLATTENER feeding VectorCraft -
our spline dewarp and calibration, their editing and tiling.

### 16.3 Centreline tracing: measured and rejected (2026-10-19)

Proposed because a traced outline "should" follow the middle of the
printed line. Measured against a former whose true height Robert
confirmed as 1 21/32 in, it is the WRONG correction:

| reference            | height    | error vs true |
|----------------------|-----------|---------------|
| outer edge of ink    | 1.7033 in | +0.0471 in    |
| centreline           | 1.6833 in | +0.0271 in    |
| inner edge of ink    | 1.6633 in | +0.0071 in    |
| what GrabCut gives   | 1.6600 in | +0.0038 in    |

Both axes agree, and a normal-profile scan across the traced boundary
puts the ink band at +1..+8 px INWARD of it: GrabCut already hugs the
line's inner edge. Moving to the centreline would make every part
about 0.023 in oversize.

It is also wrong in principle for this app. A cut part ends where the
line's INSIDE edge is - the draughtsman drew the line around the
shape. Centreline is the convention for a dimension or fold line, not
a cut line.

The earlier "+0.02 in improvement" claim came from a reconstruction
whose synthetic seed stopped at the OUTER edge (1.7033 in). Robert's
real seeding does not behave that way. Lesson: measure the user's own
trace, not a reconstruction of it.

Still open from that analysis: the trace lands on the inner edge by
luck of where the seed is painted, not by construction. If that
non-determinism ever bites, the fix is an explicit inner-edge snap -
NOT a centreline one.

### 16.4 find-parts: seeding is no longer the agent blocker (2026-11-03)

Section 16.1 listed seed painting as "genuinely human-only", which
was too pessimistic. A drawn part is a CLOSED LOOP of ink, so the
sheet already says where the parts are: flood the paper inward from
the page border and whatever it cannot reach is walled in by an
outline. `core/find_parts.py` does that, and `pagewright find-parts`
exposes it.

Measured on the F-86D sheet (300 DPI, 4665x2954):

- 15 candidates in 0.3 s, including every notched former.
- The known former came out with a 72-point outline against the 73
  the interactive tracer gives, and measured 1.6501 in tall against a
  true 1 21/32 = 1.6562 in - a 0.006 in error, comparable to Robert's
  hand trace at 0.004 in.
- Use `outline_size_mm`, not `size_mm`: the latter is the ink
  component's bounding box, i.e. the OUTER edge of the line, which
  reads 0.047 in large. The enclosed region stops at the line's inside,
  which is where a cut part actually ends.

Three things made the naive version fail, all handled:

- HAIRLINE GAPS. The sample former is a clean loop except one break
  where a line trails off, and one break leaks the whole interior.
  A morphological close bridges them. The kernel must be about TWICE
  the gap to bridge (it has to span the break and still touch ink on
  both sides): a 6 px break needed a 15 px kernel, not 7.
- TEXT BOXES. A ruled box around a title encloses a region exactly as
  a former does. Aspect-ratio and fill filters drop most of them; two
  still get through on the sample sheet.
- PARTS THAT NEVER SEAL. An outline crossed by a dimension line has no
  enclosed interior. These are mostly the thin ribs and spars.

What it DOES find is the large parts: 15 on the sample sheet, whose
bounding boxes cover 72% of the drawing - every notched former plus the
rudder, stabilizer and wheel. Earlier notes called this "roughly 1 in 4"
and treated it as a blocker; that counted parts rather than work, and
was the wrong measure (see sec. 16.9).

Default gap is 0.3 mm, tuned on the real plan: 0.3 found 4 of 5 known
parts, 0.6 dropped to 3 of 5 because the wider close began welding
parts to their neighbours.

What this changes for the agent story: `find-parts --json` hands back
bbox, centroid and polygon per part, so an agent can work a plan
unaided - and for the parts it misses, the marks-based hole rule
(commit 9788e10) already accepts an outside-seed MASK as data rather
than mouse gestures. Tier 2 is now done too (sec. 16.5).

### 16.5 Tier 2: one code path, two front ends (2026-11-03)

Done, but scoped down from the estimate in 16.1 after counting what
was actually there.

**The count was wrong.** 16.1 said "10 dialog-bound methods in
MainWindow". The real figure is ~45 dialog-bound functions across 8
modules: main_window 12, export_controller 10, project_controller 8,
dewarp_stage 6, ocr_stage 3, scale_stage 3, editing_controller 2,
dialogs 1. Refactoring all of them is not 2-3 days, and most of it
would buy nothing.

**What was actually shared, and is now one path:**

| Was duplicated | Now |
|---|---|
| Export SVG: calibration + empty checks, build, write | `jobs.export_svg_source` |
| Flatten: propagate -> refine -> flatten, per page | `jobs.flatten_page` |
| SVG mm->px sizing, in THREE copies | `jobs.project_from_svg` |

The enabling piece is `jobs.source_from_project`. A `Source` is only a
project plus optional pixels, so the live window already is one;
without that the GUI would have to save a temp file to reach the job
layer, which is exactly why it kept its own copy of the rules instead.

**Left alone deliberately:**

- **OCR** (`ocr_stage._run`) - works on a raw array and renders into a
  text widget. Both front ends already share all the logic there is
  (`core/ocr.py`); `jobs.ocr_source` only adds file writing, which the
  GUI does through its own Save dialog. Routing it through a `Source`
  would be a wrapper around a 3-line call.
- **Printing** (`_do_print`, `_build_tiles`, `tiles_to_pages`) - needs
  QPrinter. 16.1 already lists printing as Qt-only; `jobs.tile` is the
  headless half.
- **Pickers and gestures** (`add_page_folder`, `_pick_mark_color`,
  `_on_calibrated`, `rename_active_object`, ...) - a folder picker that
  appends to a list has no headless meaning.

**Error text had to move.** A shared message cannot name a CLI flag:
"give --dpi" is wrong in a message box. The job layer now says
"calibrate it, or supply one" and `cli._hint` appends the flag list at
the one place a JobError becomes stderr. Three job tests asserted
"--dpi"; they now assert "no scale" and the flag check moved to the
CLI tests, where it belongs.

**Proof it works, rather than just compiles.** Reintroducing the
`seed_and_refine` tuple bug (the one that shipped because batch flatten
was never test-driven) now fails 4 tests across BOTH front ends from
one defect. Before this, only the CLI tests caught it.

Finding it needed tests that drive the real methods with only the
dialogs stubbed. Writing them turned up two live bugs in code that had
no coverage at all: `open_svg` referenced an undefined `objects` after
the refactor and would have crashed on the next SVG opened, and an
offscreen `QMessageBox.information` hangs forever, which is how an
untested GUI path fails rather than reports.

### 16.6 Old plans into CAD and back (2026-11-04)

Goal: take a scanned plan, stand its sheet parts up in CAD in the
right orientation so a designer can add servos, motors and control
rods, then send the modified parts back out as patterns or DXF for a
laser cutter. NOT a lofted fuselage - flat parts only.

The route turned out to be short, because CadRoundTrip already has
the hard half. `recipe.json` is its tool-neutral hub and SolidCraft,
Fusion and OpenSCAD all rebuild from it. PageWright only had to learn
to write one.

Two things made that possible without Fusion:

- A `token` is only an identity key. SolidCraft's own exporter mints
  `sc:0` and `Sketch1/c1`, so ours can be readable.
- An extrude finds its profile by token first, then falls back to
  AREA and CENTROID. A synthetic recipe has no Fusion tokens, so the
  area path is the one that runs - which is why recipe_export
  computes a true area centroid rather than a vertex mean.

Verified by running the real `solidcraft_import.py` over our output:
**PASS, 8 of 8 items rebuilt, 0 differ**, giving four closed solids
each 1.6 mm on the axis its plane dictates, at the requested
stations, with volumes matching the traced areas to 0.01%.

One bug found that way: `startExtent` is a bare string in a recipe,
not a dict. The importer reported "unsupported" and stopped at the
first extrude. Unit tests alone would not have caught it; only
running the real consumer did.

**Why placement is recorded, not inferred.** A plan sheet is NESTED
for material efficiency. On the F-86D sheet the ribs sit in a row,
the formers are scattered and the stabilizer is turned 90 degrees, so
where a part was drawn says nothing about where it belongs. The
designer supplies plane, station and thickness; PageWright carries
them. Robert confirmed this is expected, which removed the only part
of the problem that had no sound answer.

**PageWright earns its place in this pipeline.** SolidCraft 0.28 has
`canvas.insert`, `canvas.calibrate` and `canvas.to_sketch`, which
looked like they made it redundant. On the same former crop at the
same calibration:

| | PageWright | SolidCraft canvas.to_sketch |
|---|---|---|
| entities | 72-point polygon | 408 curves (402 splines) |
| outlines | 1 - the part | 5 - part plus lettering |
| height | 41.83 mm | 44.47 mm |
| sketch DOF | n/a | 2424 |
| extrudes to | 1 body | 5 bodies |

True height is 42.07 mm. Their tracer follows the OUTER edge of the
ink (the same inner/outer distinction as sec. 16.3) and takes the
part number as geometry. Clean, few, correctly-sized polygons are the
product.

**Still to do for the full loop:** the return leg. `sheet.export_dxf`
and `sketch.export_dxf` exist and were tested by hand - a servo
pocket cut from a former exported as a 72-entity DXF - but nothing in
PageWright drives it yet, and a modified part does not come back to
tiled patterns automatically.

**Recall is NOT the bottleneck** (superseded by sec. 16.9).
`find-parts` locates 15 parts covering 72% of that sheet, and the ones
it misses are thin ribs and spars a designer adds by hand in minutes.
Placement and orientation of the parts already found are worth more
than finding more parts.

### 16.7 Backlog: un-notched copies for lofting (raised 2026-11-04)

Robert: alongside each former and rib, offer a copy with the notches
filled in. Those clean profiles are what you loft through when you
want to move structure around - a loft wants the fuselage SURFACE,
and a notched profile lofts the notches too, which is not the shape
of the aeroplane.

Not started. Recorded now because it changes what a part is: one
traced outline would carry two profiles, a cut one and a lofting
one, which is a model question rather than an export detail.

What already helps: `core/notches.py` finds sharp corners
(CORNER_DEG) and axis-aligned edges, which is the hard half of
recognising a notch, and it is already wired to the GUI as Clean Up
Notches.

What does NOT work, measured on the F-86D former: a convex hull.
Hulling the 72-point outline gives 26 points and adds 9.2% area, but
it removes every concavity, not just the notches - a curved underside
or a lightening cutout would be swallowed with them. It has to be
notch-aware: find the axis-aligned slots that break an otherwise
smooth boundary and bridge each one, leaving the rest alone.

Open questions worth settling before building it:

- Does the un-notched copy live as a second Contour with a role
  ("loft"), a second TracedObject, or a flag on Build? A second
  contour keeps the two in step when the outline is edited.
- Should it reach the recipe at all, or only the lofting tool? A
  loft profile is usually a construction sketch, not a body.
- A notch filled across a curve needs the ARC the notch interrupted,
  not a straight chord, or the loft gets a flat spot.

### 16.8 The return leg, and what people will actually do (2026-11-04)

`import-dxf` closes the loop. A part modified in CAD comes back as
DXF and becomes a project again, so it can be printed 1:1 as a
pattern. Verified end to end on the F-86D former: trace -> recipe ->
SolidCraft -> cut a servo bay and two lightening holes -> DXF -> back
in as 4 loops at 31.83 x 41.83 mm, the original traced size -> tiled
to a printable sheet.

LINE, ARC and CIRCLE are read. Splines are already flattened by
SolidCraft on export (a four-point fit spline came out as 72 LINEs),
so nothing else is needed. Anything unrecognised is COUNTED AND
REPORTED, never dropped: a silently ignored entity is a hole missing
from a cut part.

One bug worth remembering: `sheet.export_dxf` writes a far richer
file than `sketch.export_dxf` - TABLES, BLOCKS and OBJECTS sections,
whose own code-2 values broke the first section tracker. It returned
2 loops instead of 4 and looked plausible. Only counting the features
that went in caught it.

**Curve detail is a user control, not a constant** (Robert, same
day). These plans were drawn at this size with a French curve through
a couple of control points, so sub-tenth-millimetre fidelity
reproduces the draughtsman's hand rather than the aeroplane, and
complex splines make needlessly heavy models. `--detail` sets the
chord deviation; the default is 0.2 mm, which is finer than a laser
kerf. Measured on a 7 mm hole: 19 points at 0.05 mm, 10 at 0.2 mm,
6 at 0.5 mm. The same number holds the DEVIATION constant, so it
behaves the same on a 3 mm hole and a 300 mm curve.

**The use cases to design against** (Robert): adding an electric
motor, adding ailerons, and simply changing the output size - the
Sagitta glider being the example he wants to run it on.

Where each stands:

- **Change output size.** Mostly there. `tile --scale` prints at a
  percentage, and scaling `mm_per_pixel` enlarges a recipe too
  (measured: 8.85 cm -> 11.06 cm at 125%). Note that thickness
  deliberately does NOT scale with it, which is correct - balsa comes
  in fixed sizes, so a 125% model is still cut from 1/16 stock. Worth
  an explicit flag rather than making the user edit calibration.
- **Electric motor.** Needs a firewall former and a thrust line, so
  it is mostly the existing flow plus a new part the plan never had.
  Nothing blocks it.
- **Ailerons.** The hard one. It means CUTTING an existing wing
  panel - splitting a rib set and adding spars - rather than
  modifying one part in isolation. Nothing in PageWright models the
  relationship between parts, so this is CAD-side work that only
  needs the parts to arrive correctly placed. Which is the argument
  for 16.7 (un-notched lofting profiles) being the next real step.

### 16.9 Partial results are the deliverable (Robert, 2026-11-04)

Standing guidance, and a correction to how earlier sections framed
this work:

> Most of these features could be added by the human designer once
> she has a 3D model showing structures in the correct orientation.
> Initial placements are a nice-to-have. 50% of the structure placed
> on the plans is a huge win, as long as missing formers or ribs can
> be added by hand.

The user of this tool is a designer with CAD skills, not someone who
needs a finished model handed to them. What they cannot do cheaply is
trace sixty parts off a scan and stand them up in the right places.
What they can do in minutes is draw a missing rib.

So the measure is WORK SAVED, not parts found. By that measure
find-parts already does well: 15 parts covering 72% of the sheet,
and the ones it misses are the thin, simple ribs and spars - the
cheapest things to add by hand. Sections 16.4 and 16.6 called the
same number "roughly 1 in 4" and listed recall as the bottleneck.
That was counting the wrong thing.

What this means for the backlog:

- **Do not chase recall** as though it gates the rest. Better
  detection is worth having, but it is not what unblocks a designer.
- **Prefer anything that improves ORIENTATION and PLACEMENT** of the
  parts already found, since that is the part a human cannot redo
  quickly. 16.7 (un-notched lofting profiles) is the strongest
  candidate on those grounds.
- **Ship partial output rather than refusing.** A sheet where half
  the parts lack a thickness should still export the half that have
  one, naming what it skipped - which export-recipe already does.
- **Do not block on perfect.** Incomplete and correct beats complete
  and late.

### 16.10 Part numbers carry the placement (Robert, 2026-11-04)

"Hand annotated F-numbers and R-numbers is acceptable in the
workflow." That settles the naming question and pays for itself: a
plan numbers its parts by what they ARE - F-3 is the third fuselage
former, R-2 the second wing rib - so a name typed in while annotating
already says which way the part stands.

`recipe_export.plane_from_name` reads it: F/former/frame/bulkhead/fus
-> YZ, R/rib/W/wing -> XZ. It only fills in a plane nobody set, so an
explicit choice always wins, and the match is deliberately narrow -
a letter (or word) then a number. "Rudder", "Fin" and "Stabilizer"
read as nothing, because guessing from them would place a part
wrongly and quietly.

It removes the per-part plane click for the parts that follow the
convention, which on a typical sheet is most of them. No OCR is
involved: the names are typed, which is why this works at all.

Still worth doing later: use the same names to drive STATION, since
F-1 through F-9 run fore to aft in order. That needs a spacing the
plan does not state, so it would be a guess - left alone for now.

### 16.11 Major assemblies as components (Robert, 2026-11-04)

"Major assemblies can be left flat or added later. When added they
should be as components and assemblies in their position relative to
the fuselage. One use case might be replacing landing gear with
floats so the user can develop additional struts needed."

"Left flat" means left lying in the PLAN PLANE as drawn, not stood
up. A part with no `plane` is exactly that, so the model already
expressed it - what was missing was the grouping.

`Build.assembly` names the group: "Fuselage", "Wing", "LandingGear".
Parts sharing one become a SolidCraft component, ungrounded so the
whole thing can be moved or replaced. That is what the floats case
needs: deleting one component and adding another, rather than
picking struts out of a pile of loose bodies.

**The recipe format cannot carry a component tree.** It has one
`component` string per sketch, every recipe in MyArchive uses a
single value named after the design, and the importer moves every
body to root regardless. So `export-recipe` writes a companion
`assembly.json` - the SolidCraft command list - to run after the
import. The CLI prints which file and when.

Three things measured rather than assumed:

- `component.create` defaults to the ACTIVE component, and creating
  one activates it. Without an explicit `parent: root` the second
  assembly NESTS inside the first (LandingGear came out with parent
  1 instead of 0). Siblings need the parent stated every time.
- `component.move_bodies` takes BODY names. The importer calls them
  Body1, Body2..., not after our sketches, so the groups record body
  names - which the recipe already declares per extrude.
- Deleting a component does NOT delete its bodies; they drop back to
  root. Worth knowing before telling anyone the swap is clean.

Verified end to end: 4 parts in 3 assemblies -> recipe -> importer
PASS 8/8 -> assembly script -> three sibling components at parent 0
holding the right bodies -> delete LandingGear, create Floats, which
both succeed.

Not done, and deliberately: positioning an assembly RELATIVE to the
fuselage. `occurrence.move` takes translate and axis/angle, so the
mechanism is there, but nothing on the plan states where a wing
meets a fuselage. Per sec. 16.9 that is a placement the designer
makes once in CAD, not something to guess.

### 16.12 Tracing-workflow fixes from real use (Robert, 2026-11-05)

Robert traced the F-86D parts sheet by hand - 20 parts, all renamed -
and reported six things. Shipped in 3dedcaa. Worth recording WHY two of
them were not what they first looked like.

Already built, needed discoverability only: adding a vertex by
double-clicking an outline edge had worked since the editable-contour
work, and nothing in the UI said so. Two tooltips, no new code. The
lesson is that an undiscoverable feature reads as a missing one, and the
cheap fix is to say it exists.

The real bug was the one nobody asked about. Making the trace area's
border stand in for "outside" marks exposed a crash: the default brush
is sized for a whole sheet (150 px), so boxing one small part gives a
FOREGROUND stroke wider than the box. Painted in the normal order
(bg, then fg so deliberate fg wins) the foreground buried the implied
border, GrabCut got no background at all, and it died on
`bgdSamples.empty()`. Implied seeds now paint last, because they are an
inference and not an instruction - a brush that merely happens to be
wide must not erase them, while between two DELIBERATE marks inside
still wins.

That only surfaced by driving the real `run_segmentation`. A unit test
on `_with_border_background` passed throughout: the strokes were always
correct, and they were correct when they reached `build_seed_mask` in
isolation. What was wrong was the interaction with a brush radius the
unit test had no reason to set. Offscreen Qt also hid it twice over -
the failure arrives as a modal `QMessageBox` that blocks forever, so
the first attempt looked like a hang rather than a crash.

Named sheet stock answers "most parts are 1/16, two are 1/8". The
thickness belongs to the SHEET and parts point at it by name, so
correcting a sheet corrects every part on it. `part_thickness_mm` now
resolves most-specific-first: the part own value, then its sheet, then
the sheet-wide default. Two deliberate choices there: a dangling sheet
name falls back rather than failing, because a buildable part at the
default beats a part that cannot build; and renaming a sheet carries
its parts across, because the name IS the key and a silent orphaning
would drop every part back to the default with no visible sign.

### 16.13 SolidCraft 0.30.1: the pipeline still works (2026-11-05)

Robert upgraded to 0.30.1 mid-session. The pipeline is UNAFFECTED:
`solidcraft_import.py` rebuilds our as-drawn recipe PASS, 30 rebuilt,
0 differ, and the result measures 379.4 x 216.9 x 1.59 mm over 15
bodies - identical to pre-upgrade. The design built earlier also still
opens unchanged.

A false alarm along the way, worth recording because the reasoning was
wrong in an instructive way. 0.30.1 adds a `solidcraft-cli recipe`
subcommand, which takes a DIFFERENT, flatter schema than ours:
`features` instead of `timeline`, lowercase `op` (`sketch`, `extrude`)
instead of `type`, and it prints commands rather than building. Finding
that, plus a too-narrow search that failed to turn up
`solidcraft_import.py`, led to the conclusion that the standalone
importer was gone and our exporter needed a port. Both halves were
wrong:

  * the importer is alive at
    `D:/Projects/ClaudeSessions/CadRoundTrip/SolidCraftImport/`
    (the MyArchive round-trip project), and
  * it does not use `solidcraft-cli recipe` at all. It drives the
    command API directly (`sketch.create`, `solid.extrude`,
    `timeline.inspect`), so the CLI's own recipe schema is simply a
    different entry point and not our contract.

The lesson: a new CLI subcommand sharing a NAME with our file format is
not evidence about our format. The probe that mattered - running the
real importer - was available the whole time and settles it in one
command. Prefer it over schema archaeology.

Open question, unchanged by this: whether `solidcraft-cli recipe` is
intended to become the supported path. If so the port described above
is real work, and the identity-key design (tokens as identity only,
AREA + CENTROID profile fallback) needs re-checking against how that
schema names profiles. Worth asking the SolidCraft team rather than
inferring.

### 16.14  The plan's own numbering convention, and digit-only names

Two defects, both found by building the F-86 sheet rather than by
reading code. Both are about the same thing: a hand-typed part name is
data from the plan, and the code had been treating its own guess about
that name as fact.

**The convention is per plan, not universal.** `plane_from_name` read
`F3` as the third fuselage former, which is what most plans mean. This
sheet means something else: it numbers its formers `1`..`10` and spends
`F1`..`F6` on longerons, with the higher F numbers on cockpit details.
Under the old rule the export put 5 parts on YZ - and they were exactly
the wrong 5, every one of them a lengthwise member stood on end, while
all ten real formers stayed flat. Measured on the real file:

| convention | parts on YZ | which |
|---|---|---|
| the usual one | 5 | `F1 F2 F3 F4 F6` - longerons, wrong |
| this sheet's | 10 | `1`..`10` - the formers, right |

So the mapping moved onto the project (`Project.name_planes`, a plain
`{prefix: plane}` dict so the model stays dependency-free) and the
behaviour into `core/naming.py`. A `None` value is a real answer and
the important one: it is how a sheet says "F is NOT a former here", and
it is why those parts then wait to be placed by hand instead of being
guessed at. `Tools > Part Numbering...` edits it; absent, the usual
convention still applies, and a part's own plane always wins.

**An all-digit name is not a usable CAD reference.** With the formers
correctly named `1`..`10`, the rebuild failed at the second part,
having already built the first: SolidCraft 0.30.1 reads an all-digit
name as a timeline index, so `sketch.inspect {"sketch": "2"}` fails
with "`2` is not a sketch" once a body exists. Reproduced in a 15-line
script, which also fixed the exact rule - `02` fails too, `2_` and
`F2` do not, so it is "only digits", not "starts with a digit".

`_safe` now prefixes such a name (`2` -> `p2`). A prefix, not a
renumber: the part keeps the identity the plan gave it, which is the
whole point of having typed the name. Rebuild after the fix: **PASS,
48 rebuilt, 0 differ**, 24 bodies all 1.5875 mm, 10 thin in X (the
formers, on YZ) and 14 thin in Z (flat on the sheet) - the split the
convention asked for.

**Sorting.** The parts list sorts by name on request (`Sort`), using
the existing `project_io.natural_key` so `2` comes before `10`. It
reorders the real layer list, because rows ARE indices into it
everywhere else and the order is worth persisting. Duplicate names are
reported in the status bar, not fixed: which of two parts called `6` is
really `7` is a question only the plan can answer.

A near-miss worth recording: a second `natural_key` was written for
this before checking, and the existing one turned out to handle every
case including the mixed `6`/`F6` list - `re.split` keeps the type
positions aligned, so the int/str comparison that looked like a bug
cannot happen. The duplicate was deleted. Check for the function
before writing it.

### 16.15  Holes reach the recipe: a part with a cutout

A traced hole was detected (§9788e10) but then dropped on the way to
CAD: `build_recipe` took the first non-hole contour and built the
sketch from that one loop. A lightening hole or a spar slot never got
cut, and the recorded profile `area` was the GROSS outline area.

Fixed by carrying the holes with the outline:

  * `_centred_mm` takes `holes=` and returns `(outline, [holes])`. The
    centring offset and the rotation are computed ONCE from the
    outline and applied to every loop. Centring each loop on its own
    centroid would stack the hole in the middle of the part.
  * `_net_area_centroid` subtracts each hole as a true first moment,
    so the CENTROID moves too, not only the area.
  * the sketch gets `[outline] + holes`; `_sketch_item` and
    `_extrude_item` were already loop-generic and needed no change.

Why the area and centroid have to be right, not nearly right: the
importer finds a profile by token first, and a synthetic recipe has no
Fusion tokens, so the AREA + CENTROID fallback is the path that
actually runs - at 1e-4 relative tolerance. A gross area therefore
matches the wrong profile or none. Verified end to end on former 2 of
the F-86 sheet (a 16-point hole):

    gross 1199.37 mm2, hole 306.47 mm2, net 892.91 mm2
    net x 3.175 mm = 2835.0 mm3  ==  measured 2835.0 mm3
    (gross would have been 3808.0 mm3)

and the rebuild gave **27 bodies, not 28** - the hole is a cutout
through the solid, not a second solid sitting in the opening. Body 2
has 48 faces against body 1's 34; the extra 14 are the hole wall.

The format's own rule, from the round-trip project's exporter:
`loops[0]` is the outer boundary and `loops[1:]` are its holes. One
extrude is one profile is one outer plus its holes - a hole must never
become its own sketch/extrude pair. Winding does not need
normalising: the OpenSCAD converter sorts loops by descending absolute
area and differences the rest from the largest, so the only
requirement is that a hole is never bigger than its outline.

**Several outlines in one part are reported, not built.**
`extract_contours` guarantees a hole follows its own outer, so a
second outer means a second PIECE. Collecting every hole in the object
and attaching it to the first outline cut a hole where there was none
AND dropped the other piece silently - measured on a two-piece
fixture: 14.0 cm2 where piece A alone is 15.0. Nothing in PageWright
makes such an object today (one polygon is one outline), so this
guards the format rather than a current caller, and it reports instead
of guessing because a wrong cutout is a wasted part.

### 16.16  R = rib, and why placement becomes a separate app (PlaneCraft)

`R -> XZ` added to the F-86 project's convention, so R1..R3 stand as
wing ribs (verified: 10 YZ formers, 3 XZ ribs, 14 left flat). No code
change was needed - the per-plan convention from §16.14 already covers
it, which is the evidence that the naming mechanism is in the right
shape.

The question behind it was bigger: parts will eventually sit on offset
planes, angled planes, and construction geometry nobody has designed
yet, so the convention should map a name class to a PLANE REFERENCE
rather than to one of three hardcoded base planes. That is true, but
it is not the whole requirement, and chasing it inside PageWright
would be building the wrong half.

**What the plan sheets actually say.** Sheet 2 is the parts sheet:
what shape a part is and what stock it is cut from. Sheet 1 is the
assembly drawing, and it carries everything placement needs:

  * formers 1..10 as circled numbers AT THEIR STATIONS - the
    `station_mm` that `Build` has always had and nothing has ever
    filled in,
  * F1..F6 and T3 drawn as LINES ALONG the side view, which is the
    visual confirmation that the F numbers are longerons,
  * stock callouts that belong to the structure rather than to a
    traced outline: "1/8 SQ LEADING EDGE", "SPAR 1/16 x 3/16",
  * and assembly instructions in prose ("CEMENT 1/16 SQ STRIP TO
    INDICATED POSITION ON FORMER 7 TO FORM CHANNEL FOR WING SPAR").

So placement is not "pick a plane for this polygon". It is reading a
SECOND drawing and matching its parts, stations and orientations
against the first. Nothing about that is tracing.

**The decision: a separate app, PlaneCraft.** It owns the workflow
2D tracing -> 3D model -> modify -> back to 2D for the cutter:
placement and planes (including offset, angled and construction),
components, structure the plan draws but no polygon exists for
(stringers, spars, leading edges), the modifications that are the
POINT of going to 3D (motor mounts, servo bays, linkage and rubber-
motor runs), and flattening the result back to sheets.

PageWright stays what it is: scan -> true-scale outline -> print or
export. That keeps it honest for the dewarp and OCR work still
queued (§M4), which has nothing to do with aeroplanes.

**The seam is already clean**, which is why now is the time. The CAD
leg - `recipe_export.py` (461), `notches.py` (319), `dxf_import.py`
(278) - is reached only through `core/jobs.py`, never from the UI.
`Build`/`Sheet`/`name_planes` are the handover: PageWright records what
the PARTS sheet can tell you (outline, stock, the plan's own numbering
convention) and PlaneCraft reads the ASSEMBLY sheet for the rest.
Whether those modules move or PlaneCraft imports PageWright as a
library is the first thing to settle when it starts.

Open, deliberately not guessed at now: whether a placed part becomes
its own component or stays grouped by `assembly` (today's behaviour).
Decide it after the first real motor-mount or servo-bay edit, when
there is something to judge it against.

### 16.17  Which app snaps to 1/16: PageWright, used by both

`core/notches.py` stays in PageWright. The reason is not ownership but
what snapping NEEDS: a scale. Without mm per pixel there is no 1/16
inch to snap to, and a calibrated scan is PageWright's whole business.

It is already reusable as it stands, which is the part worth
recording. The module imports `math` and `numpy` and references no
PageWright model type at all - zero mentions of Contour,
TracedObject, Project or cv2. `snap_notches` is points in, points
out, with the scale as an argument.

So a part drawn in CAD snaps by passing `mm_per_pixel=1.0`, which
makes the "pixels" millimetres. Measured: a longeron drawn 1.70 mm
tall and 0.12 mm out of square comes back at exactly 1.5875 mm and
square. `step_mm` is a parameter too, so 3/32 and 1/8 stock work the
same way - and a 3.30 mm edge is correctly LEFT ALONE against a 3/32
step, being too far from a multiple to snap honestly.

That covers the case this came from: someone adds a custom longeron
while working the 3D model and wants it true to stock size. PlaneCraft
calls PageWright's function rather than growing its own, which is also
why PlaneCraft imports PageWright as a library instead of copying it.

The division:

  * PageWright OWNS the algorithm and the GUI action, because it owns
    tracing and calibration.
  * PlaneCraft CALLS it, in millimetres, for geometry that never came
    off a scan.

If PageWright is ever ported or PlaneCraft outlives it, `notches.py`
moves to whichever one still needs a scale - it has no other
dependency to untangle.

### 16.18  Stations off sheet 1, and a note about the return leg

**Stations.** Sheet 1's side view draws each former as TWO lines
about 1/16 in apart - the former's own thickness, not a spacing - so
the station is the pair's centre. Detected on the 300 dpi scan by
column darkness, nine pairs came out at (inches from the crop's left
edge):

    0.488  1.793  2.393  3.622  5.448  7.698  8.730  9.982  12.127

Spacings run 0.60 to 2.25 in, which settles one thing: the formers
are NOT evenly spaced, so `frames_every` would have been wrong here
and `frames_at` is the right tool.

Two things stop this being finished. Ten formers are expected and
nine pairs were found - the "YF-578" lettering crosses the fuselage
and breaks the line detection in that region. And nothing yet maps a
NUMBER to a line: Hough circles finds eleven ring-like marks in the
number row, but several are glyphs ("8", "0") rather than circled
part numbers, and no amount of geometry tells you which circle holds
which digit. Reading the digits is an OCR problem on a 1952 scan.

That mapping is exactly what `frames_at` refuses to guess at, so it
is being put to the user with the measurements shown rather than
assumed. The measuring is the tedious part and it is done.

**The return leg, noted not solved.** A modified 3D model has to come
back to 2D, and the target may be PageWright (print 1:1) or SVG for
Inkscape or VectorCraft (re-nest for grain, stock or material). That
re-nesting is what makes it more than a format question: a part moved
to another sheet must keep its name, stock, frame and provenance, or
it returns as an anonymous outline and the match to the plan has to
be made by eye again.

Deliberately NOT designed yet - there is no 3D model to export, so
any format now would be guessed. What is being done instead is
avoiding the corner: `Frame` and `Placement` are keyed by NAME and
serialise by it, `Airframe.parts_source` records the originating
project, `Frame.note` holds free text off the plan, and no lookup
anywhere depends on list order. Each earns its place today, and
together they are enough to hang a metadata layer on later without
re-cutting the model.

### 16.19  The wing is mirrored: one traced part, many bodies

Sheet 1's wing plan is symmetric, and the plan says so in words:
"BUILD BOTH WINGS OVER SHADED LAYOUT". Measured on the 300 dpi scan,
the rib lines pair up across the centreline to within 0.01-0.04 in:

    right -3.231  -1.750  -0.825        centreline 6.925 in
    left  +3.241  +1.771  +0.864

and an independent check - correlating the wing band against its own
mirror and taking the axis of best agreement - lands at 6.940 in, 87%
pixel agreement, 0.015 in from the line-derived centreline. So the
symmetry is real, not a reading artefact.

**This was a corner, and it was closed.** `Problem::DuplicatePart`
rejected one part placed twice, which would have rejected nearly
every part of a symmetric structure. The key is now (part, frame):
one traced outline on SEVERAL frames is the normal case, while the
same part on the SAME frame is still wrong - two bodies in one place
is a mistake, not a mirror. `placement_of` became `placements_of`
returning a list, with `count_of` beside it, because one outline
becomes many bodies. `Placement.mirrored` already existed.

Verified end to end: one rib B, two frames at -21 and +21 mm, the
left one mirrored, builds two bodies and checks clean.

Known limit, pinned by a test so it is not mistaken for a bug: the
`place` helper takes {part: frame} so it cannot express this. The
mirrored case builds its placement list directly, and a helper can
come when a caller needs one.

**Circled plan labels.** This plan labels formers with circled
numbers and ribs with circled letters. Useful for matching a part
back to the drawing, so worth keeping as a LABEL - never as a key.
Nobody should have to type a circled A, and under Windows cp1252
`print` of U+24B6 raises UnicodeEncodeError, which would break the
CLI, the status bar and every log line naming the part.

`planecraft/plan_names.py` normalises on the way in, using NFKC,
which already maps the circled forms to plain ones and circled ten to
the two characters "10" - no table to fall out of date. Checked
against the real project: circled 1..10 join straight onto the parts
the user typed as plain numbers. `label_and_name` keeps both, for
showing a part the way the plan draws it.

**Fuselage stations confirmed sequential**, formers 1..10 nose to
tail, per the user. Nine of ten lines measured (16.18); the missing
one is in the widest gap, 2.250 in between the 5th and 6th found
lines, where the "YF-578" lettering crosses the fuselage.

### 16.20  All ten former stations, confirmed against the plan

The missing former was not where 16.18 guessed. The user confirmed
former 6 sits "about 5.4 inches back, right behind the cockpit",
which matched the measured line at 5.448 in - and that fixed the
whole mapping, because it pinned the 5th FOUND line to the 6th
FORMER. One of 1..5 was missing, not one in the widest gap.

It was at the nose. Formers 1 and 2 sit only 0.215 in apart, and the
pairing algorithm had rejected former 1 because its two edges read 36
px apart rather than the usual 19 (1/16 in): the fuselage curves
there, so the former is seen at an angle and its drawn width opens
up. Zooming the nose 3x showed two separate leader arrows, one per
former, which settled it.

    former   1      2      3      4      5      6      7      8      9     10
    inches   0.273  0.488  1.793  2.393  3.622  5.448  7.698  8.730  9.982 12.127
    mm       6.94  12.40  45.55  60.79  91.99 138.39 195.54 221.74 253.53 308.02

Spacings run 0.215 to 2.250 in - emphatically not evenly spaced, so
`frames_at` and never `frames_every`.

Recorded in `planecraft/samples/f86-stations-measured.json`, with
former 1 flagged as the least certain centre for the reason above.
The datum is still the crop's left edge, not a chosen aircraft datum.

Built and checked end to end: ten frames, ten placements, no
problems, and every former name matches a part already traced in the
PageWright project.

The lesson worth keeping: the algorithm found nine lines and would
have happily reported nine formers. What caught the tenth was one
sentence from someone who knows the aeroplane, used to anchor the
numbering - not a better threshold.

### 16.21  Correction: the former numbering is not settled

16.20 claimed all ten former stations were confirmed. That was wrong,
and the error is worth recording because it was made twice.

**F6 is not former 6.** On this plan F1..F6 are longerons and cockpit
structure - F6 is the cockpit floor, the horizontal line under the
seat. The formers are the CIRCLED numbers. "Former 6 is about 5.4 in
back, behind the cockpit" was read as confirming the line at 5.448
in, but the user was describing a different part entirely, so the
anchor that fixed the whole mapping never existed.

**The leader arrows do not all point the same way.** Measured by
walking the leader runs: the circled 6 and 7 leaders run LEFT to the
lines at 3.62 and 5.45 in, while the one at 2.04 in runs RIGHT.
Direction varies to avoid clutter, so "each number labels the line to
its right" - the assumption behind 16.20 - is simply not a rule.

Taking the left-pointing reading at face value shifts everything by
one and leaves a "former 0", which means the nose pair A/B is
probably ONE former drawn where the fuselage curves, not two. That
also explains why its edges read 36 px apart instead of the usual 19.

What survives: the ten LINE POSITIONS, which three independent scans
agree on. The sample file now letters them A..J and records the
mapping as an open question rather than asserting one.

The lesson is narrower than 16.20's. Anchoring a machine reading on
one human sentence worked - it correctly revealed the mapping was
wrong - but only because the sentence was checked against the
drawing. The failure was taking "former 6" to mean the part the
algorithm had labelled 6, when the plan has both an F6 and a circled
6 and they are different things. Where a plan names parts in two
schemes, a name alone is not an identifier.

### 16.22  The workflow is iterative, not a pipeline (noted, not built)

The user's framing, recorded because it changes what "done" means and
because one part of it would be expensive to retrofit.

**It is not trace-once-then-build.** The target is roughly 80% of the
main parts located, with a path for adding the rest later: go back and
trace L1/L2/L3 (the landing gear), update the sheets, update the 3D
model with the new parts, possibly placing those by hand in the CAD
tool. Then round again. Detail accretes until the model is ready to
modify, and only then does it flatten back to 2D.

So 2D -> 3D runs many times over one project's life, and the second
run must not destroy what the first produced.

**The KiCad analogy is the precise one.** Schematic -> PCB "update
from schematic" is the same shape of problem: the schematic is
authoritative for WHAT exists and how it connects, the layout is
authoritative for WHERE things physically sit, and an update
reconciles the two without throwing away placement work. Footprints
already placed stay put; new ones arrive to be positioned; removed
ones are called out rather than silently deleted.

Mapped onto this: PageWright's project is authoritative for part
OUTLINES and stock, the airframe for INTENDED placement, and the CAD
model for where a part ACTUALLY ended up after someone moved it to
fit a servo. A re-import must add the newly traced parts without
resetting the ones already positioned by hand.

**The gap that matters.** `Placement` has no transform field, so
there is nowhere to record "this part was moved in CAD, and here is
where it went". Checked: no transform, matrix or moved_* anywhere in
the core. Everything today is intent flowing one way.

That is the piece worth not painting over. It does NOT need building
now - there is no 3D model to re-import from - but when it comes it
will want:

  * a stable identity per placement, so a part can be matched across
    a round trip even after it moves. Names already serve: parts and
    frames are keyed by name, nothing by list order (16.18).
  * somewhere to record the as-built transform beside the intended
    one, so the two can disagree and the difference be shown.
  * a reconcile report in the shape of `problems()`: added, moved,
    missing - the "update from schematic" summary - rather than a
    silent overwrite.

**Project file.** The user raised KiCad-style project files to hold
this together. Plausible: a project would name the PageWright
`.tiproj.json`, the airframe, the CAD document and the export target,
so the set travels together instead of being re-matched by hand each
session. `Airframe.parts_source` is the one-field version of this
already. Deferred until there is a second file to point at.

Nothing is being changed for this yet. It is recorded so the next
design decision is made knowing where it leads.

### 16.23  The former stations, settled

Formers 1-10, nose to tail, sequential - confirmed by the user and
now consistent with every reading of the drawing:

    former   1     2     3     4     5     6      7      8      9     10
    inches   0.273 0.488 1.793 2.393 3.622 5.448  7.698  8.730  9.982 12.127
    mm       6.93 12.40 45.54 60.78 92.00 138.38 195.53 221.74 253.54 308.03

Recorded in `planecraft/samples/f86-stations.json`, and built as
`f86-fuselage.airframe.json`: ten frames, ten placements, no
problems, every former traced, formers 1 and 2 on 1/8 stock and the
rest on 1/16 - which matches what the user read off the parts sheet
independently.

**The line at 8.73 in is former 8, not a paint line.** Both of us
doubted it: the USAF roundel and the FUSELAGE MARKING RED and AIR
BRAKE SEPARATION annotations cross there, and the circled 8 sits
between two lines rather than beside one. The checks that settled it:
exactly ten lines exist (gaps B-C, F-G and I-J re-scanned at lower
thresholds, all empty), formers 1 and 2 have separate leader arrows
to two distinct lines behind the radar housing, and ten numbered
formers are traced on the parts sheet. Ten formers, ten lines, no
room for a paint line among them.

What went wrong three times in a row was always the same thing:
reading a LABEL off a crowded drawing and treating it as settled. F6
was read as former 6 (it is the cockpit floor). Leader directions
were read as uniformly rightward (they vary). An arrow landing was
measured to the wrong line where leaders are long. The positions, by
contrast, were measured three independent ways and never moved.

The general lesson for this pipeline: geometry measured from the
scan is reliable; identity read off the scan is not. Where the two
disagree, re-read the identity. And a count that has to balance - ten
traced parts, ten lines - is worth more than any single reading of a
label.

**Inventory.** Roughly half the parts sheet is still untraced: wing
ribs A, C, D, E (two each), W1/W2/W3, T1, T2, F5 (two), S2, S3,
L1-L3, and the small parts (rudder pedals, brake drums, dihedral
braces, blocks C/F/G/H). Nothing on the sheet is unaccounted for on
the plan - there is simply more of it to trace, which is the
iterative workflow of 16.22 rather than a problem.

### 16.24  Laminations are normal, not a measurement error

Formers 1 and 2 are both 1/8 in, glued face to face, and the pair
then glued to former 3 in 1/16 in. That is a standard construction on
these models: several laminations near the nose give the builder
material to sand the compound curves from, or structure to carry a
rubber-power propeller assembly.

This explains an anomaly §16.20 misread. At the nose the two lines
read 36 px apart instead of the 19 px (1/16 in) every other former
shows, and that was attributed to the fuselage curving. It is simpler
than that: 36 px is about 0.12 in, which is ONE 1/8 in thickness, so
the two lines are the outer faces of the laminated stack - two
formers - rather than the two edges of one.

The shapes agree. Former 1 is 32.7 x 34.5 mm and solid; former 2 is
33.4 x 42.7 mm with the wheel-well opening. A stepped stack with the
smaller disc forward, which is what you sand to a nose.

**Consequence for the stations.** The measured centres are 5.47 mm
apart, but two laminated 1/8 parts have centres ONE THICKNESS apart,
3.175 mm. The measured pair-centre is not the part centre where parts
are laminated. Left as measured for now and flagged in the sample
file: the error is under 2 mm on a 308 mm fuselage and touches only
the nose pair. It is worth fixing properly rather than by nudging a
number, because the right fix records the LAMINATION, not a corrected
station.

**What the model cannot yet say.** "1 is glued to 2, and the pair to
3" is assembly structure, not placement. Today those are three
independent bodies at three stations that happen to touch.
`Build.assembly` groups parts into a component, which is a different
idea from "this face is glued to that face".

Not building it now - same category as the transform tracking of
§16.22, and better designed against a real model. But the shape of it
is visible already: a lamination is a part placed relative to ANOTHER
PART rather than to a frame, with a face and a stacking direction.
Frames are named and parts are named, so a placement that refers to a
part instead of a frame is expressible without changing the file
format. Worth remembering when the transform work happens, since both
want the same thing: a placement whose reference is not always a
fixed plane.

### 16.25  The fuselage is built, and the recipe route cannot carry a station

Ten formers at their measured stations, built in SolidCraft from the
traced project plus the airframe. 302.7 mm nose to tail, and the nose
laminations share a face exactly: former 1 occupies 6.93..10.11 mm
and former 2 occupies 10.11..13.28.

**Laminations are a placement option now.** A `Placement` may carry
`laminate: {on, face}` - glued to the FACE of another placement
rather than sitting on the frame's own plane. The station is then
derived: half the base part's thickness plus half its own, repeating
for a deeper stack. `Face` is `positive`/`negative` along the frame
normal rather than "front"/"back", because which of those is forward
depends on the plane.

That also fixes the nose station properly, as §16.24 said it should.
Former 2 was MEASURED at 12.40 mm - the pair reads as one thick line
on the drawing, so the centre was wrong - and now comes out at 10.105
mm, derived from former 1's station and the 1/8 in stock. The
construction fact replaces the unreliable measurement rather than a
hand-nudged number replacing it.

Validation is in the core: gluing to a part that is not placed, and
lamination loops, are both reported; `laminate_depth` is bounded so a
cycle cannot spin.

**The recipe route cannot carry a station.** Discovered by building
it: the first attempt produced a fuselage 3.2 mm long with all ten
formers at x = 0. The recipe was correct - sketch offsets 0.693 to
30.803 cm, and the point coordinates carried them too - but
`solidcraft_import.py:421 sketch_plane` returns `ref['name']` for a
ConstructionPlane and never reads `ref['offset']`, so every sketch
lands on the base plane.

So `planecraft/solidcraft.py` drives the command API directly,
emitting one `construct.plane.offset` per station and sketching on
that. Verified in a 9-line probe before writing it: a sketch on an
offset plane puts its body at the offset.

This is the better division anyway. A FRAME is PlaneCraft's own idea
and `construct.plane.offset` is exactly it, so there is no reason to
launder it through a format that cannot hold it. `build3d.py` keeps
the recipe path for the as-drawn case, where every part is at zero
and the limitation does not bite.

Two smaller decisions worth recording. `apply_airframe` works on a
COPY of the project: placement is PlaneCraft's opinion about a traced
file, and writing planes back would make a tracing tool's file depend
on an assembly decision taken elsewhere. And a part built more than
once becomes one object per placement named `<part>@<frame>`, since
a recipe and a CAD document are both flat lists where the part name
alone would collide.

Not yet done: SolidCraft's own renderer segfaults headless
(`snapshot` exits 139), so the model is verified by `inspect` and
drawn from the measured bodies rather than rendered.

### 16.26  Seeing the model: STL out, render here

SolidCraft 0.30.1 cannot produce a picture in this environment.
`snapshot` segfaults (exit 139, reproducible with and without
`--view`), and `render` fails later with "could not export completed
png: Incorrect function (os error 1)". Both look like the headless
GPU path rather than anything about the model.

The way round it, which is better anyway: `solidcraft-cli run --in
design.solidcraft --out model.stl` writes geometry, and that renders
locally with numpy and a painter's-algorithm fill - no GPU, no
dependency beyond what PageWright already has. The exported STL
reported 21328.8 mm3, matching `inspect`, so the export is faithful.

Worth keeping as the house method for showing a model: it also means
a picture can be produced from any STEP or STL the pipeline touches,
including one that has been through CAD by hand.

### 16.27  Nested parts come off the sheet rotated

The user spotted it in the render: some formers were lying on their
sides. Formers 5, 7 and 10 are printed SIDEWAYS on the parts sheet -
the nester turned them to save balsa, which is ordinary - and
`--as-drawn` faithfully kept that rotation into the model.

Two independent checks agree on which three. Their traced bounding
box is wider than it is tall while every other former is taller than
wide; and comparing each former's traced height against the fuselage
depth read off the side view at its own station, those same three
match on their WIDTH instead. Former 7 settles it visually: "SPAR
POSITION" is printed running vertically down the part.

Note that aspect ratio alone is not the test. Former 5 is a shallow
U - the cockpit former, open at the top - and is genuinely wider than
tall even when upright. The station-depth comparison is the one that
decides.

**The real bug was in PlaneCraft.** `solidcraft.py` read `mirrored`
and never looked at `rotate_deg`, so a rotation set on a placement
was DROPPED without a word. `Build.rotate_deg` has existed since the
model was first written and PageWright's own recipe exporter honours
it; only the command-script path ignored it. Now applied, to the
holes as well as the outline, so a hole keeps its place in the part.

Three tests cover it, each verified against the reverted fix. The
hole one needed a second pass: counting edges passed either way, so
it now checks that the hole's CENTRE moves (x,y) -> (-y,x).

Formers upright, volumes unchanged at 21328.8 mm3 as a rotation
requires, and all ten sections now taller than wide.

The general point for this pipeline: a parts sheet is a nesting, not
an assembly drawing. Orientation on the sheet carries no information
about orientation in the aeroplane, and anything read from it has to
be corrected per part.

### 16.28  The keels, and notches as an orientation check

The user's suggestion: place F1-F3 before chasing the swept wing,
because matching them to the long slots in the formers checks the
orientation rather than assuming it. It worked, and it did more than
intended.

**The notches confirm the rotation of 16.27 independently.** Every
former from 3 to 10 carries two deep slots (~5 mm) on its vertical
centreline, one top and one bottom - the keel slots. Measuring the
mean |x| of those slots, with and without the 90 degree correction:

    former 7:   as drawn 21.3 mm  ->  rotated  0.6 mm
    former 10:  as drawn 12.4 mm  ->  rotated  1.0 mm
    former 5:   as drawn  6.1 mm  ->  rotated  3.6 mm
    former 6:   as drawn  1.8 mm  ->  rotated 17.9 mm   (NOT rotated)

So the three parts that needed turning snap onto the centreline, and
one that did not need it moves off. That is a physical check on an
orientation that had only been inferred from aspect ratio before.

**The keels are sheet profiles on the centre plane.** Confirmed with
the user: F1-F3 are cut from 1/16 in sheet to a side profile, not
square strip, so the traced outline IS the part. They sit on a frame
with base XZ and offset 0 - the fuselage vertical centre plane - and
extrude across their thickness. No new concept was needed; a frame
already expresses this.

Lengths corroborate: F3 is 303.5 mm against a 308 mm fuselage (99%),
and the bottom slot line runs smoothly from former 3 to former 10.

**A second dropped field, same shape as the last.** `solidcraft.py`
ignored `in_plane_mm` exactly as it had ignored `rotate_deg`. A part
is centred on its own centroid, so a 303 mm keel straddled the origin
and floated ahead of the nose. Now applied, and applied AFTER the
rotation so a nudge along the fuselage cannot be swung sideways by it.

Two bugs of one kind in two sessions suggests the script generator
should be checked against `Placement` field by field rather than
feature by feature. Worth doing when the next field is added.

Still inferred, not read off the plan: where F1 and F2 START along
the fuselage. Their lengths and the slot lines pin F3 (full length)
but the other two were placed from the slot pattern, and the airframe
records that in a `note`.

### 16.29  Craft MCP servers: user scope, not per project

Corrected. A project `.mcp.json` was added here registering
solidcraft, vectorcraft and pdfcraft, scoped to this project's
directories. That was the wrong mechanism for this machine and has
been removed.

The Craft apps are registered at USER scope by
`D:\Programs
egister-craft-mcp.ps1`, which is idempotent and adds
every `D:\Programs\<App>\<app>-cli.exe` it finds. A project-level
copy duplicates them, and `claude mcp list` reports it as a
"conflicting scopes" warning for each server, because the endpoints
differ. The script's own comments say to avoid exactly this: it
pushes to $HOME before running so it does not pick up a project
`.mcp.json`.

Available at user scope: solidcraft, solidcraft-live (--connect
127.0.0.1:7878), vectorcraft, pdfcraft, deckcraft, deckcraft-live
(7676, only while the app runs with --control). Never use an app's
own `mcp setup`: it rewrites the whole ~/.claude.json.

What survives from the attempt is the flag knowledge, found by
probing rather than from docs, in case a scoped server is ever
wanted:

  * solidcraft: `--allow-path DIR`, repeatable
  * vectorcraft: `--automation-read-root` / `--automation-write-root`,
    repeatable
  * pdfcraft: the same two flag NAMES but ONE directory each - giving
    either twice fails with "given twice"

Unchanged either way: PlaneCraft still builds through the SolidCraft
CLI, not the MCP server, because a script run is reproducible and
diffable in a way a conversation is not.

### 16.30  Rotate, flip and duplicate a traced polygon

A parts sheet is a nesting (16.27), so a traced outline often does
not sit the way the part does on the aeroplane, and the sheet prints
two of many parts - a left rib and a right one. `core/transform.py`
and five Tools actions put that right at tracing time, where the user
can see the result against the drawing, instead of leaving it as a
placement setting for whatever reads the file later.

Rotation is in QUARTER TURNS, not free angles. A nested part is
turned by a right angle, and a right angle is exact: no rounding
creeps into the traced points, and four turns land exactly where the
part started (a test pins that). A free rotation would need
resampling decisions this does not have to make.

A flip reverses the point ORDER as well as mirroring the coordinates,
because a mirror reverses winding and a contour that silently
inverted its winding would come out inside-out wherever winding is
read. Verified by injecting the omission: the winding test catches it.

Both transform about the outline's own bounding-box centre, so a
part does not wander off the sheet when it is turned, and both carry
holes with their outline.

Duplicate copies the active object as `<name> copy`, offset by a
tenth of its width (at least 10 px) so it is visible rather than
hidden exactly beneath the original. It clears the undo stack, as
`delete_active_object` already does for a structural change.

The user's other suggestion - select several parts and align or snap
them to a 1/16 in grid - is NOT built. It serves re-nesting a sheet
for the cutter, which is the return leg, and there is no modified
model to re-nest yet.

### 16.31  The swept wing needs no sweep: the ribs are streamwise

Measured before building anything, and it cancels the work that was
queued. A Hough scan of the wing plan at 300 dpi finds two families
of line:

    ribs          89.68 deg   87 segments,  31185 px
    LE/TE/spar   146.50 deg  142 segments,  84115 px

The ribs sit **0.32 degrees off vertical** - they run STREAMWISE,
parallel to the fuselage centreline, not perpendicular to the sweep.
Only the leading edge, trailing edge and spar are swept, at 33.5
degrees. The drawing says as much once read properly: ribs A..E and
R1..R3 are all parallel to each other.

So a rib is a plain XZ offset after all. No rotation, no oriented
frame, no planform polygon needed to place them - the frame
machinery from §16.16 already covers it, and the `Oriented` frame
variant stays unused for now.

What the planform polygon WOULD still be good for is the structure
the plan draws but no polygon exists for: `1/8 SQ LEADING EDGE`,
`1/8 x 1/2 TRAILING EDGE`, `SPAR 1/16 x 3/16`. Those are strip stock
following the 33.5 degree sweep, and they are the case that needs a
path rather than a station. Left for when they are wanted.

Rib stations, from paired lines 1/16 in apart as on the fuselage:
**0, +-21, +-45, +-82, +-102 mm** from the centreline, five per side
counting the root.

Not settled: which rib letter sits at which station. The traced
chords taper cleanly (A 70.5, B 66.0, C 54.8, D 43.8 mm) so the
inboard-to-outboard ORDER is A B C D E, but measuring the wing's
chord at each station does not separate them - the column scan picks
up the whole outline including the swept trailing edge, giving 67,
72, 64, 63, 62 mm, which does not taper. That needs reading off the
plan. **E is also not traced yet** - it is the tip rib.

### 16.32  The wing placed: stations read off the plan's own arrows

Rib E and the F5 fuselage-side pieces traced (35 parts), stock
assigned by the same bottom-sheet rule, and the wing placed. 29
placements: 13 fuselage plus 8 ribs on each side.

Stations came from the leader arrows, read at 2x on two crops rather
than inferred:

    A  22.0    B  45.0    R1  63.5    C  82.5
    R2 102.0   D 122.5    R3 141.0    E 160.5   mm from the centreline

A sits at the wing ROOT, just outside the fuselage (half-width 26.8
mm), not on the centreline - the arithmetic rules out a root rib at
zero. R1..R3 INTERLEAVE between the full ribs: they are the short
part-ribs forward of the spar, which is why 8 ribs need 8 stations
rather than 5.

An earlier scan found only 4 stations per side because one narrow
band missed them. Scanning several bands and keeping what appears in
two or more found all 8 - a swept wing puts each rib at a different
height in the image, so a single band cannot see them all.

Built: 984 commands, 84 steps, span 322.6 mm (12.70 in) against the
plan's stated 13 1/4 in, the difference being the wingtip blocks
beyond rib E. Verified from the STL: ribs at +-22 through +-160.5,
every one 1.6 mm thick, symmetric.

**The sweep, measured at the third attempt.** Two column scans
failed the same way: at a rib's station they pick up whatever long
swept edge crosses it, returning a near-constant -26 mm and then
-10 mm instead of a progression. The edge is one long straight line,
so the third attempt fit it AS a line - Hough segments in the swept
family (130..165 deg), restricted to the right wing outboard of the
fuselage. Three independent segments agree:

    leading edge row 2339 at span +22 mm, 1061 at +160.5 mm
    -> 0.7813 mm aft per mm of span (38.0 deg)

Applied as `in_plane_mm` per rib, measured from the root station.
Verified in the solid: ribs step aft 18.6, 50.9, 82.2, 91.2 mm as
they go outboard, and the overlay puts every rib on its drawn
counterpart on both wings.

The lesson repeats 16.21's: a column scan reads whatever crosses the
column. Where the thing being measured is a LINE, fit the line.

**An engrave layer is wanted** (user, this session). The F5 pieces
carry a dashed airfoil outline showing where the wing sits, and the
printwood carries part numbers; neither is a cut or a hole. Decided:
a THIRD CONTOUR ROLE, `ROLE_ENGRAVE` beside outer and hole, so the
geometry travels with its part through the file format, placement and
re-nesting. `role` is already the mechanism and about 14 sites
consume it. Not built - there is no cut file to produce yet.

### 16.33  The wing positions go out as an SVG to be dragged by hand

Six attempts to read the ribs' chordwise position off the plan gave
six answers. The failures were all the same kind - picking the wrong
feature out of a dense 1952 drawing:

  * a Hough fit of the "swept family" found the TRAILING edge, and it
    was used as the leading edge, putting every rib 9.7 mm too far
    aft. That is the error the user saw as rib A being "cut off".
  * two column scans returned a near-constant offset instead of a
    progression, because at a rib's station the column crosses the
    long swept edges.
  * a stipple-density scan found bands that fit no straight line
    (residuals to 438 px), so they were not one feature.
  * the two rows finally picked were 8.9 mm apart - two edges of the
    same 1/8 in strip, not the LE and TE of a 70.5 mm rib.

What IS settled, by following each circled letter's own leader arrow:
the spanwise stations (A 23.2, B 45.4, C 86.5 mm measured against
22, 45, 82.5 placed) and the sweep slope, 0.7813 mm aft per mm of
span, which lands correctly at the tip when re-anchored.

So the chordwise anchor goes out to a person. `wing_svg.write_svg`
writes one wing with the plan scan underneath and each rib as its own
`<g id="rib-NAME">`; a drag in Inkscape or VectorCraft rewrites that
group's `transform` and nothing else moves. `read_svg` reads the
translations back. Verified by round trip, and by opening the file in
VectorCraft.

Two things the file needed that are easy to miss: an `<image>` with
no width and height renders as nothing, and the `inkscape:` and
`sodipodi:` prefixes must have their namespaces declared or the file
is not well-formed XML. Both are covered by tests.

The division is the useful part. Measuring a POSITION on a scan is
something a person does in a second and a column scan gets wrong six
times; the machine's job is to carry that number into the model
exactly, and to make the hand edit cheap to read back.

### 16.34  The hand-placed wing comes back

The user dragged all eight ribs onto the plan in the SVG, flipping
and rotating some, and reported the step as easy - which it was: six
automated attempts had failed at the same job.

**Reading only `translate` stopped working immediately.** An editor
writes `matrix(0,1,1,0,...)` or `rotate(a,cx,cy)` the moment a part
is flipped or turned, and five of the eight came back that way. So
`read_svg` now resolves the whole transform list to a 2x3 matrix and
applies it: what comes back is where the geometry ENDED UP, whatever
was used to put it there. That is strictly better than parsing each
form, because it cannot be surprised by one it has not met.

**I had the plan's orientation backwards**, and checked before acting
on it rather than reasoning from the numbers: in this crop the
trailing edge is at the TOP and the leading edge at the bottom, so a
rib's y DECREASES going outboard. The "wrong direction" the numbers
seemed to show was my own mistake.

The hand placement is self-consistent to **1.92 mm** across all eight
ribs (a straight-line fit to the leading edges), and gives 0.7503 mm
aft per mm of span against the 0.7813 measured from the scan. The
hand figure is the one to trust.

Applied as `in_plane_mm` and rebuilt: ribs step aft 0 to 107 mm from
the root, and the plan view now shows a swept wing.

**Shape and placement go to different files**, as the user chose: a
moved vertex is SHAPE and belongs on the parts sheet, while a drag,
flip or turn is PLACEMENT and belongs in the airframe. A flip stays
OUT of the traced outline, which must keep matching the printwood
for the cutter. `compare()` reports both, and found no shape change
this time - the user said they left the points alone, and the chords
agree to within 0.15 mm.

Wanted later, recorded not built: editing the points in this step
too - align a vertex vertically or horizontally, add or delete one.
Smoothing to splines is explicitly deferred, the user noting that
splines do not always translate well.

### 16.35  Former orientation: five corrections, found by eye

The user suspected the formers needed rotations too, and was right.
Drawing all ten as placed, with UP marked, showed it at a glance -
former 5's cockpit opening faced RIGHT, and four others sat upside
down.

Corrections: 3, 7, 8 and 10 turned 180 degrees; 5 turned 90 CCW,
which takes it from 90 to 0. Final rotate_deg: 3=180, 5=0, 7=270,
8=180, 10=270.

**"Flip" was ambiguous and worth asking about.** These sections are
nearly symmetric left-to-right, so a mirror changes almost nothing
while a 180 degree turn genuinely inverts them - the wide end moves
from bottom to top. The user meant the turn. Showing the three
options side by side made the question answerable in a glance rather
than in prose.

**Why the earlier checks missed it.** §16.28 verified the rotations
by the keel slots' mean |x|, and §16.27 by aspect ratio. Both are
SYMMETRIC UNDER A 180 DEGREE TURN, so a former could be upside down
and pass each one. A check that cannot distinguish the error it is
asked about proves nothing, however good the number looks.

Former 5 independently confirms the result: the four-way view showed
rot 0 puts the cockpit U up and the keel slot at the bottom, and
90 CCW from the stored 90 arrives at exactly that.

What a shape check CAN see, and what it cannot: the slots at +-12 to
16 mm on formers 3 and 4 are longeron notches round the rim, not
keel slots, so a mean-|x| over every deep notch is diluted by them.
Only the slots within about 6 mm of the centreline are keels.

### 16.36  The keels get the same SVG treatment

F1, F2 and F3 were placed from inferred spans (16.28), so they go
through the hand-placement step that worked for the wing.

Two differences from the ribs, both now options on `write_svg`:

  * `parts={"F1","F2","F3"}` names what to draw. The keels share ONE
    frame (Keel-centre) rather than having one each, so there is no
    "-R"/"-L" suffix to select on.
  * `upright=True` draws a part as traced rather than turned a
    quarter. A keel IS a side profile; a rib is a section seen
    edge-on. Turning the keel would lay it on its side.

The drawing is the fuselage side view, 370 x 66 mm, with model X
running along it - conveniently X = 0 falls at the crop's left edge.
The vertical datum is approximate: the formers' ink middles scatter
over rows 398..564, so Z = 0 was taken as their mean, row 355 of the
crop. That is a starting point to drag from, not a measurement, and
it does not need to be better than that.

Opening it showed F1 close to its drawn position and F3 well aft of
the keel line, which is the error 16.28 recorded as inferred.

### 16.37  Keels placed, and T3 is a third orientation

All three keels came back from the SVG with a small rotation, which
decomposes cleanly from the transform matrix: F1 -4.94, F2 +1.02,
F3 -1.34 degrees, no mirror, scale exactly 1.000. They follow the
fuselage taper rather than lying level, which is why the inferred
placement of 16.28 never looked right.

Placed: F1 at x 11.5 z +19.7, F2 at x 137.9 z +22.1, F3 at x 11.5
z -14.6 - two above the centreline and one below, as the plan draws
them. Lengths survive the round trip (50.0, 202.2, 303.5 mm against
the traced 50.0, 202.2, 303.5).

**A `compare()` limitation, found in use.** It reported
`shape_changed` for all three, because it measures chord along Y -
right for a rib, wrong for an `upright` part whose length runs along
X. The dimensions were fine; the metric was not. Worth fixing when
shape write-back is built, since that is when it will matter.

**T3 is a third orientation.** The side view shows it running
HORIZONTALLY across the tail, behind former 10, carrying the
stabilizer - so it lies in XY, where every part so far has been YZ
(formers) or XZ (ribs and keels). `BasePlane::XY` already exists and
the frame machinery covers it, but placing T3 needs a view that
shows a horizontal tail part, which neither the side view nor the
wing plan does. Deferred, as the user suggested.

Unplaced so far: 14 of 35 parts - T3, T4, the fin, rudder, both
stabilizer halves, F4, F6, S1, S4, W1, W2, W3. Several of those are
tail surfaces that will want the same XY treatment.

## §16.38  Two sign errors, and why neither showed

The keels went into the model at the right X and the wrong Z, and
the render looked plausible enough to pass. Two independent faults,
both about which way "up" is.

**The SVG datum.** `write_svg` emits `translate(span, -z)`, and
nothing inverted that on the way back: each session read the
transforms by hand and decided the sign from what looked right.
Inkscape then shifted every transform by 30.06 mm on save, which no
reconstruction from the geometry can detect. Rebuilding a position
from the bounding box made it worse, not better - a rotated part's
box moves relative to its centroid, so the implied datum scattered
over 7.9 mm across three parts that shared one.

Fixed by reading the group's TRANSLATION, which is the number the
editor actually wrote, and by having `write_svg` record the datum in
the file as a `z-datum` marker. The marker is geometry inside the
same layer, so an editor that shifts the parts shifts it too and the
offset cancels. `placements_from_svg` reads it, falling back to 0.

**The plane's own axis.** Measured, not assumed: a line from sketch
local y 0 to +50 on SolidCraft's XZ plane comes out spanning world Z
0 to -50. Local +y is world -Z there. Every XZ part was therefore
built mirrored about the centreline - all three keels and all 16
wing ribs.

The ribs hid it completely. An aerofoil section straddles its chord
line, so mirroring one leaves it looking like an aerofoil, just
upside down; and the wing is roughly symmetric top to bottom at this
scale. Only the keels, which sit well off the centreline, made it
visible - and only once their heights were right, because the first
fault was putting them in the wrong place anyway. Two bugs in series,
where fixing one did not reveal the other until both were understood.

Now `Y_IS_FLIPPED` on the base plane, applied last, to the finished
points: the plane's axis direction is not a property of the part or
of its placement, it is how the sketch sits in the world.

**What this says about the test suite.** An existing test,
`test_an_in_plane_offset_reaches_the_sketch`, FAILED when the axis
was corrected - it asserted the raw sign of a sketch coordinate and
so had pinned down the wrong convention as a side effect of checking
something else. It now asserts the offset as a displacement, which is
what it was written to check.

Each new test was checked by reintroducing the bug and confirming it
fails. The first version of the datum test did not: it shifted the
shared parent layer, which cancels whether or not the code is right.
It now shifts each part's own transform, as the editor did.

Three sign bugs in this project so far (mirrored formers, flipped
keels, flipped XZ parts) and the lesson is the same each time: a
symmetric object cannot testify about its own orientation. Prefer an
asymmetric witness, and assert the thing that is true in the world
rather than the intermediate that happens to produce it.

## §16.39  The former plane convention, checked

Prompted by §16.38: three sign bugs in a row, so the formers' own
plane deserved the same treatment rather than an assumption that it
was fine because the formers looked right.

**Measured with an asymmetric witness.** A box probe cannot answer
this - mirrored or not, its extents are identical. An L (local x to
40, local y to 60, with the long leg at LOW x and the foot at LOW y)
pins down both axes AND their direction:

    plane  normal  local x ->  local y ->
    YZ     X       +Y          +Z
    XY     Z       +X          +Y
    XZ     Y       +X          -Z

Handedness checked separately: the long leg sits at the low local-x
end on all three planes, so there is no x flip anywhere, and only XZ
puts the foot at the far end in y. `Y_IS_FLIPPED` is therefore right
as written - XZ alone - and the formers need no change. XY, which
the tail surfaces will use, is unflipped.

**Why the formers could not have told us themselves.** Six of the
ten are near-symmetric top to bottom (ratio within 0.03 of 0.50);
only 1, 3, 4 and 5 are asymmetric enough to testify. This is the
§16.38 lesson again, and it is why the convention was probed with a
deliberately asymmetric shape instead of being read off the model.

**An unresolved placement question, kept separate from the above.**
Checking the formers against the keels showed F3's top edge at -1.67
while the former bottoms run -11.8 to -24.3, so the strip crosses
the formers rather than running along their lower edges.

Two things are established. F3's traced curve DOES match the
fuselage: the offset between its centreline and the former bottoms
is constant to 4.2 mm over nine formers across 300 mm, so the part
is right and at most a single shift is wrong. And former 5 is a real
outlier - 8 mm off that constant - which is worth a look on its own;
it is a genuinely smaller former (half-depth 11-13 mm against 20-27
for its neighbours) rather than a misplacement, but it was also the
one rotated 90 degrees in §16.35.

What is NOT established is whether a shift is wanted at all. An
inferred correction came out at -10.15 mm, but the SVG edit moved F3
by -146 mm along the fuselage and only +2.9 mm in height, made
against the plan scan - a 10 mm error in height would have been
visible during that drag. Reading the plan settles that F3 is the
bottom keel and that the shaded strip is the fuselage skin edge, so
sitting below the formers is right in principle; it does not settle
the exact amount, and a column scan of the side view is as
unreliable here as it was for the rib positions (§16.30).

So this goes back through the SVG step, where a person can see it,
rather than being closed with a number the machine inferred. Left as
built until then: the error is a few millimetres of placement on one
part, not a convention error, and the convention was the question.

## §16.40  The keel SVG, second pass

Regenerated for F3 (§16.39). Three fixes, each found by checking the
drawing against the model rather than by looking at it.

**A reference layer.** `write_svg(reference={...})` draws already-
placed parts as locked outlines to judge against - here the ten
formers, as vertical bars showing their depth at their own stations.
It is the MODEL's answer rather than the scan's, so a part can be
lined up against what is actually built even where the drawing is
too dense to read reliably (§16.30, §16.39).

Two bugs in that layer, both caught by comparing the bars with the
built STL rather than by eye:

  * Drawn straight from the traced contour, every bar came out
    upside down - the sheet's y runs the other way and five formers
    carry a rotation (§16.35). It now goes through the same
    `_outline_mm` the builder uses, so a bar describes the part as
    PLACED, not as it sits on the printwood.
  * Drawn at `frame_offset_mm`, the two nose formers landed on top
    of each other: a lamination shares its base part's frame but
    stands one thickness along. It now uses the resolved
    `offset_mm`. A reference line in the wrong place is worse than
    none, because it is there to be trusted.

**The parts were drawn flat.** `write_svg` emitted only a translate,
so a second pass over the same parts began by throwing away the
angles the first pass established - silently, since a keel lying
flat still looks like a keel. It now writes the placement's
`rotate_deg` too.

That immediately exposed the matching reader bug: SVG y runs down,
so the drawing's angle is the model's negated, and `read` returned
+4.94 for a part placed at -4.94. Latent until now only because
every angle so far had been read off by hand. Both legs now agree
and the round trip is exact in position AND angle.

`test_a_rotation_is_read_without_moving_the_part` had to change: it
asserted the raw SVG angle, so it pinned down the drawing's sign as
a side effect of checking something else - the same flaw as
`test_an_in_plane_offset_reaches_the_sketch` in §16.38. It now
asserts the round trip, which is what the code must guarantee.

**What the drawing shows.** With the rotations drawn, F1 and F2 sit
on their keel lines and F3 tracks the plan's bottom keel closely for
most of its length, diverging toward the tail. So the §16.39
correction of -10.15 mm was wrong in kind as well as in size: F3
wants a small rotation, not a shift, and the flat rendering had
exaggerated the error. Left for the hand-placement pass, which is
the point of the step.

Datum 30.0387 mm, from the crop geometry (row 355 of 780 at
66 mm tall) and agreeing with the 30.0567 measured back out of the
first edited file.

## 16.41 The second keel pass, and a third sign error

The edited file came back as `keels_side2-updated.svg`. Reading it
took four wrong turns before one right one, and the wrong turns are
the useful part of the record.

**The reader was right; I doubted it.** `placements_from_svg` reads a
group's translation, and the edited file no longer has one: Inkscape
baked the original transform into the path coordinates and left only
`rotate(a,cx,cy)`, whose translation component is an artifact of the
rotation centre. That is a real hazard, and it produced numbers that
looked plausible. But the numbers were also *correct*, and three
attempts to re-derive them from the geometry disagreed with each
other before one succeeded and confirmed the reader to the last
digit. The geometry is the arbiter; reasoning about conventions is
not.

What settled it: fit the edited contour onto the TRACED contour -
the shape `write_svg` draws from - over every cyclic alignment and
both directions, since an editor may re-emit a closed path from a
different start node. All three keels fit at **rms 4e-5 mm**, which
is proof rather than agreement.

**The parser could not read the file it was written for.**
`_path_points` treated every command as absolute, with a docstring
saying "which is what `write_svg` emits" - and that was exactly the
problem: the file that comes BACK is written by Inkscape, which
switches to relative commands partway through. F3 returned as
`M ...absolute... l 6.0131,0.626 ...`, so its whole lower edge
landed somewhere else and the part read 23 mm out of shape while its
upper edge still parsed. Several steps of analysis were spent on
"what did the user reshape" before looking at the raw `d`. H and V
are now read too, which the reference bars need.

**Every angle changed sign, and the edit was real.** F1 -4.94 to
+4.78, F2 +1.02 to -0.90, F3 -1.34 to +1.43. Three parts flipping
when one was adjusted looked like a convention bug. The witness that
settled it: each keel's own long axis, as drawn, in both files. The
drawn turn matches the turn implied by the two placements to
**0.0003 deg** for all three, so the parts really turned. The
convention held.

**The third sign error.** `_outline_mm` applies `shift_mm` and then
`flip_y`, so on a flipped plane a placement's height was negated:
offset z = +10 built the part at z = -10. Moving the flip before the
shift fixed the offset and broke the part, because the flip is not
there to correct the placement - it compensates for the PLANE.
MEASURED with an asymmetric L probe: a sketch spanning local y 10..30
on XZ builds at world Z -30..-10. So the whole sketch, part and
placement together, must be negated, and the original order was
right. The tests now pin down the ORDER, not just the presence, of
the flip: both wrong orderings fail.

`test_a_part_above_the_centreline_is_built_above_it` was changed
twice in the course of this - once wrongly. It asserts the emitted
sketch y is -20 for a part placed 20 mm up, which looks like
asserting an intermediate and is not: on a flipped plane -20 IS
20 mm up in the world. The docstring now says so, with the
measurement.

**One placement, two origins (open).** `write_svg` draws each part
from its bounding-box MIN CORNER; the builder centres it on its
CENTROID. The same numbers therefore mean two different points, so a
position read off the drawing builds half the part's length out in x
(F3 by 146 mm) and a part-dependent amount out in z. Recorded as
`test_the_drawing_and_the_build_place_the_same_point`, a **strict**
xfail - fixing it moves the WING path too, since the rib tests assert
the bbox-corner answer, and that is a change to make deliberately
rather than in passing. Until then the keel offsets are SOLVED
numerically against `_outline_mm` rather than written from the
drawing: two probes give the gain and intercept, the third confirms
at 0.00000.

Verified in the BUILT STL, not the script: all three keels match the
drawing's x and z extents to 0.001 mm.

## 16.42 The green bars become input

The reference bars were output only - drawn from the formers'
stations so a keel could be judged against them - which meant
dragging one said nothing and the file could not report it. On this
pass **seven of the ten crossed over**, former 8's bar landing at
x 45.7 instead of 221.7, with 3/2, 4/5 and 6/7 transposed.

`stations_from_svg` now reads them back and two checks guard the
result, because they fail in different ways:

- `check_stations` compares each bar's DEPTH with the depth it was
  drawn with. A bar's length is its former's depth and dragging does
  not change it, so this catches a bar that is no longer the part its
  id claims.
- `check_order` compares the sequence. Two bars dropped on each
  other's stations each keep their own length, so the depth check
  passes while both are wrong - that is the case that got through
  here, and only the order gives it away.

On the real file: depths match to 0.000 for all ten (nothing was
reshaped), and the order check reports 2,3,4,5,6,7,8. So the pass is
reported, not applied.

**Former 5 confirmed the datum.** Its bar is 24.13 mm deep against
42-53 for its neighbours, and it was placed with its bottom at
**z = 0.379 mm** - on the datum line. The user's explanation is that
former 5 rests on the cockpit floor, which is where the datum was
drawn. An independent check on both the datum and the depths, from a
part that is distinctive enough to testify.

## 16.43 Unlocking the bars

Reading the bars back was only half of "make the bars draggable
input": `write_svg` still wrote the reference layer
`sodipodi:insensitive="true"`, so the next file handed over would
have had bars that could not be grabbed - a reader with nothing to
read.

The lock was right while the bars were output: it stopped a stray
click moving the thing being measured against. It is wrong now that
dragging one *means* something, and the protection it gave has been
replaced by something better - `check_stations` catches a bar that
is no longer its own part, `check_order` catches two bars dropped on
each other's stations. A guard that reports what moved beats one
that forbids moving.

The plan scan underneath **stays locked**, and the test asserts both
halves together: unlocking everything would satisfy "the bars are
draggable" on its own, and a drag that took the tracing frame with
it would put every part wrong at once.

`keels_side3.svg` is the regenerated file - same scan, origin, size
and datum as `keels_side2.svg`, so it overlays the old one exactly;
the keels move to the outline layer now that they are placed, and
the ten former bars are what gets dragged. It round-trips: written,
then read back through `stations_from_svg` as ten bars in order,
none crossed, former 5 at 24.13 mm.

Note that the keels are in the `ribs` layer and so are draggable
too. Deliberate: they are placed, but fitting the formers may well
want a keel nudged, and locking them would be a guess.

## 16.44 One placement, one point

The open xfail is fixed. It was **two** bugs, not one, and the
second was hiding behind my own description of the first.

**The origin.** `write_svg` shifted each part to its bounding-box
min corner; the builder centres on the centroid. Same numbers, two
points.

**The flip.** `_outline_mm` negates the whole sketch on a flipped
plane (XZ); `write_svg` did not. So on XZ the drawing showed every
part mirrored about the datum. I had recorded this in the xfail as
"a part-dependent amount out in z", which sounded like a second
origin effect and was actually a sign - and because the phrase was
vague, it stopped me looking.

**The fix is not more arithmetic.** `write_svg` now calls
`_outline_mm` - the builder's own function - with zero shift and
zero angle, and uses the shape that comes back. Two conventions
cannot be kept in step by hand, which is the whole history of this
bug; now there is one, and the drawing code cannot drift from the
builder because it has no arithmetic of its own to drift with.

Model z grows up and SVG y grows down, so there is exactly ONE
negation, applied in one place, to the shape and the position
together.

**The plane is now recorded in the file** (`data-plane` on each
group), for the same reason `z-datum` is: the reader cannot recover
it from geometry. A part 12 mm above the datum and one 12 mm below
look identical to a reader that does not know which way its plane
runs. A file without the attribute reads as unflipped, which is what
every earlier file actually was for YZ and XY.

### The consequence I nearly missed

The stored keel heights were **solved against the broken drawing**.
Last session I verified "the drawing matches the STL to 0.001 mm" -
true, but it matched because the drawing's sign error and the solved
offsets cancelled. Fix the drawing and the same numbers build
mirrored about the datum.

So they were re-solved against the corrected convention and checked
against the STL-verified extents:

| part | was | now | built z |
|---|---|---|---|
| F1 | 19.989 | **-19.088** | 14.169..24.908 |
| F2 | 21.741 | **-22.238** | 17.939..26.040 |
| F3 | -21.335 | **13.753** | -28.663..-6.425 |

They are **not** negations of the old values - each part's centroid
sits differently, so negating by hand would have been wrong for all
three. Solved numerically, verified to 0.001 mm.

**The lesson, and it is the same one as last time:** a verification
that compares two things which share a fault will pass. The STL
check was circular in a way I did not see because both sides came
through the same wrong convention. What broke the circle was
comparing the drawing against the BUILDER'S OWN function rather than
against another thing I had written.

All four halves of the fix are mutation-tested: the corner origin,
the missing shape flip, the missing placement flip, and a reader
that forgets to undo it. The origin mutation fails on the x
assertion and the flip mutations on the z assertion, so the test
distinguishes them rather than catching both by luck.

## 16.45 Closing along contours

A printwood sheet defeated `find_parts` completely: 9 parts found,
none of them formers. The reason turned out to be worth a feature.

The formers are closed C-shaped rings, but their inner curve is
drawn **dashed** - a drawing convention, not a scan fault - so the
ring leaks out through the dashes and the flood never walls it in.
`find_parts` bridges breaks with a SQUARE morphological close, and
here that cannot work:

| distance | size |
|---|---|
| dash gap in the inner curve | **19 px** |
| smallest lane between adjacent formers | **11 px** |

**The gap to bridge is wider than the gap that must stay open.**
Any square kernel big enough to seal a ring has already welded it
to its neighbour: measured, the formers block goes from 33 ink
components at 0.3 mm, to 7 at 1.2 mm, to 1 at 2.4 mm.

A dash and a lane differ in DIRECTION, though - the dash lies along
the curve, the lane across it. `close_along_contours` estimates
each ink pixel's local line direction from the structure tensor,
bins it, and dilates each bin only along its own direction. A pixel
on a north-south curve reaches north-south, towards the next dash,
and never east-west towards its neighbour.

On the real sheet, through the shipped API:

    along_contours=False:  1 part,  0 formers
    along_contours=True : 20 parts, 4 formers

**The "6 formers" first recorded here was wrong.** It counted
bounding boxes in the formers' region without checking that each
held ONE part; re-checked with a one-seed-per-candidate test, that
setting gives zero distinct formers - every candidate was a welded
group. A sweep of the reach (9..45 px) and the direction bins
(12..36) puts the real best at **4 clean formers** (F10, F9, F8,
F1) at reach 15-17. Still a real gain over the square close's
zero, and 20 parts against 1, but the headline number was wrong
because I counted detections without testing that a detection was
one part.

The four that come out cleanly follow their rings through every
notch.

### Where it stops

The remaining six weld at every setting. The pair-gap between F7
and F6 is 82 px at the waist, so the merge is not happening where
it was first measured; scanning every row finds the real
constraint, a **4 px** lane at the top of the arch, where two
nested C-shapes converge. Against a 17 px dash that cannot be
bridged.

Finer direction bins do not help, and the reason is the useful
part: at the convergence the two curves run nearly PARALLEL, so a
bridge along one is also along the other and direction stops
discriminating. Where two parts run parallel a few pixels apart,
no local operator can know which curve a pixel belongs to -
separating them needs a method that tracks a contour as a
connected path, or a human seed.

It is **off by default**: the square close is right for an ordinary
sheet and cheaper, and existing callers must not change.

### What it took to get there

Seven attempts at tracing this sheet by other means first - per-part
windows, lane walls, a colour watershed, a distance-transform
watershed, per-part seal kernels - all of which clipped the parts.
The lesson is in the shape of the failure: **no straight separator
exists between two nested C-arches**, because one's arch overlaps
the other's waist in x. Every windowing scheme was an attempt to
find an x that does not exist.

What finally worked attacked the SEAL rather than the separator,
and needed no separator at all.

**And the diagnostic that would have saved most of it:** filling one
traced region and looking at it showed the answer in a glance, after
measurements ("4-8 mm wide") had said only that something was wrong.
That was attempt six; it should have been attempt two.

## 16.46 A finer step, and what is too wide to snap

Two changes to the notch cleaner, both from the Pogo formers.

**The step is 1/32 in, not 1/16** - although the stock is 1/16 in
throughout. The sizes that appear on a sheet step in thirty-seconds
because a notch is often SHARED between two parts that each carry
half of its width.

The Pogo formers are the case in point: each drawn "former" is a
HALF former, a left and a right meeting at the centreline, and each
carries a 1/32 in notch there so the two together make the 1/16 in
slot the crutch keel passes through. Measured on the ten of them,
the short axis edges land overwhelmingly on 2.0 steps (1/16 in, the
full-width notches) with one or two at 1.0 step, and every one of
those 1/32 in edges sits at the bounding box extreme - the mating
centreline, not the middle of the part.

So the step is a WIDTH fact about shared notches. An earlier version
of this section said it was a DEPTH fact about cross-lapping ("the
two halve into each other"); the constant is unchanged but the
reason was wrong. Notch DEPTH was measured separately on the 27 keel
notches and runs 4-17 px, median 11 px (0.055 in) - about a full
1/16 in, the thickness of the former passing through.

The cost is real and worth stating: halving the step also halves
the tolerance clamp, from 0.78 mm to 0.39 mm (3.1 px on a 200 dpi
scan), so fewer edges qualify. On the ten Pogo formers the snap
count went 110 -> 103 while the worst move fell 0.73 -> 0.59 mm.
Less is snapped, and what is snapped is moved less.

**A gap wider than four steps is not snapped.** A notch wall has
its partner a stick's width away; a joint line, a keel seat or a
part's own depth stands well clear of anything, and its position is
whatever the design says. Measured: F8's joint edge sat at 5.59
steps of 1/16 in and F6's keel seat at 5.74 - between multiples and
no better on 3/32 or 1/8 - and the snap moved them 0.18 and
0.49 mm for nothing.

Such a line is still SQUARED - it ought to be straight - but it is
left where it lies.

### The rule is about the GAP, not the edge

Three wrong versions before the right one, and the mistake is
instructive. The obvious reading of "don't snap edges longer than
four steps" is to measure each EDGE. But a notch 1.4 mm wide and
8 mm deep has two 8 mm walls, and those walls are exactly what
define the 1.4 mm width worth snapping. Judging them by their own
length pins them and kills the snap that matters - which is what
the first implementation did, snapping every test rectangle's depth
and pinning its width.

What marks a structural line is the distance to its nearest
NEIGHBOURING line, not its own extent. The final rule is three
lines in the spacing pass and needs no per-edge bookkeeping at all.

(A fourth wrong version measured the edge's length along the axis
it PINS rather than the way it runs - those are perpendicular, so
every rectangle came out backwards.)

Mutations covered: the step reverted to 1/16, the gap rule
disabled, and the gap rule inverted.

## 16.47  A plan-tracing project is a KiCad project (2026-11-22)

Robert's framing, and it reorganises what the plan-view work is for.

A KiCad project holds two views of one component - a schematic
symbol and a PCB footprint - and joins them by a **reference
designator**, R1 or C3, never by geometry. The netlist is the
contract between the views.

A model plan is the same shape of thing. The **printwood** is the
flat outline to cut; the **assembly view** is the same part pinned
where it belongs. The join is the part number, and a plan's own
numbering already is a refdes scheme: `R<n>` ribs, `F<n>` formers,
`S<n>` stabiliser ribs, `V<n>`/`H<n>` tail surfaces - class letter
plus instance number, the same convention.

### Why this matters now

`core/crosscheck.py` was built to compare two drawings of one part,
and its fallback is to match them by size and shape. That fallback
cannot work here, for a reason measured rather than guessed: an
assembly view **does not decompose into parts at all**. `find_parts`
looks for enclosed regions, and in a wing view the enclosed regions
are the BAYS BETWEEN the ribs. The ribs themselves are lines. Run on
p16 it returns wing bays and fuselage bays, so there is frequently no
plan-view outline to compare a printwood outline against, and better
shape matching will not conjure one.

### The annotation layer (pinned, not built)

What is needed is a layer over the plan carrying a refdes per
feature, each with its **provenance**:

  * read by OCR,
  * an OCR read corrected by the user,
  * asserted by the user outright.

Provenance has to be stored, not just the string. A refdes the user
typed should outrank one a recogniser guessed, and OCR is not
dependable on these sheets - whole-page OCR found R1-R4 on the
printwood and nothing on the plans, while the same pages tiled and
upscaled found F8/H2/V3 and lost the R's. A layer that cannot say
where a label came from cannot be trusted to resolve that.

That layer is the netlist equivalent: the thing that asserts *this
outline on the printwood and that member in the wing view are one
part*. Once it exists, `compare` has something to compare, and the
station geometry already extractable without labels (formers show as
pairs of lines 1.52-1.65 mm apart, the 1/16 in stock seen edge-on,
measured five times independently) becomes a check on the parts it
names rather than an anonymous row of numbers.

## 16.48  The printwood is an OUTPUT, not an input (2026-11-22)

Robert's correction, and it inverts the pipeline. Continuing the
KiCad analogy of 16.47: I had been treating the printwood as the
schematic - the authoritative source every other view is checked
against - and the plan as a second opinion. That is backwards.

**The printwood is the PCB layout.** It is a *generated* artifact:
a nesting, chosen for material efficiency, regenerable whenever the
design changes. 16.27 already says as much ("a parts sheet is a
nesting, not an assembly drawing") but the pipeline did not act on
it. The **plan is the schematic** - the design the parts come from.

And many plans ship with no printwood at all. The user then has only
outlines of ribs, formers and tail parts on the plan, traces those,
and **generates** a printwood. `core/nesting.py` already does the
generating; what is missing is tracing parts out of a plan.

### What a plan view actually carries, measured on p16

Recoverable from the wing plan view alone:

  * **Rib stations.** Three bays measured 34.06, 34.29 and 34.06 mm -
    agreeing to 0.23 mm, so this is solid. (1.341-1.350 in, i.e.
    1-3/8 in nominal.)
  * **Chord** at each station, and the planform including the swept
    tip.
  * **Spar position** - the long member crossing every rib - and the
    leading and trailing edges.
  * **Stock sizes, in words:** "Leading Edge: 1/16in square hard
    balsa", "Spar: 1/16in square balsa".
  * **Assembly facts in words:** "leave stubs on LE and TE to plug in
    to fuselage", "to set proper dihedral (7 deg) root rib needs to
    be slanted IN".

NOT recoverable: **the airfoil section**. A plan view is a projection
from above, so the rib's camber, thickness and flat bottom are simply
not in it, and this plan draws no section anywhere - checked on both
wing panels. The section has to come from a drawn section, a named
airfoil, or the printwood.

### What this means for the pipeline

The dependency runs plan -> parts -> nesting -> printwood, and the
part outlines are the scarce thing. Where a plan gives an outline
(formers in a side view are often drawn full-size), trace it. Where
it gives only a station and a chord, the SECTION must be supplied -
inferred from a drawn airfoil, taken from a named one, or asked for.

That is also why the annotation layer of 16.47 earns its keep twice
over: with no printwood there is no second drawing to match against,
so a refdes cannot be recovered by comparing shapes at all. It has to
be read, or corrected, or asserted.

## 16.49  Page stitching: placed by hand, checked across the seam (2026-11-26)

Built from `REQUEST-PageStitching.md`. Two page images become one
sheet: page B is placed in page A's frame by an optional quarter turn
on either page, a small rotation of B and an offset, and the joined
image is written with a `.stitch.json` beside it.

**The placement is given, never searched for.** The Pogo notes
(`OwlRacer/3DModels/PLAN_NOTES.md`) settle this. Eight automatic
attempts converged on dx = 1329, the best pixel match and a whole
former bay out. What found the right answer, dx = 1624, was the 5.00 in
scale bar that crosses the seam. So the brief's option 1 (drag it by
hand) is the tool, and a **seam check** is the test: one end of a known
length on each page, measured through the placement. In the dialog the
measurement follows B as it moves; on the command line it is
`--check`, and a check more than 0.5% out exits 1 (the image is still
written so it can be looked at). On the Pogo pages the bar reads
127.00 mm at 1624; the two earlier wrong answers read -14.4% (1480) and
fail at 1329.

**Overlap: keep the darker pixel.** Ink survives from both pages and
the white margins vanish. Measured, not assumed: on p16 + p17 it
reproduces the hand-made `p16-17-spread.png` pixel for pixel (from the
greyscale pages, which is how that spread was made). The trim (ink is
darker than 200, plus a margin, clamped to the canvas) reproduces its
3308 x 2316 and p16's origin at (-16, -45). `test_stitch.py` holds this
as a regression when the scans are on the machine.

**Scale is never adjusted.** Pages that disagree show up as a seam
check that will not come right, which is the brief's "say so rather
than silently resampling".

**Output: image + sidecar.** ModelCraft consumes an image and a scale
and does not care how it was made. The sidecar records the two pages
(relative paths), the placement, the trim, the scale and the checks,
plus each page's matrix from file pixels into the output, so a
consumer can map a point back to an original without knowing the
turns. `stitch --from FILE` re-runs it, re-measuring the recorded
checks; the dialog's Open Stitch File corrects it.

**Conventions, because this project has paid for sign errors
(16.38, 16.41):** points are in each page's FILE pixels with pixel
centres on integers (cv2's convention); the offset is in page A's
frame after A's turn; turns and the small angle are both positive
clockwise on screen, which is also Qt's `setRotation`. Qt puts pixel
corners on integers, so the dialog converts by exactly half a pixel,
and `test_ui_stitch.py` checks that the view and the core place B's
pixels identically under a turn and an angle.

Code: `core/stitch.py` (Qt-free), `jobs.stitch`, the `stitch`
subcommand, `ui/stitch_dialog.py` (Tools > Stitch Pages).

Not done, as the brief asked: more than two pages, top-to-bottom
joins, and the virtual-spread option.

## 16.50  Straighten: turn a page by a small angle (2026-12-05)

Asked for while scanning the Jabberwink plan, an 11 x 17 in sheet in
two flatbed passes. A flatbed scan needs no flattening, but the first
half lay 0.9 deg askew, and until now the only rotations were quarter
turns and page B's angle inside Stitch Pages. Nothing could turn page
A, so its skew went into the joined sheet. Straighten is a tool of its
own, independent of stitching: it is as useful before tracing a single
page.

**The angle is given or read off a line, never searched for.** The
same rule as 16.49, for a similar reason. On `Scan20261205_0093.png`
the frame reads 0.86 to 0.90 deg, but the long lines of the drawing
itself read -2.3, -3.2 and +4.7 deg: a tapered wing and a fuselage
side. "The commonest long line" is not the page's skew on a plan. So
the user says which line is square: two clicks on the frame or a
datum line (`--line X1 Y1 X2 Y2`), turned to the nearer of level and
upright, or the angle outright (`--angle`).

**In the dialog the page turns under fixed guide lines.** The grid is
drawn in viewport pixels, so it stays level while the page rotates and
zooms beneath it; that is how the eye judges the last tenth of a
degree. The two clicks are kept in the page's own pixels, so Level a
Line gives the page's whole skew however far it has already been
turned, and doing it twice does not turn it twice.

**The canvas grows; the scale does not change.** Corners are filled
white, nothing is cropped, and the source is never overwritten (the
dialog offers `<name>-straight.png`). Bicubic resampling, once.

Measured: the frame's right edge on 0093, (1468, 2121) to (1500, 76),
gives -0.896 deg, and on 0094 -0.226 deg; a copy turned 0.88 deg has
its frame and long horizontals within 0.1 deg of square.

Conventions as 16.49: file pixels with centres on integers, angles
positive clockwise on screen. `test_ui_straighten.py` checks the view
and the saved image turn the same way.

Code: `core/straighten.py` (Qt-free), `jobs.straighten`, the
`straighten` subcommand, `ui/straighten_dialog.py` (Tools >
Straighten Page).

Not done: finding the angle automatically. (Adding the result to the
job's pages came with 16.51.)

## 16.51  A page's scale travels with it (2026-12-06)

From the design review of 2026-12-06. Flatten and Scale worked on the
current page, but Straighten and Stitch were file-to-file dialogs,
and nothing carried scale between the steps: a 200 DPI flatbed scan
arrived uncalibrated, the tools wrote plain PNGs, and the stitch
file's scale was never read back. Derived page images also lived in
the temp folder, so 10 of the 13 saved projects in `projects/` and
`samples/` pointed at files that were gone.

**Scale is a property of a page, and there are three claims on it**,
strongest first:

1. the page's own (`PageEntry.mm_per_pixel`): set by hand on that
   page (Calibrate, the Scale tool) or handed down to a page made
   from another (flattened, PDF-rendered, straightened, stitched);
2. the DPI in the image file's header (PNG `pHYs`, JPEG JFIF);
3. whatever scale the job last had, as before.

A header DPI of 72 or 96 is not believed: those are the defaults a
phone photo and a screenshot carry, and neither is a statement about
paper. A hand calibration outranks the header because a plan is
often reproduced at another size than it was drawn.

**The files carry it too.** `image_io.write_image` writes `pHYs` into
every PNG the app makes, so a straightened or stitched page still
knows its size when opened elsewhere. `jobs.straighten` passes the
source's DPI through; `jobs.stitch` uses the given scale, else page
A's header. On the command line an image with a real DPI no longer
needs a scale flag, and a flag still overrides.

**Straighten and Stitch add pages.** Both dialogs have Add as Page:
the result goes into the job after the current page, as Flatten's
does. Stitch offers two pages ticked in the Pages panel as A and B.
Save (to a file of your choosing) is unchanged.

**Page images are kept beside the project.** Save Project copies any
page still in the temp folder into `<project name>_pages/` and
repoints the project (`project_io.adopt_temp_pages`). A second save
finds nothing to copy.

Checked on the Jabberwink scans through the window's own code: both
halves load at 200 DPI, are straightened by -0.896 and -0.226 deg,
joined, and saved; every page reloads at 200 DPI from the project's
own folder.

Not done: TIFF and EXIF densities are not read; JPEG output carries
no DPI; batch flatten does not know its output scale; a stitch made
with Add as Page leaves its `.stitch.json` in the temp folder (Save
keeps one); page paths in the project are still absolute, so a
project moved to another drive asks for its images.

## 16.52  Export SVG of the selected area (2026-12-08)

Section 5 always had the photo and the trace on separate layers, and
Export SVG wrote them. What it could not do was export a marked part
of a page: the file was sized to the traces and carried the whole
photo, the Select Area was only drawn on the Annotations layer, and a
page with nothing traced was refused. Cropping to a region already
existed in `build_content` (`region_px`), used only by tiling.

- `jobs.export_svg` and `export_svg_source` take `region_px`
  (x0, y0, x1, y1 in image pixels). Corners are ordered and held
  inside the image; a region with nothing left is a JobError. The
  document is the region plus the margin, the photo cropped to it.
- Export SVG's dialog has "Export only the selected area", ticked
  when a Select Area is drawn and greyed when there is none.
- The window no longer insists on a traced object. A page, or an
  area of one, goes out as the photo layer under an empty Trace
  layer. The job still refuses when there are no traces and the
  photo is left out too.
- CLI: `pagewright export-svg FILE --region X0 Y0 X1 Y1`.

Not done: traces are not cut at the region's edge. A trace that
crosses it runs off the page, and one wholly outside is still in the
file, off the page.
