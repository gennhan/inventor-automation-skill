---
name: inventor-automation-skill
description: Standalone Python COM automation, engineering intelligence (DFM/DRC/Audit/Drive Sizing), and governed MCP server skill for Autodesk Inventor (multi-version compatible 2021-2027, Major 25-31). Enforces MMGS-to-cm unit conversion, 1-based COM indexing, capability gating, TransactionManager & SilentOperation guards, mandatory rebuild & visual PNG review loops, TCVN/ISO First-Angle drafting standards, and strict CAD workspace separation.
---

# Autodesk Inventor Automation Skill (2021-2027)

This skill provides a standalone, 100% technical English Python COM automation toolkit, CAD-agnostic engineering intelligence suite (DFM, DRC, Design Audit, Drive Sizing), execution-core recovery layer, and governed MCP server (`inventor-mcp`) for **Autodesk Inventor** spanning **Inventor 2021 (`Major 25`)** through **Inventor 2027 (`Major 31`)**.

---

## 1. Engineering Standards Priority (Mandatory Override)

- **Default Standard:** Strictly default to **TCVN (Vietnamese Mechanical Standards)** and **ISO** (`ISO` drafting standard, `MMGS` units, **First-Angle Projection** `kFirstAngleProjection = 41729`).
- **Mandatory Reference Loading:** Always read `references/tcvn_mechanical.md` before creating, configuring, or reviewing any 2D drawing (`.idw` / `.dwg`), limit/fit (`H7/g6`, `H7/k6`), GD&T frame, surface roughness callout, or weldment.
- **GB/T, GB & JB/T Reference Only:** Treat any `GB/T`, `GB`, or `JB/T` tables as **reference only** unless the user explicitly requests Chinese drafting standards.
- **No Fabricated TCVN Codes:** Never guess or invent undocumented TCVN codes; fall back to the harmonized `ISO` equivalent and flag it for user verification.

---

## 2. Strict Workspace, Isolation & Live Inspection Defaults (Mandatory Override)

