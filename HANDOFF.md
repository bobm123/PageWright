# PageWright - Implementation Handoff

## Handoff 2026-12-06 (read this first)

**State.** `main` holds page stitching, page straightening and,
newest, scale that travels with a page (PLAN 16.51).
Check `git status -sb` against `origin` (GitHub) and `nas`
(`//pi-nas/shared/GitRepositories/pagewright.git`).
Suite: 779 passed, 1 skipped (`python -m pytest tests/`). The status
line at the top of [`PLAN.md`](PLAN.md) is current.

**Last work: the page-prep pipeline** (PLAN 16.51), first item of
the 2026-12-06 design review. A page has its own scale
(`PageEntry.mm_per_pixel`), else the DPI in its file's header, else
the job's. The app writes DPI into its PNGs
(`image_io.write_image`). Straighten and Stitch have Add as Page;
Stitch takes two pages ticked in the Pages panel. Save Project copies
temp-held page images into `<project>_pages/`. Tests:
`tests/test_page_scale.py`.

**After that (2026-12-08): Export SVG of the selected area** (PLAN
16.52). `region_px` on `jobs.export_svg`, a tick box in the Export
SVG dialog, `--region` on the CLI, and no traced object needed.
Not tried by hand.

**The rest of that review, not started:** scope cleanup (about 3,100
lines of aircraft-part code in `core/` and the Build/Sheet fields
belong to ModelCraft; `nesting`, `crosscheck`, `hints`, `arcs` are
used only by tests), PDF import that extracts embedded images and
vector paths instead of rasterizing, and a UI regroup (the Tools
menu has 27 entries; split into Page and Trace).

**Before that: Straighten Page** (PLAN 16.50), a tool of its own:
`core/straighten.py`, `jobs.straighten`, `pagewright straighten`
(`--angle DEG` clockwise positive, or `--line X1 Y1 X2 Y2`), and
Tools > Straighten Page (`ui/straighten_dialog.py`). Built for the
Jabberwink plan in `D:\Projects\ClaudeSessions\ModelCraft\sample\Jabberwink`:
two flatbed halves of an 11 x 17 in sheet, `Scan20261205_0093.png`
(0.9 deg askew) and `_0094.png` (0.2 deg), still to be stitched.

**Before that: page stitching** (PLAN 16.49, from
[`REQUEST-PageStitching.md`](REQUEST-PageStitching.md), raised by
ModelCraft). Two page images join into one, page B placed by hand in
page A's frame, checked by a known length across the seam.
- `core/stitch.py` (Qt-free), `jobs.stitch`, `pagewright stitch`
  (`--offset`, `--angle`, `--turn-a/-b`, `--trim`, `--check AX AY BX BY
  LEN`, `--dpi`/`--mm-per-px`, `--from FILE`), and Tools > Stitch
  Pages (`ui/stitch_dialog.py`).
- Output is the image plus `<out>.stitch.json` (pages, placement,
  trim, scale, checks, page-to-output matrices).
- Proven on the Pogo p16 + p17 scans in `D:\Projects\Airplanes\OwlRacer`:
  dx = 1624 reproduces the hand-made `p16-17-spread.png` pixel for
  pixel, and the 5.00 in scale bar reads 127.00 mm. That regression
  test skips where the scans are absent.

**Not yet verified:** the Stitch Pages and Straighten Page dialogs,
Add as Page included, have only been driven by tests and an
offscreen render. Robert should try it by hand in the
running app (drag, arrow keys, `[` `]`, Measure Across Seam, Save,
Open Stitch File) before relying on it.

