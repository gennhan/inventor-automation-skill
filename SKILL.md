---
name: inventor-automation-skill
description: Standalone Python COM automation, engineering intelligence (DFM/DRC/Audit/Drive Sizing), and governed MCP server skill for Autodesk Inventor (multi-version compatible 2021-2027, Major 25-31). Enforces MMGS-to-cm unit conversion, 1-based COM indexing, capability gating, TransactionManager & SilentOperation guards, mandatory rebuild & visual PNG review loops, TCVN/ISO First-Angle drafting standards, and strict CAD workspace separation.
---

# Autodesk Inventor Automation Skill (2021-2027)

This skill provides a standalone, 100% technical English Python COM automation toolkit, CAD-agnostic engineering intelligence suite (DFM, DRC, Design Audit, Drive Sizing), execution-core recovery layer, and governed MCP server (`inventor-mcp`) for **Autodesk Inventor** spanning **Inventor 2021 (`Major 25`)** through **Inventor 2027 (`Major 31`)**.

---

## 1. Engineering Standards Priority (Mandatory Override)

- **Default Standard:** Strictly default to **TCVN (Vietnamese Mechanical Standards)** and **ISO** (company drawing template `TTCN-Arial - Inventor 2021.idw` with active standard `TCVN`, falling back to `ISO` only if no company template is found; `MMGS` units; **First-Angle Projection** `kFirstAngleProjection = 41729`; comma decimal separator on drawings).
- **Mandatory Reference Loading:** Always load `references/tcvn_mechanical.md`, which routes to `standards/SKILL.md` (**STV Mechanical Standard v1.1.0+**, git submodule), before creating, configuring, or checking any 2D drawing (`.idw` / `.dwg`), limit/fit, GD&T frame, surface roughness callout, thread, standard part, or weldment. Take every numeric value from STV files or scripts (`python standards/scripts/<script>.py ... --json` or `.\.venv\Scripts\python.exe standards/scripts/<script>.py ... --json`); never from memory.
- **STV Labels & Conflict Priority:** Surface every `[KN]` (practice-based recommendation) / `⚠️` (doubtful value) and every `"Chưa có"` (not yet covered) topic of STV to the user; do not fill gaps silently. Priority on conflict: **company template -> functional requirement -> STV -> Inventor defaults/Content Center**.
- **GB/T, GB & JB/T Reference Only:** Treat any `GB/T`, `GB`, or `JB/T` tables as **reference only** unless the user explicitly requests Chinese drafting standards.
- **No Fabricated TCVN Codes:** Cite only standard codes listed in STV `tieu_chuan` frontmatter; never guess or invent undocumented TCVN codes. Fall back to the harmonized `ISO` equivalent and flag it for user verification.

---

## 2. Strict Workspace, Isolation & Live Inspection Defaults (Mandatory Override)

| Boundary | Path / Rule |
| :--- | :--- |
| **Skill & Code Repository** | `<SKILL_REPO_ROOT>` (cloned with `git clone --recurse-submodules`) |
| **Python Runtime** | `.\.venv\Scripts\python.exe` (Python 3.13+ with `pywin32`, `comtypes`, `mcp`, `pydantic`, `PyMuPDF`, `pytest`) |
| **CAD Output Root** | `%USERPROFILE%\Documents\CAD-Workspace\Inventor` by default (override via `INV_CAD_WORKSPACE` or `INV_WORKSPACE_DIR`) |
| **Artifact Isolation Rule** | **NEVER** write `.ipt`, `.iam`, `.idw`, `.dwg`, `.step`, `.stp`, `.pdf`, `.png`, report JSONs, or scratch logs inside the Git repository. All generated CAD models, drawings, exports, reports, and viewport captures MUST reside under the configured `CAD-Workspace\Inventor` directory. |
| **Cross-Repo Isolation** | **NEVER** modify, write, or delete files outside this repository and the configured CAD workspace. |
| **Language Policy** | **100% technical English** in all code, docs, schemas, JSON outputs, logs, and MCP metadata (zero CJK characters). |

