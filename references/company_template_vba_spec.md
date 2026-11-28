# Company Templates & VBA/iLogic Automation Specification

This document specifies the Autodesk Inventor 2021+ (`Major 25-31`) company 3D part templates, 2D TCVN drawing master template, and legacy VBA/iLogic automation ports audited from `D:\ST-Viet\Templates Inventor 2021\`. It serves as the authoritative blueprint for Phase 2 (2D Drawings & TCVN Automation) and Phase 3 (Assemblies, Sheet Metal & Delivery).

> **Policy Note:** All prose and identifiers are written in technical English (zero CJK characters). Exact Vietnamese TCVN material designations, template sheet names, and BOM section labels are preserved verbatim in quotes for runtime COM compatibility. Individual personnel names from title blocks are intentionally omitted; title-block sign-off cells are documented strictly as generic role slots.

---

## 1. 3D `.ipt` Material Template Matrix

Root directory: `D:\ST-Viet\Templates Inventor 2021\`  
All 12 company metric part templates share MMGS database/display settings: Length = `mm` (`11269`), Mass = `kg` (`11283`), Angle = `deg` (`11279`).

| # | Template File | Exact Material String (`Design Tracking Properties` / `ActiveMaterial`) | Density (`g/cm^3`) | Subtype | Default Appearance | Preset Key(s) |
| :- | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `Standard.ipt` | `"Generic"` | `1.00` | `Modeling` | `Default` | `standard`, `generic` |
| 2 | `Sheet Metal.ipt` | `"Generic"` | `1.00` | `Sheet Metal` | `Default` | `sheet_metal` |
| 3 | `Thep C45.ipt` | `"Thép C45 TCVN 1766-75"` | `7.85` | `Modeling` | `Semi-Polished(2)` | `c45`, `thep_c45` |
| 4 | `Thep CT38.ipt` | `"Thép CT38 TCVN 1765-75"` | `7.85` | `Modeling` | `Semi-Polished(1)` | `ct38`, `thep_ct38` |
| 5 | `Thep 40Cr.ipt` | `"Thép 40Cr TCVN 1759-75"` | `7.85` | `Modeling` | `Semi-Polished(3)` | `40cr`, `thep_40cr` |
| 6 | `Thep 40CrMo.ipt` | `"Thép 40CrMo TCVN 1759-75"` | `7.85` | `Modeling` | `Semi-Polished(4)` | `40crmo`, `thep_40crmo` |
| 7 | `Thep 65Mn.ipt` | `"Thép 65Mn TCVN 1767-75"` | `7.85` | `Modeling` | `Semi-Polished(5)` | `65mn`, `thep_65mn` |
| 8 | `SUS 304 tam.ipt` | `"SUS 304 JIS G4305:2012"` | `8.00` | `Modeling` | `Semi-Polished(1)` | `sus304_plate`, `sus304_tam`, `sus304` |
| 9 | `SUS 304 Ong.ipt` | `"SUS 304 JIS G3459:2012"` | `8.00` | `Modeling` | `Semi-Polished(4)` | `sus304_pipe`, `sus304_ong` |
| 10 | `Nhom tam 5052.ipt` | `"Hợp kim nhôm 5052-T651"` | `2.70` | `Modeling` | `Aluminum - Flat(1)` | `al5052`, `5052`, `nhom_5052` |
| 11 | `Nhom tam 6061.ipt` | `"Hợp kim nhôm 6061-T651"` | `2.70` | `Modeling` | `Aluminum - Flat` | `al6061`, `6061`, `nhom_6061` |
| 12 | `HK Dong.ipt` | `"Hợp kim đồng LCuZn20 TCVN 1659-75"` | `8.92` | `Modeling` | `Copper - Satin(1)` | `copper`, `brass`, `lcuzn20`, `hk_dong` |

> **Audit Exclusion:** `Design Data\AIT\Mold Design\mold design stop pin.ipt` is an internal Inventor Mold Design library component, not a user part template.

### Preset Resolution Rule for `inv_part.new_metric_part()`

Resolve the `.ipt` template path deterministically in the following priority order (checking `os.path.isfile()` at each step):

1. **Explicit path override:** Caller-supplied `template_path` (or env `INV_PART_TEMPLATE` / `INV_SHEET_METAL_TEMPLATE`).
2. **Material preset match:** When `material` or `material_preset` is provided and `sheet_metal=False`, normalize (lowercase, strip spaces/hyphens/diacritics) and match against the preset keys or material designations in the matrix above inside the active company template root (`INV_TEMPLATE_DIR` or active `.ipj` `TemplatesPath`, default `D:\ST-Viet\Templates Inventor 2021\`).
   - Example: `"C45"` / `"Thép C45"` -> `Thep C45.ipt`; `"6061-T6"` / `"Al 6061"` -> `Nhom tam 6061.ipt`; `"SUS 304"` (sheet/plate default) -> `SUS 304 tam.ipt`; `"SUS 304 pipe/tube"` -> `SUS 304 Ong.ipt`.
3. **Sheet-metal subtype match:** When `sheet_metal=True`, select `Sheet Metal.ipt` from the company template root (then assign the requested material via `inv_appearance.set_material()` if non-generic).
4. **Company default part template:** `Standard.ipt` in the company template root.
5. **Stock Inventor Metric fallback:** `resolve_metric_templates()` (`Metric\Standard (mm).ipt` or `Metric\Sheet Metal (mm).ipt`), followed by `ensure_mmgs_units(doc)`.

---

## 2. 2D Drawing Master Template (`TTCN-Arial - Inventor 2021.idw`)

### 2.1 Master Template Governance & Legacy Deprecation

- **Authoritative Master Template:** `D:\ST-Viet\Templates Inventor 2021\TTCN-Arial - Inventor 2021.idw` (overridable via environment variable `INV_DRAWING_TEMPLATE`).
- **Legacy Signature Folder Removed:** Older template folders containing personal signature blocks/images and standalone legacy `ISO.idw` defaults are deprecated and excluded from automated workflows.
- **Title-Block Sign-Off Role Slots:** Title-block approval rows must be referenced strictly by generic engineering roles (`Drawer`, `Designer`, `Checker`, `StandardsCheck`, `TeamLead`, `ProjectLead`) rather than hard-coded individual names.

### 2.2 Drafting Standard, Border, Dimensions & Typography

| Setting | Value in `TTCN-Arial - Inventor 2021.idw` | Notes |
| :--- | :--- | :--- |
| **Active Standard** | `"TCVN"` | Custom TCVN standard derived from ISO rules |
| **Projection** | `FirstAngleProjection = True` | TCVN / ISO First-Angle projection (mandatory) |
| **Active Border** | `"KV"` | Company border (`Default Border` also exists in resources) |
| **Dimension Style** | `"TCVN"` | Active dimension style for TCVN drafting |
| **Font Family** | `Arial` | Unicode-safe for Vietnamese TCVN diacritics |

**TCVN Arial `TextStyles`:**

| TextStyle Name | Font | Height (`mm`) | Intended Usage |
| :--- | :--- | :---: | :--- |
| `"TCVN 2"` | Arial | `2.0` | Compact table/title-block labels |
| `"TCVN 2.5"` | Arial | `2.5` | Standard notes, BOM cells, secondary callouts |
| `"TCVN 2.5 (YCKT)"` | Arial | `2.5` | Technical requirements (`Yêu cầu kỹ thuật`) block |
| `"TCVN 3.5"` | Arial | `3.5` | Primary dimension text and view annotations |
| `"TCVN 3.5 (ID)"` | Arial | `3.5` | View/section identifiers |
| `"TCVN 4.5"` | Arial | `4.5` | Sub-headers and prominent callouts |
| `"TCVN 5"` | Arial | `5.0` | Sheet/part title headers and major labels |

### 2.3 Built-In Sheets & TitleBlock Pairs

`TTCN-Arial - Inventor 2021.idw` ships with 5 pre-configured sheets covering the full TCVN mechanical drawing package. Each drawing type has a primary (Sheet 1) TitleBlock and a compact continuation-sheet (`... 2`) TitleBlock:

| # | Logical Role | Built-In Sheet Name | Size (`mm`) / Orientation | Active Border | Primary TitleBlock | Continuation TitleBlock | Notes |
| :- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `Danh ke` (Document/BOM Index) | `"Danh ke:1"` | A3 (`420 x 297`, Landscape, `9996`/`10242`) | `"KV"` | `"Danh muc bang ke DK"` | `"Danh muc bang ke DK 2"` | Document/index listing (`Danh muc bang ke` family) |
| 2 | `Bang ke` (Parts List / Specification) | `"Bang ke:2"` | A4 (`210 x 297`, Portrait, `9997`/`10243`) | `"KV"` | `"KTM BK"` | `"KTM BK 2"` | Multi-page BOM / `Bảng kê` formatted by `MODIFY_BK` |
| 3 | `Ban ve lap` (Assembly Drawing) | `"Ban ve lap-A3:3"` | A3 (`420 x 297`, Landscape, `9996`/`10242`) | `"KV"` | `"KTM BL"` | `"KTM BL 2"` | Assembly views + balloons |
| 4 | `Ban ve so do nguyen ly` (Schematic / Principle Diagram) | `"Ban ve nguyen ly-A3:4"` | A3 (`420 x 297`, Landscape, `9996`/`10242`) | `"KV"` | `"Ban ve nguyen ly BS"` | `"Ban ve nguyen ly BS 2"` | Schematic / `Khung ten So do nguyen ly` role |
| 5 | `BVCT` (Detail Part Drawing) | `"BVCT-A4:5"` | A4 (`210 x 297`, Portrait, `9997`/`10243`) | `"KV"` | `"KTM"` | `"KTM 2"` | Single-part detail drawing (`Bản vẽ chi tiết`) |

> **Phase 2 Sheet Selection Rule:** When generating a detail drawing (`BVCT`) or assembly package from `TTCN-Arial - Inventor 2021.idw`, activate the matching sheet template (or copy/resize it for A3/A2/A1) and delete unused template sheets before saving/exporting PDF.

### 2.4 Critical Model iProperty Mapping

Unlike Inventor's stock `"ISO"` TitleBlock (which reads `Document='drawing'` `Title`), **all company TitleBlocks (`KTM`, `KTM BL`, `KTM BK`, `Danh muc bang ke DK`, `Ban ve nguyen ly BS`, and their `... 2` continuations) bind directly to `Document='model'` properties** from the first drawing view's referenced `.ipt`/`.iam`!

| Title-Block Token | Source Scope | Property Set / Source | FormatID / ID | Semantic Meaning | Automation Requirement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `<SUBJECT>` | `Document='model'` | `Inventor Summary Information` | `{F29F85E0-4FF9-1068-AB91-08002B27B3D9}`, `PropId = 3` | **Part / Assembly Name** | **CRITICAL:** `inv_document_data.set_tcvn_metadata()` MUST always populate `Subject` alongside `Title` so company title blocks and `MODIFY_BK` never render blank part names. |
| `<PART NUMBER>` | `Document='model'` | `Design Tracking Properties` | `{32853F0F-3444-11D1-9E93-0060B03C1CA6}`, `PropId = 5` | **Drawing / Part Code** | Used by every primary and continuation (`... 2`) title block, sheet auto-naming, and `MODIFY_BK` grouping. |
| `<PROJECT>` | `Document='model'` | `Design Tracking Properties` | `{32853F0F-3444-11D1-9E93-0060B03C1CA6}`, `PropId = 7` | **Project / Product Name** | Populated on all primary title blocks (`KTM`, `KTM BL`, `KTM BK`, `DK`, `BS`). |
| `<MATERIAL>` | `Document='model'` | `Design Tracking Properties` | `{32853F0F-3444-11D1-9E93-0060B03C1CA6}`, `PropId = 20` | **Material Designation** | Auto-synced from `.ipt` material template or `inv_appearance.set_material()`. |
| `<DESCRIPTION>` | `Document='model'` | `Design Tracking Properties` | `{32853F0F-3444-11D1-9E93-0060B03C1CA6}`, `PropId = 29` | **Part Description / Spec Note** | Rendered in `KTM` and `Ban ve nguyen ly BS`. |
| `<MASS>` | `PhysicalProperty` | Model physical mass | `PhysicalPropertyID = 72449`, `Precision = 1` | **Calculated Mass (`kg`)** | Automatically computed after `doc.Update2(True)` with valid material density. |
| `<Initial View Scale>` | `DerivedProperty` | Sheet initial base view | `DerivedID = 29707` | **Drawing Scale** | Derived automatically from the sheet's initial `BaseView.ScaleString`. |

---

## 3. VBA / iLogic Automation Port Specification

Audited from `D:\ST-Viet\Templates Inventor 2021\VBA\` (9 source files). Interactive UI-only navigation (`VBA for Next_Previous_sheet.txt`) does not require a headless MCP tool.

### 3.1 TCVN Parts List Formatter (`MODIFY_BK` -> `inv_format_parts_list_tcvn`)

- **Legacy Source:** `VBA for Modify BK.txt` (`Sub MODIFY_BK` + `Function UniConvert`).
- **Target Phase & Module:** Phase 2B (`scripts/inv_drawing.py` / `scripts/inv_drawing_package.py`), exposed as MCP tool `inv_format_parts_list_tcvn`.
- **Expected 1-Based PartsList Columns:**
  - Column 3: Item / Position (`"Vị trí"`)
  - Column 4: Part Number / Code (`"Ký hiệu"`)
  - Column 5: Designation / Name (`"Tên gọi"` / `<Subject>`)
  - Column 6: Quantity (`"Số lượng"`)
- **Deterministic Formatting Algorithm:**
  1. **Pre-sort:** Sort `PartsList` by Column 4 (`Part Number`) ascending.
  2. **3-Group Suffix Classification & Sequential Item Renumbering (`STT = 1..N`):**
     - **Group 1 — Sub-assemblies (`"ĐƠN VỊ LẮP"`):** Rows whose Column 4 ends with `"00"` (`Right(code, 2) == "00"`).
     - **Group 2 — Manufactured Parts (`"CHI TIẾT"`):** Rows whose Column 4 ends with neither `"00"` nor `"TC"` (conventionally `"01"`, `"02"`, ...).
     - **Group 3 — Standard / Purchased Parts (`"CHI TIẾT MUA SẴN"`):** Rows whose Column 4 ends with `"TC"` (`Right(code, 2) == "TC"`).
     - Assign sequential integers `1..N` into Column 3 across Group 1 -> Group 2 -> Group 3, then re-sort `PartsList` by Column 3 (`Item`).
  3. **Top Document Block (`"TÀI LIỆU"`):**
     - Insert 3 custom rows at index `1` (`PartsListRows.Add(1)` x 3).
     - Row 1, Column 5 = `"TÀI LIỆU"` (centered/indented per TCVN style).
     - Row 2 = blank spacer.
     - Read `DrawingViews.Item(1).ReferencedDocumentDescriptor.ReferencedDocument` on the target sheet (or explicit model reference):
       - Row 3, Column 4 = `<Part Number>.BL` (from `Design Tracking Properties`, PropId `5`).
       - Row 3, Column 5 = `<Subject>` (from `Inventor Summary Information`, PropId `3`).
  4. **Section Header & Spacer Insertion (3 rows per present group):**
     - Before the first row of each non-empty group, insert 3 custom rows at that row's index `m` (`PartsListRows.Add(m)` x 3) and write the section title into row `m + 1`, Column 5:
       - Before first `"00"` row -> `"ĐƠN VỊ LẮP"`
       - Before first manufactured (`01..`, non-`"00"`/non-`"TC"`) row -> `"CHI TIẾT"` *(Python port improvement over VBA's literal `"01"` check so groups starting at `"02"` still receive the header)*
       - Before first `"TC"` row -> `"CHI TIẾT MUA SẴN"`
  5. **Blank Item & Qty on Headers/Spacers:**
     - Clear Column 3 (`Item`) and Column 6 (`Quantity`) on rows `1..6` and on every row where Column 4 (`Part Number`) is empty.
  6. **BOM Commit & Encoding:**
     - Call `PartsList.SaveItemOverridesToBOM()` inside `inventor_transaction()`.
     - Emit native Python UTF-8 Unicode strings directly (fully replacing legacy Telex/VNI `UniConvert`).

### 3.2 Drawing Sheet Auto-Naming (`inv_sync_sheet_names`)

- **Legacy Source:** `RULE INVENTOR TÊN SHEET và MÃ BẢN VẼ.txt`.
- **Target Phase & Module:** Phase 2A (`scripts/inv_drawing.py`).
- **Rule:** For each `Sheet` in `DrawingDocument.Sheets` with `DrawingViews.Count > 0`:
  - Resolve `model_doc = sheet.DrawingViews.Item(1).ReferencedDocumentDescriptor.ReferencedDocument`.
  - Read `Design Tracking Properties` (`{32853F0F-3444-11D1-9E93-0060B03C1CA6}`):
    - `stock_no = ItemByPropId(55).Value` (`Stock Number`)
    - `part_no = ItemByPropId(5).Value` (`Part Number`)
  - Format `f"{stock_no}-{part_no}"` (falling back cleanly to `part_no` if `stock_no` is empty, and disambiguating duplicate names cleanly) and assign `sheet.Name`.

### 3.3 Browser DisplayName Synchronization (`inv_sync_browser_names`)

- **Legacy Sources:** `Sub Update_Browser.txt`, `VBA for browser change.txt`, `rules for assembly inventor.txt`.
- **Target Phase & Module:** Phase 3 (`scripts/inv_assembly.py` / `scripts/inv_document_data.py`).
- **Two Modes:**
  1. **Part / Open Documents Mode (`part_subject`):** Iterates target or open documents; sets `doc.DisplayName = f"{part_number} ({subject} )"` using `Design Tracking Properties` -> `Part Number` (PropId `5`) and `Inventor Summary Information` -> `Subject` (PropId `3`).
  2. **Assembly Referenced Components Mode (`stock_part`):** Iterates `assembly_doc.AllReferencedDocuments`; sets `doc.DisplayName = f"{stock_number} - {part_number}"` using `Stock Number` (PropId `55`) and `Part Number` (PropId `5`), then triggers `Update2(True)` / `Rebuild()`.

### 3.4 Cross-Section Area & Principal Moments of Inertia (`inv_section_properties`)

- **Legacy Source:** `find area moment of inertia.txt`.
- **Target Phase & Module:** Phase 2B / 3 (`scripts/inv_measure.py`).
- **Headless COM Specification:**
  1. Resolve the target planar `Face` deterministically via `inv_edge_select` / `inv_entity_reference` (eliminating interactive `CommandManager.Pick`).
  2. Inside a dedicated `inventor_transaction()` **rolled back in `finally`** (eliminating fragile `AppUndoCmd` x 4 and modal `MsgBox`):
     - Create temporary `PlanarSketch` on the planar face (`Sketches.Add(face)`), project face loop edges (`AddByProjectingEntity` on face edges/loops instead of UI `SketchProjectCutEdgesCmd`), and call `sketch.Profiles.AddForSolid()`.
     - Read `profile.RegionProperties.Area` (database units: `cm^2`) and `profile.RegionProperties.PrincipalMomentsOfInertia` -> `(Ix, Iy, Iz)` (database units: `cm^4`).
     - Abort the temporary transaction so zero orphan sketches remain in the `.ipt`.
  3. Optionally persist formatted values to `Inventor User Defined Properties` (`Custom`) inside a clean write transaction:
     - `Section_Ix = f"{round(Ix, 3)} cm^4"`
     - `Section_Iy = f"{round(Iy, 3)} cm^4"`
     - Return structured JSON with numeric `area_cm2`, `area_mm2`, `ix_cm4`, `iy_cm4`, `ix_mm4`, `iy_mm4`.

### 3.5 Optional QTCN 20-Step Process Flowchart (`inv_generate_qtcn_flowchart`)

- **Legacy Sources:** `TTCN.txt`, `VBA QTCN 20NC.txt` (`Sub Qua_Trinh_Cong_Nghe`, `Function Ve_line`).
- **Target Phase & Module:** Optional Phase 3 utility (`scripts/inv_drawing_qtcn.py`).
- **Mechanics:**
  - Scans sheet pairs where `Sheets(i).TitleBlock.Name == "QTCN 05"` and `Sheets(i + 1).TitleBlock.Name == "QTCN 06"`.
  - Reads non-empty operation step strings `<NC1>` .. `<NC20>` from `Sheets(i + 1).TitleBlock.GetResultText(tb)` (4 columns `x = 1..4` x 5 rows `h = 0..4`, `index = x + 4 * h`).
  - Clears existing `CustomTables` and `Sketches` on `Sheets(i)`, then places 1x1 `CustomTables` (`width = 5.0 cm`, `row height = 2.0 cm`, `ShowTitle = False`, `HeadingPlacement = kNoHeading`) in a serpentine zigzag layout:
    - Even rows (`h % 2 == 0`): left-to-right (`col = x`), X = `col * 6.0 - 1.5 cm`, Y = `18.75 - 3.25 * h cm`.
    - Odd rows (`h % 2 == 1`): right-to-left (`col = 5 - x`).
  - Connects consecutive operation boxes with directional arrows drawn via `Sheet.Sketches.Add().SketchLines.AddByTwoPoints(P1, P2)` (horizontal connectors between adjacent columns; vertical drop arrows at row turns `x = 1` when `h > 0`).

---

## 4. Phase 1 Live-Test Polish Backlog

Apply these 4 targeted fixes at the start of **Phase 2A** before building the 2D drawing modules:

1. **`inv_hole_features` offset-WorkPlane direction retry:** When a `HoleFeature` placed on an offset `WorkPlane` reports `HealthStatus == HealthStatusEnum.kDriverLostHealth (11780)` after `Update2(True)`, automatically retry with the opposite `PartFeatureExtentDirectionEnum` (`kPositiveExtentDirection` <-> `kNegativeExtentDirection`) inside a fresh transaction before failing.
2. **`inv_sketch_quality` point-only hole sketch relaxation:** Recognize valid point-only sketches consumed by `HoleFeatures` (`SketchPoints` with zero curve entities and healthy/consumed status) so healthy parts containing native holes report `pass`/`warn` rather than dropping the overall review gate to `blocked`.
3. **`inv_review` clean bitmap capture (`UserWorkPlanes`):** Temporarily set `doc.ObjectVisibility.UserWorkPlanes = False` during `ActiveView.SaveAsBitmap(...)` multi-angle PNG captures and unconditionally restore the original visibility state inside `finally`.
4. **TCVN 2D `BaseView` orientation for Inventor Y-up coordinates:** Account for Inventor's default **Y-up** model coordinate system (where `XY` is Front and `XZ` is Top/Bottom) when mapping logical part front/top/side orientations into `DrawingViews.AddBaseView(..., ViewOrientationTypeEnum)` for First-Angle TCVN 2D drawings.