**Next, if wanted** (the brief's deferred items): more than two pages,
top-to-bottom joins, and the virtual-spread option. Otherwise the
plan-to-parts pipeline (PLAN 16.6 onward) continues.

**PlaneCraft.** `planecraft/` is untracked and git-ignored, kept on
disk only. It stays off GitHub until ModelCraft has a remote. Don't
re-add it. [`HANDOFF-PlaneCraft.md`](HANDOFF-PlaneCraft.md) describes
it as of 2026-11-13.

**Copies.** A working copy is also at `F:\PageWright`. On that drive
(exFAT) git reports "dubious ownership". Run
`git config --global --add safe.directory F:/PageWright` once before
using git there.

**Windows gotcha from this session:** a Python text-mode write turns
LF files into CRLF. Use the Edit tool or `newline=''`.

---

*Everything below is the 2026-08-06 handoff. Its priorities are done
or replaced, but its working practices still apply.*

Written 2026-08-06 for the next working session (any model). Read this
plus PLAN.md sections 13-15 before coding. PLAN.md holds the designs;
this file holds state, priorities, and the working practices that kept
quality high.

## Current state

- Branch: `main` (feature/dewarp-core was merged fast-forward and
  deleted). Local tip: `52cf15d`. Robert pushes manually; check
  `git status -sb` for ahead-count before assuming origin is current.
- Everything through the "workflow hub" is DONE and committed:
  quad/one-page/two-page(spread w/ spine) flatten, calibration with
  unit parsing, tiling (repeats, % overlap, corner+midpoint 5mm
  diamonds, region tiling via Select Area, image-only jobs), print
  system (shared preview dialog, single-sheet nav, print ranges,
  Save-as-PDF, never-stretch true-mm painting), OCR basic stage,
  clipboard paste, tool switcher Trace|Flatten|OCR, R/L rotate keys,
  shared wheel-zoom (ui/zoom.py), context menus trimmed.
- Test suite: 113 tests, all passing, GUI-free (core only). Run:
  `python -m pytest tests/` on a machine with pytest, or see
  "Testing without pytest" below.
- The Qt/UI layer is STATIC-CHECKED ONLY when developed in the Cowork
  sandbox (no PySide6 there). Every UI change ships expecting a
  test-drive by Robert; keep changes reviewable.

## Priorities for next session (Robert's order of value)

### 1. Scale tool (smallest, do first) - PLAN sec. 14 "Scale as a
   first-class tool"
   - New `ui/scale_stage.py` (pattern: ocr_stage.py) added to the
     MainWindow stack + tool switcher (`switch_tool("scale")`,
     act_tool_scale).
   - Contents: image view (reuse `dewarp_stage._ResultView`),
     Calibrate button (arm two-point gesture - reuse the
     `_AutoFitView` calibration machinery, already in the base class),
     unit-aware Width/Height fields (`dewarp_stage.MmSpinBox`) that
     DISPLAY the image's real size from project calibration and, when
     edited, set `project.calibration.mm_per_pixel = value_mm /
     pixel_dim` (one scalar - editing W updates H display and vice
     versa), an output DPI spinbox, and buttons: Print Tiles...
     (`w.print_tiles()`), Save Scaled Image... (resample to
     mm-size*DPI via cv2.resize, cv2.imwrite).
   - Calibration set here must refresh trace-view readouts
     (`w._refresh_scale_readout()`, `w._update_tile_grid()`).

### 2. Multi-page M1: Pages panel + folder load - PLAN sec. 15
   - `model.py`: Job/Page-lite: add `pages` concept. Minimal M1:
     a `PageEntry` (source_path, kind="image", state dict) list on
     Project + current_page index; existing single-image fields become
     the current page's view. Keep project_io back-compatible (absent
     pages[] -> one-page job).
   - `ui/pages_panel.py`: dock section above Objects: thumbnail list
     (QListWidget, iconmode or small rows), checkboxes, double-click
     switches page (save current page state -> load target page via
     the existing load_photo worker path, but WITHOUT resetting the
     job). "Add Images..." (multi-select file dialog), "Add Folder..."
     (natural sort - implement `natural_key()` in core).
   - Keep per-page state minimal in M1: traces + calibration +
     tiling settings shared job-wide; page switch = image switch +
     per-page traces. Persist in .tiproj.json pages[].
### 3. M2: PDF import via PyMuPDF (`pip install pymupdf`) - page picker
   dialog (thumbnails, check pages, render DPI spin), rasterize to
   temp PNGs, enqueue as pages. Covers ideas.md #005.
