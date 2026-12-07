# 3D Modeling & 2D TCVN Drafting Lessons Learned (Living Playbook)

> **Purpose:** Continuous self-learning knowledge base for `inventor-automation-skill`.
> Every rule recorded here has been **empirically verified on live Autodesk Inventor (2021–2027, Major 25–31)** via full rebuild (`doc.Update2(True)`), B-Rep metrology, and visual PNG inspection.
>
> **Mandatory Usage Protocol:**
> 1. **Before every 3D modeling or 2D drawing job:** Read Sections 1 and 2 of this file alongside `references/tcvn_mechanical.md` so previously solved COM, geometry, and drafting traps are never repeated.
> 2. **After every verified 3D + 2D job:** Append a concise retrospective entry to **Section 3 (Job Retrospective Log)**, distill any newly discovered verified pattern into Sections 1 or 2, promote reusable helpers into `scripts/inv_drawing_helpers.py` (or the relevant `scripts/inv_*.py` module) with unit tests, and run `.\.venv\Scripts\python.exe scripts/validate_skill.py` plus `pytest`.
> 3. **Evidence Gate:** Never record unverified guesses or hypothetical workarounds. Every rule must trace to a real build failure or visual PNG inspection catch and its confirmed fix. Keep all prose 100% technical English (zero CJK characters).

---

## 1. 3D Part Modeling Playbook (Verified Rules)