### Live Inspection Defaults
- **Attach-First to Running Instance:** Always attach to the currently open Autodesk Inventor instance first via `GetActiveObject("Inventor.Application")` so side-by-side installations (e.g., Inventor 2021 and 2023) bind to the engineer's active session.
- **Visible & Interactive Window:** Only launch via `Dispatch("Inventor.Application")` when `allow_launch=True` is explicitly requested, and keep `app.Visible = True`.
- **Keep Document Open & Framed:** Leave created or modified documents open after saving for live engineer inspection and frame the viewport (`ActiveView.Fit()` / `Camera.Fit()`) before finishing, unless automated cleanup is explicitly requested.

---

## 3. Hard Autodesk Inventor 2021-2027 COM Architecture Rules

### 3.1 MMGS External vs `cm`/`rad`/`kg` COM Internal Units
Autodesk Inventor COM database units are ALWAYS:
- **Length:** centimeters (`cm`)
- **Angle:** radians (`rad`)
- **Mass:** kilograms (`kg`)

All external CLI flags, MCP parameters, design specs, and engineering checks use **MMGS** (`mm`, `deg`, `g`/`kg`). Always convert through centralized helpers in `scripts/inv_connect.py`:
- `mm_to_cm(mm)` / `cm_to_mm(cm)`
- `deg_to_rad(deg)` / `rad_to_deg(rad)`

Never hardcode inline `/ 10` or `* 10` conversions in feature scripts.

### 3.2 Strict 1-Based COM Collection Indexing
Every Inventor COM collection (`Documents`, `Occurrences`, `ExtrudeFeatures`, `WorkPlanes`, `SurfaceBodies`, `Faces`, `Edges`, `ApplicationAddIns`, etc.) is **1-based** (`Item(1)` through `Item(Count)`).
- Never call `Item(0)` or assume 0-based indexing on any COM collection.
- Always iterate with `iter_com_collection(collection)` or access with `get_com_item(collection, index)` from `scripts/inv_connect.py`.

### 3.3 Origin WorkPlanes Convention
Inventor origin reference planes live at fixed 1-based indices in `PartComponentDefinition.WorkPlanes` (and `AssemblyComponentDefinition.WorkPlanes`):
- `WorkPlanes.Item(1)` -> **YZ Plane**
- `WorkPlanes.Item(2)` -> **XZ Plane**
- `WorkPlanes.Item(3)` -> **XY Plane**

Always resolve origin planes by explicit 1-based index (or verified name mapping) rather than assuming SolidWorks plane names (`Front/Top/Right Plane`).

### 3.4 Explicit Integer Constants (No `gencache`)
Never rely on `win32com.client.gencache` or `win32com.client.constants`, which break across side-by-side Inventor installations.
- Import explicit verified `IntEnum` constants and Translator CLSIDs from `scripts/inv_enums.py`.
- Document types: `kPartDocumentObject = 12290`, `kAssemblyDocumentObject = 12291`, `kDrawingDocumentObject = 12292`.
- Translator Add-in CLSIDs:
  - STEP: `{90AF7F40-0C01-11D5-8E83-0010B541CD80}`
  - PDF: `{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}`

### 3.5 Reliability Guards (`SilentOperation` & `TransactionManager`)
Wrap all mutating COM sequences with context managers from `scripts/inv_connect.py`:
- `with silent_operation(app):` sets `app.SilentOperation = True` to suppress blocking modal dialogs and guarantees restoration in `finally`.
- `with inventor_transaction(app, doc, "Feature Name"):` wraps edits in `app.TransactionManager.StartTransaction(doc, name)`, calling `txn.End()` on clean exit and `txn.Abort()` on any exception so failed features never leave half-built corrupted geometry.