### 4. M3 DONE (2026-08-11): derived pages + batch apply.
   - core/batch.py (GUI-free, tested): propagate_model (uniform
     scale seed), seed_and_refine (text refinement, falls back to
     the seed on any failure), flatten_with_model ([L, R] for
     spreads, [page] otherwise).
   - core/tiling.tile_crop_rects + shared _page_crop_rect: per-tile
     image rects using EXACTLY build_tiles' geometry.
   - MainWindow.add_derived_pages inserts temp-PNG pages after their
     source; Flatten Apply now ADDS a derived page and switches to it
     (original photo stays in the job) instead of resetting the
     project; tile preview dialog gained 'Add as Pages'; Pages panel
     gained 'Flatten Checked' -> MainWindow.batch_flatten with a
     progress dialog, per-page error collection, and page-to-page
     outline seeding.
   - NOT included (follow-ups): per-page outline persistence in the
     project file (refined models are transient during the batch
     run); batch flatten for plain quad corners (needs a Book Page
     outline as seed); Pages panel thumbnails.
   - UI paths static-checked only - Robert must test-drive batch
     flatten on a real book scan before trusting it.
### 5. M4 / P5: searchable PDF export (page images + OCR text layer;
   PyMuPDF can write the text layer).

### Smaller backlog (fit in when touched area is nearby)
- Trace Poly complexity control (TODO(ui) at epsilon_px in
  editing_controller.py; Coarse..Fine slider or point-count target).
- Flatten: offer permanent save of adopted flattened image (currently
  temp file; note in _on_dewarp_applied docstring).
- Smarter two-page detection (BookScan detect_boundaries port: spine
  dip cues) instead of split-at-mid seeding.
- OCR follow-ons: language selector, positioned regions/boxes.
- Alt+wheel page-flip in tile preview: verify on Windows (drivers may
  report Alt-ed wheel as horizontal delta; both axes are read).

## Working practices that matter (do not skip)

- **Verify, don't assume.** Every core port in this project was proven
  by NUMERIC BASELINE: capture hashes from the source implementation
  first, then require bitwise/1e-9 equality after the port (see
  tests/test_dewarp.py and the BookScan cross-checks). Keep doing this
  for any math that moves.
- **GUI-free core.** New logic goes in core/ (cv2+numpy only, C++-
  portable idioms) with pytest tests; ui/ stays a thin shell.
- **Static checks for UI** (when no Qt available): py_compile, AST scan
  for undefined self._* per class, dw.* name existence, no stray refs
  after refactors.
- **Big images are the norm** (18+ MP). Never hand Qt a full-res
  pixmap (use `display_downscale`), never embed the full photo per
  tile (per-tile crops), cache QSvgRenderers, cap preview rasters.
- **Scene coords are FULL-IMAGE pixels everywhere**; display proxies
  are scaled items. All overlay math relies on this.
- **Calibration invariant**: adopted flatten results are calibrated as
  mm_per_pixel = 25.4/output_dpi (exact in all sizing modes).

## Sandbox quirks (Cowork sessions only)

- The mounted folders BLOCK file deletion/unlink. Git index writes
  fail; commit via the /tmp recipe:
  1. `tar --exclude='./index*' -cf - -C .git . | tar -xf - -C /tmp/g`
  2. `GIT_DIR=/tmp/g GIT_WORK_TREE=$PWD git read-tree HEAD && git add
     <files> && git commit` (with -c user.name=Robert -c
     user.email=bobm123@gmail.com)
  3. copy back: `cp -rn /tmp/g/objects/. .git/objects/`, write ref
     file, `cp /tmp/g/index .git/index` (NEVER forget the index).
- A stale `.git/index.lock` may exist that only Robert can delete.
- pytest is unavailable; use the tiny shim (raises/approx/importorskip/
  skip/mark/fixture; approx needs __array_priority__=100000 and
  numpy allclose) on PYTHONPATH, with a loader that exec's each
  tests/test_*.py and calls test_* functions. /tmp is wiped between
  some calls - recreate the shim when ModuleNotFoundError: pytest.
- ASCII-only in new code/docs lines (existing files carry some legacy
  em-dashes/ellipses; don't add more except Qt menu "..." style).

## Conventions

- Commits: imperative subject, body explains WHY + evidence (measured
  numbers, test counts). Robert's identity: Robert <bobm123@gmail.com>.
- Every commit leaves the suite green; state the count in the body.
- Update PLAN.md when a design lands or changes; HANDOFF.md (this
  file) at session end.