| Boundary | Path / Rule |
| :--- | :--- |
| **Skill & Code Repository** | `D:\Antigravity\CAD-CAM-CAE\Inventor-Automation\inventor-automation-skill` |
| **Python Runtime** | `.\.venv\Scripts\python.exe` (Python 3.13+ with `pywin32`, `comtypes`, `mcp`, `pydantic`, `pytest`) |
| **CAD Output Root** | `D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor` (configurable via `INV_WORKSPACE_DIR` or `INV_CAD_WORKSPACE`) |
| **Artifact Isolation Rule** | **NEVER** write `.ipt`, `.iam`, `.idw`, `.dwg`, `.step`, `.stp`, `.pdf`, `.png`, report JSONs, or scratch logs inside the Git repository. All generated CAD models, drawings, exports, reports, and viewport captures MUST reside under `CAD-Workspace\Inventor`. |
| **Cross-Repo Isolation** | **NEVER** modify, write, or delete files outside this repository (especially `Solidworks-Automation\`). |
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
- Resolve templates through `resolve_metric_templates(app)` which searches exact Metric/ISO names (`Standard (mm).ipt`, `Sheet Metal (mm).ipt`, `Standard (mm).iam`, `ISO.idw`, `ISO.dwg`), generic company names (`Standard.ipt`, `Standard.iam`), 1-level subfolders (skipping `OldVersions`), and Public Documents Metric fallbacks.
- Set `INV_DRAWING_TEMPLATE` to pin a specific custom company `.idw` or `.dwg` title-block template.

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

### Implemented Modules (Phase 0 + Phase 1A)

| Engineering Task | Script / Module | MCP Tool / Reference |
| :--- | :--- | :--- |
| Environment & COM health diagnostics | `scripts/inv_doctor.py` | `inv_doctor` |
| Version & `Major 25-31` capability gating | `scripts/inv_capability_probe.py` | `inv_capability_probe`, `references/inventor-api-matrix.md` |
| COM attach, `mm_to_cm`, 1-based helpers, guards | `scripts/inv_connect.py`, `scripts/inv_enums.py` | `inv_connect_status`, `inv_list_documents`, `inv_get_active_document_info` |
| Viewport PNG capture (workspace-confined) | `mcp-server/server.py` | `inv_capture_view_png` |
| DFM manufacturability risk review | `scripts/dfm_review.py`, `scripts/dfm_profiles.py` | `inv_dfm_review` |
| Design Rule Check (DRC) & industry rule packs | `scripts/design_rule_check.py`, `scripts/design_rule_profiles.py`, `scripts/fastener_audit.py` | `inv_design_rule_check`, `profiles/drc/*.json` |
| Traceable Design Audit (waivers, diff, risk, regression) | `scripts/design_audit.py` | `inv_design_audit` |
| Lead-screw / belt motor torque & inertia sizing | `scripts/drive_sizing.py` | `inv_drive_sizing` |
| Versionable parametric part spec validation | `scripts/design_spec.py` | Pure Python validator & geometry comparator |
| Execution core, verification & Inventor COM recovery | `scripts/core/` (`state`, `verification`, `recovery`, `execution`, `capability`, `trace`) | Deterministic error classification (`MK_E_UNAVAILABLE`, `CoInitialize`, `Transaction` abort, etc.) |
| Governed MCP server & policy/approval/identity | `mcp-server/` (`server`, `discovery`, `gate`, `policy`, `approval`, `document_identity`, `artifact_access`) | `inv_search_tools`, `inv_describe_tool`, `inv_call_tool` |
| TCVN / ISO mechanical drafting standards | - | `references/tcvn_mechanical.md` |
| SolidWorks-to-Inventor port roadmap | - | `references/clone_port_map.md` |
| Static skill integrity & English-only check | `scripts/validate_skill.py` | CI / pre-commit check |

### Planned CAD-Specific Modules (Phases 1B, 2, 3)
See `references/clone_port_map.md` for the exact port map covering:
- **Phase 1B:** `inv_session.py`, `inv_part.py`, `inv_sketch_quality.py`, `inv_hole_features.py`, `inv_pattern.py`, `inv_edge_select.py`, `inv_measure.py`, `inv_export.py`, `inv_review.py`, `inv_appearance.py`, `inv_build_from_spec.py`.
- **Phase 2:** `inv_drawing_spec.py`, `inv_drawing.py`, `inv_drawing_package.py`, `inv_drawing_review.py`, `inv_gdt_annotation.py`, `inv_tolerance_extract.py`.
- **Phase 3:** `inv_assembly.py`, `inv_sheet_metal.py`, `inv_weldment.py`, `inv_document_data.py`, `inv_delivery.py`, `inv_file_rename.py`, `inv_standard_parts.py`.

---

## 6. Structured Engineering Execution Workflow

Follow this disciplined sequence on every mechanical modeling or engineering review task:

1. **Preflight & Capability Gate:** Run `inv_doctor` and `inv_capability_probe`. Confirm `Major >= 25`, active `.ipj`, Metric templates, Translator Add-ins, and `CAD-Workspace\Inventor` writability. Never assume post-2021 APIs exist without probe confirmation.
2. **Upfront Engineering Screening (CAD-Agnostic):**
   - Validate parametric part specifications via `scripts/design_spec.py::validate_design_spec()`.
   - Run `inv_dfm_review` (`machining`, `sheet_metal`, `laser_cutting`, `3d_printing`, `injection_molding`) with applicable supplier profiles; missing material, wall thickness, K-factor, kerf, or build volume blocks unattended DFM sign-off.
   - Run `inv_design_rule_check` (with built-in rule packs `machined_bracket`, `sheet_metal_panel`, `drilling_panel`, or `injection_shell`) and `inv_drive_sizing` for linear-axis mechanisms.
   - Track design iterations with `inv_design_audit` (fingerprints, dated waivers, weighted risk scores, and non-regression gate). All engineering reports retain `reviewRequired=True`.
3. **Structured Build Sequence (CNC / Brackets / Perforated Parts):**
   - Always build inside `silent_operation(app)` and atomic `inventor_transaction(app, doc, label)` blocks.
   - Follow the stable feature order: **Base Solid -> External Fillets/Chamfers -> Hole/Slot Cuts -> Hole-Edge Chamfers -> Cosmetic/Appearance -> Rebuild & Review**.
   - Keep sketches fully constrained (`PlanarSketch.ConstraintStatus`); never substitute batch `Ground`/`Fix` constraints for real parametric dimensions.
   - Use `PlanarSketch + ExtrudeCut` for slots unless `Major >= 31` (`slot_feature=True`).
4. **Mandatory Rebuild & Geometry Health Verification:**
   - Call `doc.Update2(True)` (or `doc.Rebuild2(True)` when full geometry refresh is needed) after every modeling sequence.
   - Verify non-null feature objects, zero sick/failed features (`HealthStatus`), and read back B-Rep envelope (`SurfaceBody.RangeBox`, converted `cm -> mm`), mass (`MassProperties.Mass`), and hole count/positions against `design_spec.compare_verification()`.
   - Never claim task completion if any execution flag is `False`, rebuild fails, verification returns `BLOCKED`/`FAIL`, or required evidence is missing (enforced by `scripts/core/execution.py` and `scripts/core/verification.py`).
5. **Visual PNG Inspection Loop (Mandatory):**
   - Frame the model (`ActiveView.Fit()`) and capture viewport PNGs strictly inside `CAD-Workspace\Inventor` via `inv_capture_view_png` (isometric plus front/top/right orthographic views for complex parts).
   - Visually inspect every captured PNG to verify the main body exists, proportions/orientations match intent, holes/slots pierce cleanly, there are no floating or intersecting bodies, and appearances are accurate.
   - If any geometric or visual defect is found, fix the script, rebuild, re-capture, and re-verify before reporting.
6. **TCVN / ISO 2D Drafting & Delivery Discipline:**
   - Load `references/tcvn_mechanical.md` before creating or reviewing `.idw`/`.dwg` drawings.
   - Never treat a schematic outline as a manufacturable drawing: every hole, slot, port, boss, and overall/wall dimension must carry explicit size, quantity, and locating dimensions.
   - Enforce **First-Angle Projection**, MMGS units, ISO/TCVN 2:1 line-weight hierarchy, hole-basis fits (`H7/g6`, `H7/k6`), and general tolerance notes (`TCVN 2263-1` / `ISO 2768-mK`).
   - Use hole/slot tables for dense patterns; never use long leaders as substitutes for dimension chains, and never permit overlapping text, crossed leaders, or title-block intrusions.
   - Export STEP/PDF strictly via verified Translator Add-in CLSIDs into `CAD-Workspace\Inventor` and visually inspect rendered sheets before delivery.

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
- **Vietnamese Mechanical Engineering Standards (TCVN / ISO):** `references/tcvn_mechanical.md`
- **SolidWorks-to-Inventor Clone & Port Map:** `references/clone_port_map.md`