### 3.6 Active `.ipj` Project & Metric / Custom Company Templates
- Verify `app.DesignProjectManager.ActiveDesignProject` is available before creating or saving files.
- Resolve templates through `resolve_metric_templates(app)` which prioritizes company templates (`TTCN-Arial - Inventor 2021.idw`, `Standard.ipt`, `Standard.iam`) and searches exact Metric/ISO names (`Standard (mm).ipt`, `Sheet Metal (mm).ipt`, `Standard (mm).iam`, `ISO.idw`, `ISO.dwg`), 1-level subfolders (skipping `OldVersions`), and Public Documents Metric fallbacks.
- For 2D drawings, use the company master template (`TTCN-Arial - Inventor 2021.idw`, active standard `TCVN`, per `references/company_template_vba_spec.md`) first; fall back to `ISO.idw` / `ISO.dwg` only when the company template is unavailable and report the fallback to the user. Set `INV_DRAWING_TEMPLATE` to pin a specific custom company `.idw` or `.dwg` title-block template.

### 3.7 Multi-Version Capability Gating (`Major 25` Floor)
Always run `inv_capability_probe` before invoking any post-2021 Inventor API:
- **Baseline (`Major >= 25`, 2021+):** Core Sketch, Part, Assembly, Drawing, STEP/PDF/PNG export, `RepresentationsManager`.
- **`Major >= 26` (2022+):** `model_states` (fall back to `RepresentationsManager` on Major 25).
- **`Major >= 27` (2023+):** `mark_feature`.
- **`Major >= 30` (2026+):** `sketch_based_breaks`, `detail_view_id_tag`.
- **`Major >= 31` (2027+):** `slot_feature`, `replace_bom_view`, `browser_folder`.
- **Default Slot Strategy:** Always use `PlanarSketch + ExtrudeCut` unless `inv_capability_probe` confirms `slot_feature == True` (`Major >= 31`).
- **UAC Privilege Alignment:** Python and `Inventor.exe` MUST run at the exact same Windows integrity level; otherwise COM ROT blocks attachment with `MK_E_UNAVAILABLE` (`-2147221021`).

---

## 4. Quick Start & Mandatory Preflight Sequence

For one-command Windows installation (cloning with `standards/`, creating `.venv`, linking the Skill, and automatically configuring `inventor-mcp` for Antigravity, Claude Code, Claude Desktop, and OpenAI Codex), run:

```powershell
irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
```

Or from an existing local clone:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
```

Before executing any Autodesk Inventor modeling, drawing, or export task, run:

```powershell
# 1. Environment, Python 3.13, COM, .ipj, Metric templates, Translators & Workspace health
.\.venv\Scripts\python.exe scripts/inv_doctor.py

# 2. SoftwareVersion.Major capability flags & slot strategy
.\.venv\Scripts\python.exe scripts/inv_capability_probe.py

