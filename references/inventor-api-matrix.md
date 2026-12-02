# Autodesk Inventor COM API Compatibility Matrix (2021-2027)

This reference defines the version-gating contract, COM runtime rules, Metric template resolution paths, and Translator Add-in configurations for `inventor-automation-skill`.

---

## 1. Version & Capability Matrix (Major 25 - Major 31)

| SoftwareVersion.Major | Release Year | Capability Flags Enabled | Notes & Fallback Strategy |
| :---: | :---: | :--- | :--- |
| **25** | **2021** | `core_sketch_part_assembly_drawing`, `representations_manager`, `step_pdf_png_export` | Baseline floor (`MIN_SUPPORTED_MAJOR = 25`). Use `RepresentationsManager` (Level of Detail / View / Positional representations). Use `PlanarSketch + ExtrudeCut` for slots. |
| **26** | **2022** | + `model_states` | Introduces `ModelStates` replacing Level of Detail representations. Check `capabilities["model_states"]` before accessing `ComponentDefinition.ModelStates`. |
| **27** | **2023** | + `mark_feature` | Introduces `MarkFeatures` for laser etching/engraving text/sketches on faces. Gate behind `capabilities["mark_feature"]`. |
| **28** | **2024** | (Cumulative 25-27) | Finish features and drawing refinements; retains full Major 25-27 API baseline. |
| **29** | **2025** | (Cumulative 25-27) | Sheet metal/drawing refinements; retains full Major 25-27 API baseline. |
| **30** | **2026** | + `sketch_based_breaks`, `detail_view_id_tag` | Drawing sketch-based break operations and detail view ID tagging. Gate behind `capabilities["sketch_based_breaks"]` and `capabilities["detail_view_id_tag"]`. |
| **31** | **2027** | + `slot_feature`, `replace_bom_view`, `browser_folder` | Native 3D slot feature API, BOM view replacement, and enhanced browser folder controls. When `Major < 31`, slot strategy MUST fall back to `PlanarSketch + ExtrudeCut`. |

### Capability Gating Policy
- **Never** invoke an API gated above `Major 25` without checking `probe_inventor()` / `evaluate_capabilities(major)`.
- Default slot creation strategy across 2021-2026 is `PlanarSketch + ExtrudeCut`.

---

## 2. Hard COM Architecture Rules

### 2.1 Internal Units vs External MMGS
| Quantity | External Interface (MMGS) | Inventor COM Internal | Conversion Helper (`scripts/inv_connect.py`) |
| :--- | :--- | :--- | :--- |
| Length | Millimeters (`mm`) | Centimeters (`cm`) | `mm_to_cm(v)` / `cm_to_mm(v)` |
| Angle | Degrees (`deg`) | Radians (`rad`) | `deg_to_rad(v)` / `rad_to_deg(v)` |
| Mass | Grams (`g`) or Kilograms (`kg`) | Kilograms (`kg`) | Explicit scaling when reporting grams (`kg * 1000`) |

### 2.2 1-Based COM Collections
- Every Inventor COM collection uses 1-based indexing: `collection.Item(1)` through `collection.Item(collection.Count)`.
- Never call `collection.Item(0)` or rely on Python 0-based slicing on raw COM collections.
- Use `iter_com_collection(collection)` and `get_com_item(collection, index)` from `scripts/inv_connect.py`.

### 2.3 Explicit Integer Constants
- Do **not** use `win32com.client.gencache.EnsureDispatch` or `win32com.client.constants`.
- All constants live in `scripts/inv_enums.py` as explicit verified integers (`IntEnum` / module constants).
- Core `DocumentTypeEnum`:
  - `kPartDocumentObject = 12290`
  - `kAssemblyDocumentObject = 12291`
  - `kDrawingDocumentObject = 12292`
  - `kPresentationDocumentObject = 12293`

### 2.4 Multi-Version Attachment & Privilege Alignment
- Always attach first via `win32com.client.GetActiveObject("Inventor.Application")`. This binds to whichever Inventor version (e.g., 2021 or 2023) the engineer currently has open, regardless of registry `LocalServer32`.
- Only launch via `win32com.client.Dispatch("Inventor.Application")` when `allow_launch=True` is explicitly requested, setting `app.Visible = True`.
- **UAC Elevation Note:** Windows COM Running Object Table (ROT) enforces integrity-level isolation. If Inventor is started "Run as Administrator" while Python/VS Code runs as a standard user, `GetActiveObject("Inventor.Application")` fails with `(-2147221021, 'Operation unavailable')`. Both processes must run at the same privilege level.

