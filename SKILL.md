---
name: inventor-automation-skill
description: Standalone Python COM automation and MCP server skill for Autodesk Inventor (multi-version compatible 2021-2027, Major 25-31). Enforces MMGS-to-cm unit conversion, 1-based COM indexing, capability gating, transaction/silent guards, and strict CAD workspace separation.
---

# Autodesk Inventor Automation Skill (2021-2027)

This skill provides a standalone, 100% English Python COM automation toolkit and MCP server (`inventor-mcp`) for **Autodesk Inventor** spanning **Inventor 2021 (Major 25)** through **Inventor 2027 (Major 31)**.

## 1. Strict Workspace & Isolation Boundaries

| Boundary | Path / Rule |
| :--- | :--- |
| **Skill & Code Repository** | `D:\Antigravity\CAD-CAM-CAE\Inventor-Automation\inventor-automation-skill` |
| **Python Runtime** | `.\.venv\Scripts\python.exe` (Python 3.13 with `pywin32`, `comtypes`, `mcp`, `pydantic`, `pytest`) |
| **CAD Output Root** | `D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor` |
| **Artifact Isolation Rule** | **NEVER** write `.ipt`, `.iam`, `.idw`, `.dwg`, `.step`, `.stp`, `.pdf`, `.png`, or scratch logs inside the Git repository. All generated CAD models, drawings, exports, and viewport captures MUST reside under `D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor`. |
| **Cross-Repo Isolation** | **NEVER** modify files outside this repository (especially `Solidworks-Automation`). |
| **Language Policy** | 100% technical English in all code, docs, logs, JSON outputs, and MCP metadata. |

## 2. Hard Inventor 2021-2027 COM Architecture Rules

### 2.1 MMGS-to-cm Unit Discipline
Autodesk Inventor COM internal database units are ALWAYS:
- **Length:** centimeters (`cm`)
- **Angle:** radians (`rad`)
- **Mass:** kilograms (`kg`)

All external CLI flags, MCP tool parameters, and engineering specifications use **MMGS** (`mm`, `deg`, `g`/`kg`). Always convert through centralized helpers in `scripts/inv_connect.py`:
- `mm_to_cm(mm)` / `cm_to_mm(cm)`
- `deg_to_rad(deg)` / `rad_to_deg(rad)`

Never hardcode inline `/ 10` or `* 10` conversions in feature scripts.

### 2.2 Strict 1-Based COM Collection Indexing
Inventor COM collections (`Documents`, `Occurrences`, `ExtrudeFeatures`, `WorkPlanes`, `ApplicationAddIns`, etc.) are **1-based** (`Item(1)` through `Item(Count)`).
- Never assume 0-based indexing on any COM collection.
- Always iterate with `iter_com_collection(collection)` or access with `get_com_item(collection, index)` from `scripts/inv_connect.py`.

### 2.3 Explicit Integer Constants (No `gencache`)
Never rely on `win32com.client.gencache` or `win32com.client.constants`, which are fragile across side-by-side Inventor installations (e.g., 2021 and 2023 on the same machine).
- Import verified integer constants and Translator Add-in CLSIDs from `scripts/inv_enums.py`.
- Key Document types: `kPartDocumentObject = 12290`, `kAssemblyDocumentObject = 12291`, `kDrawingDocumentObject = 12292`.
- Translator CLSIDs:
  - STEP: `{90AF7F40-0C01-11D5-8E83-0010B541CD80}`
  - PDF: `{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}`

### 2.4 Multi-Version Attach-First & Capability Gating
When multiple Inventor versions (e.g., 2021 and 2023) are installed side by side:
1. Always attach to the currently running instance first via `GetActiveObject("Inventor.Application")`.
2. Only call `Dispatch("Inventor.Application")` when `allow_launch=True` is explicitly requested (with `Visible = True`).
3. Ensure Python and Inventor run at the **same Windows UAC privilege level**; otherwise Windows COM ROT isolates an elevated Inventor process from a standard-user Python client (`MK_E_UNAVAILABLE` / `-2147221021`).
4. Gate post-2021 APIs using `SoftwareVersion.Major` via `inv_capability_probe`:
   - **Baseline (`Major >= 25`, 2021+):** Core Sketch, Part, Assembly, Drawing, STEP/PDF/PNG export, `RepresentationsManager`.
   - **`Major >= 26` (2022+):** `model_states`.
   - **`Major >= 27` (2023+):** `mark_feature`.
   - **`Major >= 30` (2026+):** `sketch_based_breaks`, `detail_view_id_tag`.
   - **`Major >= 31` (2027+):** `slot_feature`, `replace_bom_view`, `browser_folder`.
5. **Default Slot Strategy:** Always default to `PlanarSketch + ExtrudeCut` unless `inv_capability_probe` confirms `slot_feature == True` (`Major >= 31`).

### 2.5 Reliability Guards
Wrap mutating COM operations with context managers from `scripts/inv_connect.py`:
- `with silent_operation(app):` sets `app.SilentOperation = True` and guarantees restoration in `finally`.
- `with inventor_transaction(app, doc, "Feature Name"):` wraps edits in `TransactionManager.StartTransaction(doc, name)`, calling `End()` on success and `Abort()` on exception.

## 3. MCP Discovery Workflow (`inv_*`)

The FastMCP server (`mcp-server/server.py`) runs over `stdio` and supports `INV_MCP_DISCOVERY`:
- **`"search"` (Default):** Exposes ONLY three lightweight top-level tools to keep context clean:
  1. `inv_search_tools(query, category, limit)` — discover `inv_*` tools by keyword or category.
  2. `inv_describe_tool(tool_name)` — inspect exact input schema, description, and minimum Inventor Major version.
  3. `inv_call_tool(tool_name, arguments)` — execute any registered `inv_*` tool.
- **`"full"`:** Exposes all registered `inv_*` tools directly at the MCP top level.

### Phase 0 Registered Tools
| Tool Name | Purpose |
| :--- | :--- |
| `inv_connect_status` | Check live Inventor COM attachment, version, and open document count |
| `inv_doctor` | Full environment, Python, dependency, COM, template, translator, and workspace diagnostic |
| `inv_capability_probe` | Detect Inventor version (`Major`), capability flags, active `.ipj`, Metric templates, and Translators |
| `inv_list_documents` | List open Inventor documents using 1-based COM indexing |
| `inv_get_active_document_info` | Inspect active document metadata, type, dirty flag, and units |
| `inv_capture_view_png` | Save active viewport PNG strictly into `D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor` |

### Recommended Startup Sequence
1. Run `inv_doctor` (or `.\.venv\Scripts\python.exe scripts/inv_doctor.py`) to verify runtime, COM connectivity, active project, Metric templates, and workspace writability.
2. Run `inv_capability_probe` (or `.\.venv\Scripts\python.exe scripts/inv_capability_probe.py`) to confirm `Major` version and feature flags before invoking any modeling or drawing tool.
3. Discover and call subsequent `inv_*` tools via `inv_search_tools` -> `inv_describe_tool` -> `inv_call_tool`.

## 4. Reference Documentation

- **Inventor API & Version Matrix:** `references/inventor-api-matrix.md` — Detailed Major 25-31 compatibility matrix, COM rules, Metric template resolution, and STEP/PDF Translator Add-in configuration.
- **Vietnamese Mechanical Engineering Standards (TCVN / ISO):** `references/tcvn_mechanical.md` — First-Angle projection, MMGS drafting baselines, sheet formats, tolerances, fits (`H7/g6`, `H7/k6`), GD&T, and surface roughness rules applicable to ISO/TCVN mechanical drawings.