### 1.1 Reverse-Engineering From 2D Drawing Images (Pixel-Scale Closure Check)
- When reconstructing a part from scanned or raster 2D drawings, never guess ambiguous dimensions or misaligned extension lines by eye alone.
- Crop zoomed regions into `<appDataDir>\brain\<conversation-id>\scratch\` and measure pixel coordinates of major reference features (overall width/length/height) to establish exact `px/mm` scale in X, Y, and Z.
- Verify **mathematical closure** across views before writing a single COM call (e.g., overall length = edge margins + hole pitches; inner vs. outer bend radii `R_in` vs. `R_out = R_in + wall_thickness`; tangent contact points between sloped webs and cylindrical bosses).

### 1.2 `SketchArc` CCW Endpoint Normalization Trap
- **Symptom:** `sketch.Profiles.AddForSolid()` throws `E_INVALIDARG (-2147024809)` on closed profiles containing clockwise arcs.
- **Root Cause:** Autodesk Inventor normalizes every `SketchArc` internally to counter-clockwise (CCW) storage. When calling `SketchArcs.AddByCenterStartEndPoint(..., CounterClockwise=False)` or `AddByThreePoints(...)` with CW points, Inventor swaps `StartSketchPoint` and `EndSketchPoint`. Chaining the next line from `arc.EndSketchPoint` jumps back to the start of the arc and creates a self-intersecting open loop.
- **Verified Fix:** Always resolve the continuation endpoint via `inv_drawing_helpers.arc_endpoint_near(arc, intended_end_pt2d)` (closest of `StartSketchPoint` / `EndSketchPoint` to the target 2D point).

### 1.3 Plane-Orientation-Independent Sketching (`ModelToSketchSpace`)
- **Symptom:** Features sketched on `XZ Plane` (`WorkPlanes.Item(2)`), offset WorkPlanes, or angled WorkPlanes mirror or invert along `-Z` or local `v`.
- **Root Cause:** Inventor's `XZ` origin plane maps sketch `+Y` to model `-Z`, and angled planes created via `AddByNormalToCurve` have arbitrary local U/V axes.
- **Verified Fix:** Never assume local sketch axis signs on non-`XY` planes. Always transform 3D model coordinates through `inv_drawing_helpers.model_point_to_sketch(sketch, tg, x_mm, y_mm, z_mm)` (wrapping `sketch.ModelToSketchSpace(tg.CreatePoint(...))`), and determine extrude directions by checking the dot product of `work_plane.Plane.Normal` against the intended 3D cut/join vector.

### 1.4 `HoleFeature` Direction Auto-Retry on `WorkPlanes`
- **Symptom:** Native `HoleFeatures.AddCSinkByDistanceExtent(...)` / `AddDrilledByDistanceExtent(...)` placed on a `WorkPlane` reports `HealthStatus == kDriverLostHealth (11780)` after `doc.Update2(True)` because the extent pointed into empty air instead of the solid body.
- **Verified Fix:** Immediately inspect `int(hole_feat.HealthStatus) == int(HealthStatusEnum.kUpToDateHealth)` inside the feature transaction. If unhealthy, roll back cleanly and retry with the opposite `PartFeatureExtentDirectionEnum` (`kPositiveExtentDirection` <-> `kNegativeExtentDirection`) before falling back.

### 1.5 Clean Boolean Joins & Stable Feature Order
- Extend rib/web/neck sketch boundaries `2-3 mm` strictly inside adjacent solid walls (staying clear of outer faces and pre-existing bores) so Boolean joins never create zero-thickness tangent slivers.
- Build **Base Solid -> Pad Corner Trims -> Ribs/Bosses/Necks -> Main Bores -> Bore Chamfers -> Radial/Mounting Holes -> Rebuild & Mass Cache**. Always cut main bores *after* intersecting ribs and necks so ribs never protrude into cylindrical bores.

### 1.6 Caching Physical Mass for Company Title Block (`KTM` `<MASS>`)
- **Symptom:** The 2D company title block `KTM` renders `N/A` in the `Khối lượng` cell even though a valid material density is assigned.
- **Root Cause:** Inventor reads cached physical properties from the saved `.ipt`; if `MassProperties.Mass` was not computed with `CacheResultsOnCompute = True` before saving, the cached mass stays `0.0`.
- **Verified Fix:** Always call `inv_drawing_helpers.ensure_part_mass_cached(part_doc, save=True)` (sets `CacheResultsOnCompute = True`, reads `.Mass`, calls `Update2(True)`, and saves) before generating or updating a 2D `.idw`.

### 1.7 Exposing Hidden Hole Centerlines in Orthographic Views (`WorkAxis`)
- **Symptom:** A dimension in Front View (such as `54 ± 0,12` from boss center to a dowel hole on the top pad) has no visible edge in `kHiddenLineRemovedDrawingViewStyle`.
- **Verified Fix:** Add a named `WorkAxis` on the cylindrical hole face via `inv_drawing_helpers.ensure_revolved_face_work_axis(...)` (`WorkAxes.AddByRevolvedFace`), keep `wa.Visible = False` in 3D, and include it in the 2D drawing view via `front_view.SetIncludeStatus(wa, True)`. Inventor generates a true associative centerline ready for `GeneralDimensions.AddLinear`.

---

## 2. 2D TCVN / ISO Drafting Playbook (Verified Rules)

### 2.1 Zero Hardcoded COM Enum Integers
- **Symptom:** Dimensioning to circle centers silently snaps to the rightmost quadrant (`+R` error, e.g., `152` instead of `126`) or `collect_curves` returns zero matches.
- **Root Cause:** Off-by-one guesses (`57862` is `kCircularRightPointIntent`, whereas `kCenterPointIntent` is `57860`; `kLineSegmentCurve` is `5123`, `kCircleCurve` is `5124`, `kCircularArcCurve` is `5125`).
- **Verified Fix:** Always import `CurveTypeEnum`, `PointIntentEnum`, `DimensionTypeEnum`, and `DecimalMarkerTypeEnum` directly from `scripts/inv_enums.py`. Never hardcode raw integer literals in drawing scripts.

### 2.2 Sheet Sizing & Standard TCVN Scales (`C02`)
- Stick strictly to standard TCVN/ISO scales (`1:1`, `1:2`, `1:2.5`, `1:5`); avoid non-standard scales such as `1:1.25` or `1:1.5`.
- For medium-sized cast brackets (~200–300 mm long) requiring 5 views (Front, First-Angle Top, and 3 Sections `A-A`, `B-B`, `C-C`) plus GD&T and `YÊU CẦU KỸ THUẬT`, resize the `BVCT` sheet of `TTCN-Arial - Inventor 2021.idw` to **A2 Landscape (`594 × 420 mm`) at true `1:1` scale** so every view and dimension breathes cleanly with zero title-block (`KTM`, bottom-right `185 × 55 mm`) collisions.

### 2.3 Section View Naming, Unaligned Positioning & Label Clearance
- **Never rename** a `SectionDrawingView` to `"Section_AA"` after creation — Inventor uses `view.Name` as the section identifier (`"Section_AA-Section_AA"`). Keep the short letter `"A"`, `"B"`, `"C"` and set `sv.Label.FormattedText = "A-A"`, `"B-B"`, `"C-C"`.
- To match a reference drawing's exact multi-section layout without views overlapping the base view, break automatic projection alignment via `inv_drawing_helpers.position_unaligned_section_view(sv, tg, pos_mm, label_letter=..., label_offset_y_mm=...)` (`sv.Aligned = False`, explicit `sv.Position`, and elevated `sv.Label.Position` above any top dimensions on that section).

### 2.4 Controlling `section_depth_mm` to Eliminate Background Clutter
- For **removed/slice cross-sections** (`B-B` beam/rib section, `C-C` neck section), use `full_depth=False, section_depth_mm=1.0` so only the local cross-section renders without distracting background geometry.
- For **cylindrical boss sections** (`A-A` cutting through a `Ø32` bore + `C1.5` chamfers + radial hole), set `section_depth_mm = bore_radius + 0.5` (e.g., `16.5 mm`) so the complete bore cylinder lines and chamfers render crisply without cutting into distant beam/flange walls behind the boss.

### 2.5 Associative Curve Querying via `ModelToSheetSpace`
- Use `inv_drawing_helpers.collect_drawing_curves(view)` + `model_to_sheet_mm(view, tg, x, y, z)` + `find_drawing_line` / `find_drawing_circle_or_arc` to resolve real `DrawingCurve` handles for every view.
- Every functional dimension must be a true associative Inventor `GeneralDimension` (`AddLinear`, `AddDiameter`, `AddRadius`, `AddAngular`) attached to real `GeometryIntent` objects.

### 2.6 Pitfalls in Specific Dimension Types (Verified Fixes)
- **Split-Wall Bore Diameter on Section Views:** When a radial cross-hole splits one wall of a cylindrical bore into two unequal segments, **never** pass `kMidPointIntent` on the two bore walls — their midpoints are offset axially, causing `kAlignedDimensionType` to measure a diagonal hypotenuse (`34` instead of `32`). Instead, sample both bore wall segments away from the cross-hole and pass bare `CreateGeometryIntent(line["curve"])` for both parallel walls so Inventor measures exact perpendicular diameter.
- **Avoid Duplicate `ØØ` on Revolved-Bore Linear Dimensions:** Inventor automatically prepends `Ø` to linear dimensions between opposite bore walls of a revolved cylindrical feature. Use `inv_drawing_helpers.format_revolved_bore_dim_text("H7 (+0,025/0)")` (`"<DimensionValue/>H7 (+0,025/0)"`) rather than prepending a manual `"Ø"`.
- **Symmetric Tolerance Precision (`± 0,12`):** Never assign unverified integer values to `dim.TolerancePrecision` (wrong integers trigger 15-digit IEEE float strings like `0,11999999999999999...`). Rely on the active `TCVN` linear dimension style's native precision (2 decimals) and `DecimalMarkerTypeEnum.kCommaDecimalMarker (41474)`.
- **Acute vs. Supplementary Angular Dimensions:** If `AddAngular` renders the supplementary angle (`150°` instead of `30°`), shift the text placement point into the interior of the acute wedge between the two lines.
- **Native ISO Countersink Symbol (`⌵`) in Leader Notes:** Plain Unicode `⌵` renders as a missing-glyph box in Arial on Windows. Use `inv_drawing_helpers.format_aigdt_countersink_text(...)` writing `<StyleOverride Font='AIGDT'>w</StyleOverride>` directly to `leader_note.FormattedText`.

### 2.7 Inventor 2021 COM / RPC Stability (`TTCN-Arial - Inventor 2021.idw`)
- **Single-Instance Discipline:** Multiple concurrent hidden `Inventor.exe` instances contend on shared `AppData` style/temp locks and trigger `RPC failed (-2147023170)` during `Documents.Add` with `TTCN-Arial - Inventor 2021.idw`. Avoid spawning redundant background instances.
- **Style Conflict Suppression:** Keep `silent_operation(app)` active when opening `TTCN-Arial - Inventor 2021.idw` so the Inventor Style Conflict modal dialog never blocks COM indefinitely.
- **Do Not Set `app.UserControl`:** `Inventor.Application.UserControl` is read-only / unsettable via late-bound `win32com` dynamic dispatch (`AttributeError`). Keep `app.Visible = True` instead.
- **Fast In-Place `.idw` Patching:** When only a single dimension text or annotation needs a micro-fix after visual review, open the existing `.idw`, patch the target object, `Update2(True)`, `Save()`, and re-export PDF/PNG in ~10 seconds instead of rebuilding the entire drawing from template.

### 2.8 Mandatory 2D Whole-Sheet PNG Visual QA Gate
- Export a high-resolution sheet bitmap (`app.ActiveView.Fit(); app.ActiveView.SaveAsBitmap(path, 2400, 1700)`) into `CAD-Workspace\Inventor\<part>\review\` and inspect it visually before declaring completion.
- Check explicitly for: (1) exact nominal values matching the reference drawing, (2) zero floating-point tolerance strings, (3) zero duplicate `ØØ` or missing-glyph boxes `□`, (4) zero overlapping view labels / GD&T frames / leaders / title-block intrusions, (5) valid `<MASS>` and `<Initial View Scale>` in `KTM`, and (6) all STV `C10` checklist items passing.

---

## 3. Job Retrospective Log (Append After Every Verified 3D + 2D Job)

### Entry #001 — `2026-12-07` — Cast Iron Bracket (`LJT05.13`, `Giá đỡ`, `HT200`)
- **Outputs:** `LJT05_13_Bracket.ipt`, `LJT05_13_Bracket.step`, `LJT05_13_Bracket.idw`, `LJT05_13_Bracket.pdf` (A2 Landscape, `1:1`, `TTCN-Arial - Inventor 2021.idw`, 5 views, 40/40 associative dimensions).
- **Geometry & Metrology Verified:** `250.0 × 98.3 × 55.0 mm`, 1 solid body, 11/11 features `up_to_date`, `Iron, Gray` (`7.15 g/cm³`), `1.828 kg` (`KTM` displays `1.8 kg`).
- **Issues Caught by Visual PNG & Rebuild Loops (Fixed & Promoted):**
  1. `SketchArc` CW chaining failed `AddForSolid()` -> promoted `arc_endpoint_near`.
  2. Native `HoleFeature` (`2×Ø8H7` + `Ø10×90°` CSK) on `XZ` `WorkPlane` had `kDriverLostHealth (11780)` -> fixed via opposite-direction retry.
  3. `KTM` `<MASS>` rendered `N/A` -> promoted `ensure_part_mass_cached`.
  4. Hardcoded `kCenterPointIntent = 57862` snapped to right quadrant (`152` vs `126`) -> enforced `inv_enums.PointIntentEnum.kCenterPointIntent (57860)`.
  5. Renamed section views printed `"Section_AA-Section_AA"` and stayed aligned over Front View -> promoted `position_unaligned_section_view` keeping short letters `"A"`, `"B"`, `"C"`.
  6. Section `A-A` depth `26 mm` captured background beam; `16.5 mm` isolated bore + chamfers + radial hole cleanly.
  7. `kMidPointIntent` on split bore wall measured diagonal `34` instead of perpendicular `32`, and manual `"Ø"` created `"ØØ32H7"` -> promoted parallel-curve bore measurement & `format_revolved_bore_dim_text`.
  8. Wrong `TolerancePrecision` integer produced 18-digit float `54 ± 0,119999...` -> removed override so native TCVN style formats exact `54 ± 0,12`.
  9. Unicode `⌵` rendered as missing glyph `□` in Arial -> promoted `format_aigdt_countersink_text` (`AIGDT` `'w'`).
  10. Multi-instance `Inventor.exe` contention caused RPC `-2147023170` on `TTCN-Arial - Inventor 2021.idw` -> documented single-instance + `SilentOperation` discipline.
- **Promoted Artifacts:** Created `references/modeling_drafting_lessons.md`, `scripts/inv_drawing_helpers.py`, `tests/test_inv_drawing_helpers.py`, and Step 7 self-learning loop in `SKILL.md`.