# 3. Repository static integrity & 100% English verification (no Inventor required)
.\.venv\Scripts\python.exe scripts/validate_skill.py
```

Or via MCP discovery (`inv_call_tool`):
1. `inv_doctor`
2. `inv_capability_probe`
3. `inv_get_active_document_info` / `inv_list_documents`

---

## 5. Core Workflows & Module Map

### Implemented Modules (100% Phase 0–3B Functional Parity — 118 MCP Tools)

| Engineering Task | Script / Module | MCP Tool / Reference |
| :--- | :--- | :--- |
| Environment & COM health diagnostics | `scripts/inv_doctor.py` | `inv_doctor` |
| Version & `Major 25-31` capability gating | `scripts/inv_capability_probe.py` | `inv_capability_probe`, `references/inventor-api-matrix.md` |
| COM attach, `mm_to_cm`, 1-based helpers, guards | `scripts/inv_connect.py`, `scripts/inv_enums.py` | `inv_connect_status`, `inv_list_documents`, `inv_get_active_document_info`, `inv_open_document` |
| Managed session & Origin WorkPlanes/WorkAxes | `scripts/inv_session.py` | `inv_session_snapshot` |
| B-Rep topology & semantic entity reference | `scripts/inv_entity_reference.py` | `inv_inspect_entities` |
| Programmatic B-Rep edge/face selection preview | `scripts/inv_edge_select.py` | `inv_select_edges_preview`, `inv_select_faces_preview` |
| PlanarSketch constraint, dimension & loop audit | `scripts/inv_sketch_quality.py` | `inv_check_sketch_quality` |
| 3D Part modeling, WorkPlanes, sketches, features | `scripts/inv_part.py` | `inv_new_document`, `inv_create_basic_part`, `inv_create_work_plane`, `inv_sketch_and_extrude`, `inv_revolve`, `inv_fillet`, `inv_chamfer`, `inv_shell`, `inv_list_features`, `inv_set_feature_suppressed`, `inv_delete_feature` |
| ISO Metric holes, tapped holes & straight slots | `scripts/inv_hole_features.py` | `inv_create_hole_feature` |
| Rectangular/circular patterns & feature mirror | `scripts/inv_pattern.py` | `inv_pattern`, `inv_mirror_feature` |
| Standard parts (spur gear, helical spring, sprocket) | `scripts/inv_standard_parts.py` | `inv_calculate_standard_part`, `inv_create_spur_gear`, `inv_create_helical_spring`, `inv_create_roller_sprocket` |
| Mesh reference import (`.stl`/`.obj`/`.3mf`) & datums | `scripts/inv_import_mesh_reference.py` | `inv_import_mesh_reference`, `inv_inspect_mesh_reference` |
| B-Rep metrology, mass, holes, distance, section & interference | `scripts/inv_measure.py` | `inv_measure_part`, `inv_bounding_box`, `inv_mass_properties`, `inv_inspect_holes`, `inv_measure_distance`, `inv_interference_check`, `inv_measure_section_properties` |
| iProperties (TCVN title block), parameters, browser names & configs | `scripts/inv_document_data.py` | `inv_get_properties`, `inv_set_properties`, `inv_delete_property`, `inv_list_parameters`, `inv_set_parameter`, `inv_delete_parameter`, `inv_list_configurations`, `inv_manage_configuration`, `inv_sync_browser_names` |
| Engineering material & custom RGB appearance | `scripts/inv_appearance.py` | `inv_set_material`, `inv_set_appearance`, `inv_get_appearance` |
| Safe native save & Translator Add-in export (STEP/STL/IGES/SAT/OBJ/PDF/DXF) | `scripts/inv_export.py` | `inv_save_document`, `inv_export_model`, `inv_export_step`, `inv_export_stl`, `inv_batch_export_files` |
| Full model health audit, multi-angle PNG pack & `inventor_brep` report | `scripts/inv_review.py` | `inv_review_model`, `inv_capture_review_views`, `inv_capture_view_png` |
| Declarative idempotent spec-driven 3D `.ipt` builder | `scripts/inv_build_from_spec.py`, `scripts/design_spec.py` | `inv_validate_design_spec`, `inv_build_from_spec` |
| Automated TCVN 2D drawings (`TTCN-Arial - Inventor 2021.idw`, First-Angle) | `scripts/inv_drawing_spec.py`, `scripts/inv_drawing.py`, `scripts/inv_drawing_helpers.py` | `inv_validate_drawing_spec`, `inv_create_drawing`, `inv_add_drawing_view`, `inv_add_section_view`, `inv_add_detail_view`, `inv_add_drawing_annotations`, `inv_add_technical_requirements`, `inv_sync_sheet_names`, `inv_export_drawing_pdf`, `inv_generate_drawing_from_spec` |
| GD&T annotations, style options & sheet/file copy | `scripts/inv_gdt_annotation.py` | `inv_add_datum_identifier`, `inv_add_feature_control_frame`, `inv_add_surface_texture_symbol`, `inv_add_leader_note`, `inv_apply_gdt_annotations`, `inv_get_gdt_style_options`, `inv_configure_gdt_style_options`, `inv_copy_gdt_annotations` |
| STV-backed 3D/2D tolerance & fit extraction | `scripts/inv_tolerance_extract.py` | `inv_extract_tolerances` |
| TCVN Parts List (`MODIFY_BK`), Balloons, release package & C10 2D QA | `scripts/inv_drawing_package.py`, `scripts/inv_drawing_review.py` | `inv_format_parts_list_tcvn`, `inv_add_parts_list`, `inv_add_balloons`, `inv_build_drawing_package`, `inv_review_drawing` |
| Assemblies, proxy constraints, BOM & kinematic motion sweep | `scripts/inv_assembly.py`, `scripts/inv_motion.py` | `inv_create_assembly`, `inv_add_component`, `inv_list_components`, `inv_manage_component`, `inv_add_constraint`, `inv_inspect_constraints`, `inv_extract_assembly_bom`, `inv_inspect_motion_constraints`, `inv_run_kinematic_motion`, `inv_validate_motion_study` |
| Sheet Metal rules, faces/flanges/cuts & `FlatPattern` DXF | `scripts/inv_sheet_metal.py` | `inv_create_sheet_metal`, `inv_configure_sheet_metal_rule`, `inv_add_sheet_metal_face`, `inv_add_sheet_metal_flange`, `inv_add_sheet_metal_cut`, `inv_generate_flat_pattern`, `inv_export_flat_pattern_dxf`, `inv_inspect_sheet_metal` |
| Delivery Pack & Go, release packages, BOM CSV & reference-safe rename | `scripts/inv_delivery.py`, `scripts/inv_file_rename.py` | `inv_pack_and_go`, `inv_export_assembly_bom`, `inv_build_release_package`, `inv_replace_bom_view`, `inv_plan_file_rename`, `inv_rename_copy_parts`, `inv_rename_copy_assembly` |
| Weldment assemblies, parametric structural frames & cut-lists | `scripts/inv_weldment.py` | `inv_create_weldment`, `inv_add_structural_member`, `inv_extract_cut_list`, `inv_inspect_weldment` |
| DFM manufacturability risk review | `scripts/dfm_review.py`, `scripts/dfm_profiles.py` | `inv_dfm_review` |
| Design Rule Check (DRC) & industry rule packs | `scripts/design_rule_check.py`, `scripts/design_rule_profiles.py`, `scripts/fastener_audit.py` | `inv_design_rule_check`, `profiles/drc/*.json` |
| Traceable Design Audit (waivers, diff, risk, regression) | `scripts/design_audit.py` | `inv_design_audit` |
| Lead-screw / belt motor torque & inertia sizing | `scripts/drive_sizing.py` | `inv_drive_sizing` |
| Execution core, verification & Inventor COM recovery | `scripts/core/` (`state`, `verification`, `recovery`, `execution`, `capability`, `trace`) | Deterministic error classification (`MK_E_UNAVAILABLE`, `CoInitialize`, `Transaction` abort, etc.) |
| Governed MCP server, policy, approval & opaque artifacts | `mcp-server/` (`server`, `discovery`, `gate`, `policy`, `approval`, `document_identity`, `artifact_access`) | `inv_search_tools`, `inv_describe_tool`, `inv_call_tool`, `inv_read_artifact` |
| TCVN / ISO mechanical drafting standards (`STV v1.1.0`) | `standards/scripts/*.py` | `references/tcvn_mechanical.md`, `standards/SKILL.md` |
| SolidWorks-to-Inventor 100% parity audit map | - | `references/clone_port_map.md` |
| Living 3D/2D lessons-learned playbook & job retrospective log | `references/modeling_drafting_lessons.md` | Read before every 3D/2D job; update after every verified job |
| One-command Windows installer & MCP auto-configurator | `install.ps1`, `scripts/setup.ps1`, `scripts/configure_mcp.py` | Auto-links Skill & configures Antigravity, Claude, Codex |
| Static skill integrity & English-only check | `scripts/validate_skill.py` | CI / pre-commit check |

---

## 6. Structured Engineering Execution Workflow

Follow this disciplined sequence on every mechanical modeling or engineering review task:

1. **Preflight, Standards & Lessons Load:** Run `inv_doctor` and `inv_capability_probe`. Confirm `Major >= 25`, active `.ipj`, Metric templates, Translator Add-ins, and `CAD-Workspace\Inventor` writability. Read `references/modeling_drafting_lessons.md` (verified 3D/2D COM & layout rules) and `references/tcvn_mechanical.md` before designing sketches or drawing layouts. Never assume post-2021 APIs exist without probe confirmation.
2. **Upfront Engineering Screening (CAD-Agnostic):**
   - Validate parametric part specifications via `inv_validate_design_spec` (or preview the full execution plan without COM via `inv_build_from_spec(..., dry_run=True)`).
   - Run `inv_dfm_review` (`machining`, `sheet_metal`, `laser_cutting`, `3d_printing`, `injection_molding`) with applicable supplier profiles; missing material, wall thickness, K-factor, kerf, or build volume blocks unattended DFM sign-off.
   - Run `inv_design_rule_check` (with built-in rule packs `machined_bracket`, `sheet_metal_panel`, `drilling_panel`, or `injection_shell`) and `inv_drive_sizing` for linear-axis mechanisms.
   - Track design iterations with `inv_design_audit` (fingerprints, dated waivers, weighted risk scores, and non-regression gate). All engineering reports retain `reviewRequired=True`.
3. **Structured Build Sequence (CNC / Brackets / Perforated Parts):**
   - Always build inside `silent_operation(app)` and atomic `inventor_transaction(app, doc, label)` blocks — either declaratively via `inv_build_from_spec` or step-by-step via `inv_new_document`, `inv_create_work_plane`, `inv_sketch_and_extrude`, `inv_revolve`, `inv_fillet`, `inv_chamfer`, `inv_shell`, `inv_create_hole_feature`, `inv_pattern`, `inv_mirror_feature`, `inv_set_properties`, `inv_set_material`, and `inv_set_appearance`.
   - Follow the stable feature order: **Base Solid -> External Fillets/Chamfers -> Hole/Slot Cuts -> Hole-Edge Chamfers -> Cosmetic/Appearance -> Rebuild & Review**.
   - Audit sketches via `inv_check_sketch_quality` to keep `PlanarSketch.ConstraintStatus` fully constrained; never substitute batch `Ground`/`Fix` constraints for real parametric dimensions.
   - Use `PlanarSketch + ExtrudeCut` for slots (`inv_create_hole_feature` with `feature_kind="slot"`) unless `Major >= 31` (`slot_feature=True`).
4. **Mandatory Rebuild & Geometry Health Verification:**
   - Call `doc.Update2(True)` (automatically executed inside `inv_review_model` and feature builders) and inspect the feature tree with `inv_list_features`.
   - Read back B-Rep envelope (`SurfaceBody.RangeBox`, `cm -> mm`), solid/surface body counts, mass properties, and cylindrical hole positions/diameters via `inv_measure_part`, `inv_bounding_box`, `inv_mass_properties`, and `inv_inspect_holes` against `design_spec.compare_verification()`.
   - Never claim task completion if any execution flag is `False`, rebuild fails, verification returns `BLOCKED`/`FAIL`, or required evidence is missing (enforced by `scripts/core/execution.py` and `scripts/core/verification.py`).
5. **Visual PNG Inspection Loop & Safe Export (Mandatory):**
   - Save the native `.ipt` via `inv_save_document` and export downstream CAD artifacts via `inv_export_step` (`AP214` default), `inv_export_stl` (`mm` units), or `inv_export_model` strictly inside `CAD-Workspace\Inventor`.
   - Run `inv_review_model` (or `inv_capture_review_views` / `inv_capture_view_png`) to generate the multi-angle PNG inspection pack (`iso_top_right`, `front`, `top`, `right`, plus optional `iso_top_left`, `bottom`, `back`), `*_review_report.json`, `*_review_summary.md`, and DFM-ready `inventor_brep` B-Rep evidence.
   - Inspect every captured PNG (directly or via opaque handles with `inv_read_artifact`) to verify the main body exists, proportions/orientations match intent, holes/slots pierce cleanly, there are no floating or intersecting bodies, and appearances are accurate.
   - If any geometric or visual defect is found, fix the model, rebuild, re-capture, and re-verify before reporting.
6. **TCVN / ISO 2D Drafting & Delivery Discipline:**
   - Load `references/tcvn_mechanical.md` (routing to `standards/SKILL.md`) before creating or reviewing `.idw`/`.dwg` drawings, and source every fit, roughness, GD&T, thread, and standard-part value from STV files or `standards/scripts/*.py --json`.
   - Never treat a schematic outline as a manufacturable drawing: every hole, slot, port, boss, and overall/wall dimension must carry explicit size, quantity, and locating dimensions.
   - Enforce the company drawing template (`TTCN-Arial - Inventor 2021.idw`, standard `TCVN`, falling back to `ISO.idw` only if unavailable and reporting it), **First-Angle Projection**, MMGS units, comma decimal separator on drawings, ISO/TCVN 2:1 line-weight hierarchy, STV-verified hole-basis fits (`A04` / `fit_lookup.py`), and STV A05 general tolerance notes (`TCVN 2263-1:2007-mk` / `"Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk."`).
   - Run the STV pre-release checklist (`standards/references/C_trinh-bay-ban-ve/C10_checklist-kiem-tra-ban-ve.md`) before export (any `"Không đạt"` item blocks export), and surface all `[KN]`, `⚠️`, and `"Chưa có"` items to the user.
   - Use hole/slot tables for dense patterns; never use long leaders as substitutes for dimension chains, and never permit overlapping text, crossed leaders, or title-block intrusions.
   - Export STEP/PDF strictly via verified Translator Add-in CLSIDs into `CAD-Workspace\Inventor` and visually inspect rendered sheets (`2400 x 1700` sheet PNG) before delivery.
7. **Post-Job Retrospective & Self-Learning Promotion Loop (Mandatory After Every Verified 3D + 2D Job):**
   - After a 3D part + 2D drawing job passes rebuild health (`0 unhealthy`), B-Rep metrology, 3D multi-angle PNG review, and 2D whole-sheet PNG + STV `C10` review, immediately perform a short self-learning pass:
     1. Append a dated retrospective entry to **Section 3** of `references/modeling_drafting_lessons.md` recording the part summary, verified geometry/drawing metrics, and any COM, geometry, dimensioning, GD&T, or layout traps caught during the build/review loop.
     2. Distill any new empirically verified pattern into **Section 1 (3D Playbook)** or **Section 2 (2D Drafting Playbook)** of `references/modeling_drafting_lessons.md`. Never record unverified guesses.
     3. Promote any reusable 3D/2D COM helper or verified enum constant into `scripts/inv_drawing_helpers.py` (or the appropriate `scripts/inv_*.py` module) with unit tests under `tests/`.
     4. Run `.\.venv\Scripts\python.exe scripts/validate_skill.py` and `.\.venv\Scripts\python.exe -m pytest` to guarantee 100% technical English compliance and zero regressions before finishing.

---

## 7. MCP Server & Governance Workflow (`inventor-mcp`)

The FastMCP server (`mcp-server/server.py`) runs over `stdio` and is governed by `mcp-server/gate.py`, `policy.py`, `approval.py`, `document_identity.py`, and `artifact_access.py`.

### Discovery Modes (`INV_MCP_DISCOVERY`)
- **`search` (Default):** Exposes ONLY three lightweight top-level tools to keep agent context clean:
  1. `inv_search_tools(query, category, limit)` — search registered `inv_*` tools and inspect their policy `effect` and availability.
  2. `inv_describe_tool(tool_name)` — inspect exact JSON input schema, `min_major` version, `policy_note`, and approval requirements.
  3. `inv_call_tool(tool_name, arguments, document_target)` — execute any registered `inv_*` tool through `ToolGate`.
- **`full`:** Exposes all registered `inv_*` tools directly at the MCP top level.

Always follow the **Search -> Describe -> Call** discipline in discovery mode; never guess tool names or arguments.

### Policy, Approval & Identity Rules (`INV_MCP_APPROVAL`)
- **Fail-Closed Side-Effect Policy (`policy.py`):** Every tool is explicitly classified as `READ`, `WRITE`, or `DESTRUCTIVE`. Unregistered tools classify as `UNKNOWN` and are denied by default. Conditional flags (`allow_launch=True`, non-empty `output_path`) escalate a read tool to `WRITE`.
- **Approval Modes (`INV_MCP_APPROVAL`):** `auto` (default: `task` in `search` mode, `client` in `full` mode), `task`, `server`, `client`, `elicit`, `off`.
- **Per-Call Signed Grants (`approval.py`):** Under `INV_MCP_APPROVAL=server`, write/destructive calls require a one-time HMAC-SHA256 signed grant stored under `INV_MCP_APPROVAL_DIR` (default `%LOCALAPPDATA%\InventorMCP\approvals`). Scoped wildcard grants are disabled; changing any argument invalidates the digest.
- **Document Identity Binding (`document_identity.py`):** Active-document write tools support `document_target={"process_id": <int>, "path": "<abs .ipt/.iam/.idw/.dwg>"}` bound via `ContextVar` to prevent operating on the wrong open Inventor window.
- **Opaque Artifact Access (`artifact_access.py`):** Output files strictly inside `CAD-Workspace\Inventor` can be published under opaque `inv-<hex>-<idx>` IDs with SHA-256 verification on single-handle readback.
- **No Arbitrary Code Execution Tool:** Never expose arbitrary Python/iLogic/VBA execution tools over MCP; wrap verified operations in `scripts/inv_*.py`.

---

## 8. Execution Core & Deterministic Error Recovery (`scripts/core/`)

Use `scripts/core/` when orchestrating multi-step workflows or diagnosing failures:
- `core.state`: Enforces valid `RunStatus` / `StepStatus` transitions (blocks illegal `FAILED -> COMPLETED` or `BLOCKED -> COMPLETED` jumps).
- `core.verification`: Aggregates checks with `BLOCKED > FAIL > WARN > PASS`; missing evidence fails closed to `BLOCKED`.
- `core.recovery`: Classifies Inventor-specific COM failures deterministically without blind retries:
  - `MK_E_UNAVAILABLE` (`-2147221021`) / UAC ROT mismatch -> `USER_ACTION_REQUIRED` (align UAC privilege level / dismiss modal dialogs).
  - `CO_E_NOTINITIALIZED` (`-2147221008`) / `CoInitialize` -> `ENVIRONMENT_MISSING` (call `pythoncom.CoInitialize()` on worker thread).
  - `RPC_E_CALL_REJECTED` (`-2147418111`) -> `TRANSIENT` (bounded retry up to `DEFAULT_MAX_RETRIES=2`).
  - `TransactionManager` abort -> `TOOL_UNAVAILABLE` -> `replan_required` (inspect sketch/units/parameters before retrying).
  - Missing `.ipj` or Metric templates -> `ENVIRONMENT_MISSING` (activate `.ipj` / set `INV_DRAWING_TEMPLATE`).
  - Post-2021 `Major` version mismatch -> `CAPABILITY_GAP` (fall back to `Major 25` equivalents).
  - Out-of-workspace path or unapproved write -> `POLICY_BLOCKED` (recovery bypass forbidden).

---

## 9. Unwrapped Inventor API Rules

When a task requires an Autodesk Inventor COM API not yet wrapped in `scripts/inv_*.py`:
1. Check `references/inventor-api-matrix.md` and `inv_capability_probe` first to confirm whether the API exists on the active `SoftwareVersion.Major`.
2. Never guess COM enum integer values, 1-based collection indices, or `cm` vs `mm` unit expectations from memory; verify against official Autodesk Inventor API documentation or live type-library inspection.
3. Wrap mutating calls in `silent_operation(app)` and `inventor_transaction(app, doc, name)`, validate every returned COM object for `None`, and run `doc.Update2(True)` + PNG visual review.
4. Promote stable, verified wrappers into `scripts/inv_*.py` with unit tests under `tests/`.

---

## 10. Reference Documentation

- **Inventor API & Version Matrix (Major 25-31):** `references/inventor-api-matrix.md`
- **Vietnamese Mechanical Engineering Standards (TCVN / ISO — STV Mechanical Standard):** `references/tcvn_mechanical.md`, `standards/SKILL.md`
- **Company Templates & VBA/iLogic Automation Spec:** `references/company_template_vba_spec.md`
- **Living 3D Modeling & 2D Drafting Lessons Playbook:** `references/modeling_drafting_lessons.md`
- **SolidWorks-to-Inventor Clone & Port Map:** `references/clone_port_map.md`