### 2.5 Reliability Context Managers
- `silent_operation(app)`: Suppresses blocking Inventor modal prompts (`app.SilentOperation = True`) and restores the prior flag in `finally`.
- `inventor_transaction(app, doc, name)`: Groups multi-step COM mutations into an atomic undo/redo transaction via `app.TransactionManager.StartTransaction(doc, name)`, committing with `End()` on clean exit or rolling back with `Abort()` on exception.

---

## 3. Metric Template Resolution

Inventor installations store Metric templates under `app.FileOptions.TemplatesPath`, typically resolving to:
- `C:\Users\Public\Documents\Autodesk\Inventor <Year>\Templates\en-US\Metric\`
- or `<TemplatesPath>\Metric\`

`resolve_metric_templates(app)` searches candidate directories in order:
1. `<TemplatesPath>\Metric`
2. `<TemplatesPath>\en-US\Metric`
3. `<TemplatesPath>`
4. `<TemplatesPath>\en-US`

| Logical Key | Primary Metric Template | Fallbacks |
| :--- | :--- | :--- |
| `part` | `Standard (mm).ipt` | `Standard (DIN).ipt`, `Standard.ipt` |
| `sheet_metal` | `Sheet Metal (mm).ipt` | `Sheet Metal (DIN).ipt`, `Sheet Metal.ipt` |
| `assembly` | `Standard (mm).iam` | `Standard (DIN).iam`, `Standard.iam` |
| `drawing_idw` | `TTCN-Arial - Inventor 2021.idw` (company template, standard `TCVN`) | `ISO.idw`, `DIN.idw`, `ANSI (mm).idw`, `Standard.idw` |
| `drawing_dwg` | Company `.dwg` template (`INV_DRAWING_TEMPLATE`) | `ISO.dwg`, `DIN.dwg`, `ANSI (mm).dwg`, `standard.dwg` |

For **TCVN / ISO** mechanical drawings (see `references/tcvn_mechanical.md`, `standards/SKILL.md`, and `references/company_template_vba_spec.md`), **use the company template first** (`TTCN-Arial - Inventor 2021.idw`, active standard `TCVN`, First-Angle projection `kFirstAngleProjection = 41729`, MMGS units; overridable via `INV_DRAWING_TEMPLATE`). Use stock `ISO.idw` / `ISO.dwg` **only as a fallback** when the company template cannot be found, and explicitly notify the user.

---

## 4. Translator Add-in Configuration

Retrieve translator add-ins via `app.ApplicationAddIns.ItemById(clsid)` and ensure `addin.Activated` is `True` (or call `addin.Activate()` before export).

### 4.1 STEP Translator Add-in
- **CLSID:** `{90AF7F40-0C01-11D5-8E83-0010B541CD80}`
- **Export Flow:**
  1. `context = app.TransientObjects.CreateTranslationContext()` with `context.Type = kFileBrowseIOMechanism` (`13059`)
  2. `options = app.TransientObjects.CreateNameValueMap()`
  3. `data_medium = app.TransientObjects.CreateDataMedium()` with `data_medium.FileName = output_step_path` (strictly inside `CAD-Workspace\Inventor`)
  4. If `addin.HasSaveCopyAsOptions(doc, context, options)`:
     - `ApplicationProtocolType = 3` (AP214 Automotive Design; `2` = AP203, `5` = AP242 on newer releases)
     - `Author`, `Organization`, `Description` (English strings)
  5. `addin.SaveCopyAs(doc, context, options, data_medium)`

### 4.2 PDF Translator Add-in
- **CLSID:** `{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}`
- **Export Flow:**
  1. `context = app.TransientObjects.CreateTranslationContext()` with `context.Type = kFileBrowseIOMechanism` (`13059`)
  2. `options = app.TransientObjects.CreateNameValueMap()`
  3. `data_medium = app.TransientObjects.CreateDataMedium()` with `data_medium.FileName = output_pdf_path` (strictly inside `CAD-Workspace\Inventor`)
  4. If `addin.HasSaveCopyAsOptions(doc, context, options)`:
     - `All_Color_AS_Black = 0` (or `1` for monochrome manufacturing prints)
     - `Remove_Line_Weights = 0` (preserve ISO/TCVN 2:1 line weight ratio)
     - `Vector_Resolution = 400`
     - `Sheet_Range = 14082` (`kPrintAllSheets`) or `14081` (`kPrintCurrentSheet`)
  5. `addin.SaveCopyAs(doc, context, options, data_medium)`
