"""FastMCP stdio server for Autodesk Inventor COM automation and engineering checks.

Discovery Modes (controlled via INV_MCP_DISCOVERY):
- "search" (default): Exposes ONLY `inv_search_tools`, `inv_describe_tool`, and `inv_call_tool`
  at the MCP top level while keeping all `inv_*` tools inside the ToolRegistry & ToolGate.
- "full": Exposes all registered `inv_*` tools directly at the MCP top level.

Governance (controlled via INV_MCP_APPROVAL):
- Default "auto" resolves to "task" in search mode and "client" in full mode.
- Policy side-effect classification (`policy.py`), document identity binding
  (`document_identity.py`), and one-time approval ledger (`approval.py`) are
  enforced uniformly through `ToolGate`.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Compatible with both mcp 2.x (MCPServer) and mcp 1.x (FastMCP)
try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]

_MCP_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _MCP_DIR.parent
_SCRIPTS_DIR = _REPO_ROOT / "scripts"

for _path in (str(_MCP_DIR), str(_SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from approval import ApprovalLedger  # noqa: E402
from artifact_access import ArtifactAccess, default_workspace_root  # noqa: E402
from design_audit import assert_no_regression, summarize_audit  # noqa: E402
from design_rule_check import build_drc_report, write_drc_report  # noqa: E402
from dfm_review import build_dfm_report, write_dfm_report  # noqa: E402
from discovery import ToolEntry, ToolRegistry  # noqa: E402
from drive_sizing import evaluate_drive  # noqa: E402
from gate import ToolError, ToolGate  # noqa: E402
from inv_capability_probe import probe_inventor  # noqa: E402
from inv_connect import (  # noqa: E402
    connect_inventor,
    detect_running_inventor_processes,
    ensure_inside_cad_workspace,
    iter_com_collection,
)
from inv_doctor import run_doctor  # noqa: E402
from inv_edge_select import preview_select_edges, preview_select_faces  # noqa: E402
from inv_entity_reference import inspect_part_entities  # noqa: E402
from inv_enums import (  # noqa: E402
    document_type_name,
    major_to_year,
    units_type_name,
)
from inv_session import InventorSession, classify_session_error, get_active_part_document  # noqa: E402
from inv_sketch_quality import audit_active_sketch  # noqa: E402


def _resolve_workspace_output(candidate: str | Path) -> Path:
    """Resolve an output path strictly inside CAD-Workspace\\Inventor."""
    return ensure_inside_cad_workspace(candidate, workspace_root=default_workspace_root())


# ---------------------------------------------------------------------------
# Phase 0 Tool Implementations (Preserved)
# ---------------------------------------------------------------------------


def inv_connect_status(allow_launch: bool = False) -> dict[str, Any]:
    """Check live Autodesk Inventor COM connection status and version metadata."""
    try:
        app = connect_inventor(allow_launch=allow_launch)
    except Exception as exc:
        return {
            "ok": False,
            "connected": False,
            "running_processes": detect_running_inventor_processes(),
            "error": str(exc),
        }

    sw_ver = app.SoftwareVersion
    major = int(sw_ver.Major)
    minor = int(getattr(sw_ver, "Minor", 0))
    display_name = str(getattr(sw_ver, "DisplayName", f"Autodesk Inventor (Major {major})"))

    docs = getattr(app, "Documents", None)
    doc_count = int(getattr(docs, "Count", 0)) if docs is not None else 0
    active_doc = getattr(app, "ActiveDocument", None)

    return {
        "ok": True,
        "connected": True,
        "version": {
            "display_name": display_name,
            "major": major,
            "minor": minor,
            "mapped_year": major_to_year(major),
        },
        "visible": bool(getattr(app, "Visible", True)),
        "open_document_count": doc_count,
        "active_document": getattr(active_doc, "DisplayName", None) if active_doc is not None else None,
    }


def inv_doctor(allow_launch: bool = False) -> dict[str, Any]:
    """Run full Phase 0 environment, COM, template, translator, and workspace diagnostics."""
    return run_doctor(allow_launch=allow_launch)


def inv_capability_probe(allow_launch: bool = False) -> dict[str, Any]:
    """Probe Inventor SoftwareVersion.Major, capability flags, active .ipj, templates, and translators."""
    return probe_inventor(allow_launch=allow_launch)


def inv_list_documents() -> dict[str, Any]:
    """List open Autodesk Inventor documents using strict 1-based COM indexing."""
    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "documents": [], "count": 0, "error": str(exc)}

    documents: list[dict[str, Any]] = []
    for idx, doc in iter_com_collection(app.Documents):
        doc_type = int(getattr(doc, "DocumentType", 12289))
        documents.append(
            {
                "index": idx,
                "display_name": str(getattr(doc, "DisplayName", "")),
                "full_file_name": str(getattr(doc, "FullFileName", "")),
                "document_type": doc_type,
                "document_type_name": document_type_name(doc_type),
                "dirty": bool(getattr(doc, "Dirty", False)),
            }
        )

    return {
        "ok": True,
        "count": len(documents),
        "documents": documents,
    }


def inv_get_active_document_info() -> dict[str, Any]:
    """Return structured metadata for the currently active Autodesk Inventor document."""
    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "has_active_document": False, "error": str(exc)}

    doc = getattr(app, "ActiveDocument", None)
    if doc is None:
        return {
            "ok": True,
            "has_active_document": False,
            "document": None,
        }

    doc_type = int(getattr(doc, "DocumentType", 12289))
    uom = getattr(doc, "UnitsOfMeasure", None)
    units_info: dict[str, Any] | None = None
    if uom is not None:
        length_units = getattr(uom, "LengthUnits", None)
        angle_units = getattr(uom, "AngleUnits", None)
        mass_units = getattr(uom, "MassUnits", None)
        units_info = {
            "length": units_type_name(int(length_units)) if length_units is not None else None,
            "angle": units_type_name(int(angle_units)) if angle_units is not None else None,
            "mass": units_type_name(int(mass_units)) if mass_units is not None else None,
        }

    active_view = getattr(app, "ActiveView", None)
    return {
        "ok": True,
        "has_active_document": True,
        "document": {
            "display_name": str(getattr(doc, "DisplayName", "")),
            "full_file_name": str(getattr(doc, "FullFileName", "")),
            "document_type": doc_type,
            "document_type_name": document_type_name(doc_type),
            "dirty": bool(getattr(doc, "Dirty", False)),
            "units": units_info,
            "has_active_view": active_view is not None,
        },
    }


def inv_capture_view_png(
    output_path: str = "",
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any]:
    """Capture the active Inventor viewport to a PNG strictly inside CAD-Workspace\\Inventor."""
    width_int = int(width)
    height_int = int(height)
    if width_int <= 0 or height_int <= 0:
        return {
            "ok": False,
            "error": f"Capture dimensions must be positive integers; got width={width_int}, height={height_int}.",
        }

    if not output_path or not output_path.strip():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate: str | Path = Path("captures") / f"view_{stamp}.png"
    else:
        candidate = Path(output_path.strip())
        if candidate.suffix.lower() != ".png":
            return {
                "ok": False,
                "error": f"output_path must end with '.png'; got '{output_path}'.",
            }

    try:
        resolved = _resolve_workspace_output(candidate)
    except ValueError as exc:
        return {
            "ok": False,
            "cad_workspace_root": str(default_workspace_root()),
            "error": str(exc),
        }

    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    active_view = getattr(app, "ActiveView", None)
    if active_view is None:
        return {
            "ok": False,
            "error": "No ActiveView is open in Autodesk Inventor to capture.",
        }

    resolved.parent.mkdir(parents=True, exist_ok=True)
    active_view.SaveAsBitmap(str(resolved), width_int, height_int)

    return {
        "ok": True,
        "output_path": str(resolved),
        "width": width_int,
        "height": height_int,
    }


# ---------------------------------------------------------------------------
# Phase 1A CAD-Agnostic Engineering Tool Implementations
# ---------------------------------------------------------------------------


def inv_dfm_review(
    document: str | dict[str, Any],
    process: str = "auto",
    profiles: list[str | dict[str, Any]] | None = None,
    brep_evidence: str | dict[str, Any] | None = None,
    output_path: str = "",
) -> dict[str, Any]:
    """Run Design for Manufacturability (DFM) checks on a NeutralCadDocument."""
    if output_path and output_path.strip():
        try:
            resolved = _resolve_workspace_output(output_path.strip())
        except ValueError as exc:
            return {
                "ok": False,
                "cad_workspace_root": str(default_workspace_root()),
                "error": str(exc),
            }
        report = write_dfm_report(
            document,
            resolved,
            process=process,
            profiles=profiles,
            brep_evidence=brep_evidence,
        )
    else:
        report = build_dfm_report(
            document,
            process=process,
            profiles=profiles,
            brep_evidence=brep_evidence,
        )

    ok = report.get("status") not in {"blocked", "failed"}
    return {"ok": ok, **report}


def inv_design_rule_check(
    document: str | dict[str, Any],
    profiles: list[str | dict[str, Any]] | None = None,
    rule_packs: list[str] | None = None,
    baseline: str | dict[str, Any] | None = None,
    waivers: list[dict[str, Any]] | None = None,
    as_of_date: str | None = None,
    regression_gate: bool = False,
    regression_tolerance: float = 0.0,
    output_path: str = "",
) -> dict[str, Any]:
    """Run Design Rule Checks (DRC) on a NeutralCadDocument with optional rule packs and audit diff."""
    kwargs: dict[str, Any] = {
        "profiles": profiles,
        "rule_packs": rule_packs,
        "baseline": baseline,
        "waivers": waivers,
        "as_of_date": as_of_date,
        "regression_gate": regression_gate,
        "regression_tolerance": regression_tolerance,
    }
    if output_path and output_path.strip():
        try:
            resolved = _resolve_workspace_output(output_path.strip())
        except ValueError as exc:
            return {
                "ok": False,
                "cad_workspace_root": str(default_workspace_root()),
                "error": str(exc),
            }
        report = write_drc_report(document, resolved, **kwargs)
    else:
        report = build_drc_report(document, **kwargs)

    ok = report.get("status") not in {"blocked", "fail"}
    return {"ok": ok, **report}


def inv_design_audit(
    checks: list[dict[str, Any]],
    baseline_checks: list[dict[str, Any]] | None = None,
    waivers: list[dict[str, Any]] | None = None,
    as_of_date: str | None = None,
    risk_weights: dict[str, float] | None = None,
    check_regression: bool = False,
    regression_tolerance: float = 0.0,
    block_new_severities: list[str] | None = None,
) -> dict[str, Any]:
    """Run traceable design audit: fingerprints, waivers, risk score, diff, and regression gate."""
    audit = summarize_audit(
        checks,
        baseline_checks=baseline_checks,
        waivers=waivers,
        as_of_date=as_of_date,
        risk_weights=risk_weights,
    )
    regression = None
    if check_regression:
        if baseline_checks is None:
            return {
                "ok": False,
                "error": "check_regression=True requires baseline_checks.",
            }
        regression = assert_no_regression(
            baseline_checks,
            audit["checks"],
            weights=risk_weights,
            tolerance=regression_tolerance,
            block_new_severities=tuple(block_new_severities or ("critical",)),
        )
        audit["regressionGate"] = regression

    ok = audit["gatedStatus"] != "fail" and (regression is None or bool(regression.get("passed")))
    return {"ok": ok, **audit}


def inv_drive_sizing(
    spec: dict[str, Any],
    limits: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run preliminary lead-screw or belt linear-axis motor torque, speed, inertia, and brake sizing."""
    try:
        result = evaluate_drive(spec, limits=limits)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    has_fail = any(check.get("status") == "fail" for check in result.get("checks", []))
    return {"ok": not has_fail, **result}


# ---------------------------------------------------------------------------
# Phase 1B-1a Read-Only Session, B-Rep, Selection Preview & Sketch Audit Tools
# ---------------------------------------------------------------------------


def inv_session_snapshot() -> dict[str, Any]:
    """Return a read-only snapshot of the attached Inventor session, active .ipj, and Origin planes."""
    try:
        app = connect_inventor(allow_launch=False)
        inv = InventorSession(app=app, keep_open=True, ensure_visible=False, zoom_to_fit=False)
        return inv.snapshot()
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


def inv_inspect_entities(
    body_index: int | None = None,
    include_faces: bool = True,
    include_edges: bool = True,
    max_faces: int = 200,
    max_edges: int = 500,
) -> dict[str, Any]:
    """Inspect B-Rep bodies, faces, and edges of the active PartDocument in MMGS with geometry signatures."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return inspect_part_entities(
            part_doc,
            body_index=body_index,
            include_faces=include_faces,
            include_edges=include_edges,
            max_faces=max_faces,
            max_edges=max_edges,
        )
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


def inv_select_edges_preview(
    edge_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    body_index: int | None = None,
    compound_mode: str = "union",
) -> dict[str, Any]:
    """Preview programmatic B-Rep edge selection filters on the active part without mutating it."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return preview_select_edges(
            part_doc,
            edge_spec=edge_spec,
            body_index=body_index,
            compound_mode=compound_mode,
        )
    except Exception as exc:
        return {"ok": False, "status": "error", **classify_session_error(exc)}


def inv_select_faces_preview(
    face_spec: dict[str, Any] | None = None,
    body_index: int | None = None,
) -> dict[str, Any]:
    """Preview programmatic B-Rep face selection filters on the active part without mutating it."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return preview_select_faces(
            part_doc,
            face_spec=face_spec,
            body_index=body_index,
        )
    except Exception as exc:
        return {"ok": False, "status": "error", **classify_session_error(exc)}


def inv_check_sketch_quality(
    sketch_name: str | None = None,
    check_profiles: bool = True,
) -> dict[str, Any]:
    """Audit active or named PlanarSketch(es) for constraint status, mm/deg dimensions, and loop health."""
    try:
        app = connect_inventor(allow_launch=False)
        return audit_active_sketch(
            app,
            sketch_name=sketch_name,
            check_profiles=check_profiles,
        )
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Registry Construction
# ---------------------------------------------------------------------------


def build_registry() -> ToolRegistry:
    """Create and populate the Autodesk Inventor `inv_*` ToolRegistry."""
    reg = ToolRegistry()

    # Phase 0 Tools
    reg.register(
        ToolEntry(
            name="inv_connect_status",
            category="diagnostics",
            summary="Check live Autodesk Inventor COM attachment, version, and open document count.",
            description=(
                "Attaches to the running Autodesk Inventor instance via GetActiveObject('Inventor.Application') "
                "and reports version metadata, visibility, active document name, and open document count."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("connect", "status", "com", "version", "running", "attach"),
            min_major=25,
            effect="read",
            handler=inv_connect_status,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_doctor",
            category="diagnostics",
            summary="Run full Phase 0 environment, COM, template, translator, and workspace diagnostics.",
            description=(
                "Verifies Python 3.13 runtime, required dependencies (pywin32, comtypes, mcp, pydantic), "
                "CAD-Workspace\\Inventor writability, running Inventor COM connectivity, Major >= 25, "
                "active .ipj project, Metric templates, and STEP/PDF Translator Add-ins."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("doctor", "health", "diagnostics", "check", "templates", "translators", "workspace"),
            min_major=25,
            effect="read",
            handler=inv_doctor,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_capability_probe",
            category="diagnostics",
            summary="Detect Inventor version (Major 25-31), capability flags, active .ipj, and templates.",
            description=(
                "Probes SoftwareVersion.Major (2021-2027), computes version-gated capability flags "
                "(model_states, mark_feature, sketch_based_breaks, slot_feature, etc.), recommends slot strategy, "
                "and inspects active Design Project, Metric templates, and STEP/PDF Translator Add-ins."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("capability", "probe", "version", "major", "gating", "slot", "model_states", "ipj"),
            min_major=25,
            effect="read",
            handler=inv_capability_probe,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_documents",
            category="documents",
            summary="List all open Autodesk Inventor documents using 1-based COM indexing.",
            description=(
                "Enumerates app.Documents using strict 1-based indexing (Item(1)..Item(Count)) and returns "
                "each document's index, display name, file path, DocumentTypeEnum integer, type label, and dirty flag."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("documents", "list", "open", "part", "assembly", "drawing"),
            min_major=25,
            effect="read",
            handler=inv_list_documents,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_get_active_document_info",
            category="documents",
            summary="Inspect the currently active Autodesk Inventor document metadata and units.",
            description=(
                "Reads app.ActiveDocument and reports display name, full file path, document type, dirty state, "
                "UnitsOfMeasure (length, angle, mass), and whether an ActiveView is available."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("active", "document", "info", "metadata", "units", "mmgs"),
            min_major=25,
            effect="read",
            handler=inv_get_active_document_info,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_capture_view_png",
            category="viewport",
            summary="Capture the active Inventor viewport to PNG inside CAD-Workspace\\Inventor.",
            description=(
                "Calls ActiveView.SaveAsBitmap(output_path, width, height) to save a PNG screenshot. "
                "Strictly enforces that output_path resolves inside D:\\Antigravity\\CAD-CAM-CAE\\CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": "string",
                        "default": "",
                        "description": (
                            "Target .png path (relative to CAD-Workspace\\Inventor or absolute path inside it). "
                            "Defaults to captures/view_<timestamp>.png."
                        ),
                    },
                    "width": {
                        "type": "integer",
                        "default": 1280,
                        "minimum": 1,
                        "description": "Output image width in pixels.",
                    },
                    "height": {
                        "type": "integer",
                        "default": 720,
                        "minimum": 1,
                        "description": "Output image height in pixels.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("capture", "screenshot", "png", "viewport", "bitmap", "view", "image"),
            min_major=25,
            effect="write",
            handler=inv_capture_view_png,
        )
    )

    # Phase 1A Engineering Intelligence Tools
    reg.register(
        ToolEntry(
            name="inv_dfm_review",
            category="engineering",
            summary="Run Design for Manufacturability (DFM) checks for machining, sheet metal, laser, 3DP, or molding.",
            description=(
                "Evaluates a NeutralCadDocument JSON file or inline object against process DFM rules, "
                "optional supplier capability profiles (merged by strict intersection), and optional "
                "verified B-Rep evidence (inventor_brep or headless_occt). Optionally writes a versioned "
                "JSON report inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "required": ["document"],
                "properties": {
                    "document": {
                        "description": "Path to NeutralCadDocument JSON or inline NeutralCadDocument object.",
                    },
                    "process": {
                        "type": "string",
                        "default": "auto",
                        "description": "Manufacturing process: auto, machining, sheet_metal, laser_cutting, 3d_printing, or injection_molding.",
                    },
                    "profiles": {
                        "type": "array",
                        "description": "Optional list of DFM profile dicts or JSON file paths.",
                    },
                    "brep_evidence": {
                        "description": "Optional verified inventor_brep or headless_occt B-Rep evidence dict or JSON path.",
                    },
                    "output_path": {
                        "type": "string",
                        "default": "",
                        "description": "Optional report JSON output path inside CAD-Workspace\\Inventor.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("dfm", "manufacturability", "machining", "sheet_metal", "laser", "3d_printing", "molding", "profile"),
            min_major=25,
            effect="read",
            handler=inv_dfm_review,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_design_rule_check",
            category="engineering",
            summary="Run Design Rule Checks (DRC) on geometry, holes, fasteners, standard parts, assembly, and drives.",
            description=(
                "Evaluates NeutralCadDocument design-intent rules with optional industry rule packs "
                "(machined_bracket, sheet_metal_panel, drilling_panel, injection_shell), custom DRC profiles, "
                "dated waivers, baseline diff, and non-regression gating. Optionally writes a versioned report "
                "JSON inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "required": ["document"],
                "properties": {
                    "document": {
                        "description": "Path to NeutralCadDocument JSON or inline NeutralCadDocument object.",
                    },
                    "profiles": {
                        "type": "array",
                        "description": "Optional list of DRC profile dicts or JSON file paths.",
                    },
                    "rule_packs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional built-in rule pack names (e.g. machined_bracket, sheet_metal_panel).",
                    },
                    "baseline": {
                        "description": "Optional previous DRC report dict or JSON path for diff / regression gate.",
                    },
                    "waivers": {
                        "type": "array",
                        "description": "Optional waiver records ({fingerprint|ruleId, reason, owner, expiresOn}).",
                    },
                    "as_of_date": {
                        "type": "string",
                        "description": "Optional ISO YYYY-MM-DD date for waiver validity evaluation.",
                    },
                    "regression_gate": {
                        "type": "boolean",
                        "default": False,
                        "description": "Enable non-regression gate against baseline.",
                    },
                    "regression_tolerance": {
                        "type": "number",
                        "default": 0.0,
                        "description": "Allowed risk score increase tolerance for regression gate.",
                    },
                    "output_path": {
                        "type": "string",
                        "default": "",
                        "description": "Optional report JSON output path inside CAD-Workspace\\Inventor.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("drc", "design", "rule", "check", "holes", "ligament", "fastener", "gear", "spring", "audit"),
            min_major=25,
            effect="read",
            handler=inv_design_rule_check,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_design_audit",
            category="engineering",
            summary="Fingerprint checks, apply dated waivers, compute risk score, diff baselines, and enforce non-regression.",
            description=(
                "Pure-function traceable design audit over DRC/DFM check lists: attaches deterministic finding "
                "fingerprints, evaluates active/expired/unused waivers, calculates weighted risk bands, diffs "
                "new/fixed/persisting findings, and optionally runs the non-regression gate."
            ),
            input_schema={
                "type": "object",
                "required": ["checks"],
                "properties": {
                    "checks": {
                        "type": "array",
                        "description": "Current list of check dictionaries.",
                    },
                    "baseline_checks": {
                        "type": "array",
                        "description": "Optional baseline check list for incremental diff and regression check.",
                    },
                    "waivers": {
                        "type": "array",
                        "description": "Optional list of waiver objects ({fingerprint|ruleId, reason, owner, expiresOn}).",
                    },
                    "as_of_date": {
                        "type": "string",
                        "description": "Optional ISO YYYY-MM-DD date for waiver expiration checks.",
                    },
                    "risk_weights": {
                        "type": "object",
                        "description": "Optional severity-to-weight overrides.",
                    },
                    "check_regression": {
                        "type": "boolean",
                        "default": False,
                        "description": "Run assert_no_regression against baseline_checks.",
                    },
                    "regression_tolerance": {
                        "type": "number",
                        "default": 0.0,
                        "description": "Allowed risk score increase tolerance.",
                    },
                    "block_new_severities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Severities that block regression pass when newly introduced (default: ['critical']).",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("audit", "waiver", "fingerprint", "diff", "risk", "regression", "gate"),
            min_major=25,
            effect="read",
            handler=inv_design_audit,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_drive_sizing",
            category="engineering",
            summary="Preliminary motor torque, RMS, speed, inertia-ratio, and brake sizing for lead-screw or belt axes.",
            description=(
                "Computes trapezoidal/triangular motion profiles, peak and RMS motor shaft torques, max RPM, "
                "reflected load-to-rotor inertia ratio, and vertical/inclined axis brake checks for lead-screw "
                "and belt mechanisms. Always returns reviewRequired=True for engineering verification."
            ),
            input_schema={
                "type": "object",
                "required": ["spec"],
                "properties": {
                    "spec": {
                        "type": "object",
                        "description": "Drive-spec containing load, motion, transmission (lead_screw/belt), and optional motor.",
                    },
                    "limits": {
                        "type": "object",
                        "description": "Optional threshold overrides (driveTorqueSafetyFactor, driveRmsUtilizationMax, driveInertiaRatioWarn, driveInertiaRatioMax).",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("drive", "sizing", "motor", "torque", "rms", "inertia", "lead_screw", "belt", "brake"),
            min_major=25,
            effect="read",
            handler=inv_drive_sizing,
        )
    )

    # Phase 1B-1a Session, B-Rep Topology, Edge/Face Preview & Sketch Quality Tools
    reg.register(
        ToolEntry(
            name="inv_session_snapshot",
            category="diagnostics",
            summary="Capture a read-only snapshot of the attached Inventor session, active .ipj, and Origin planes.",
            description=(
                "Attaches to the running Autodesk Inventor instance without launching a new process and "
                "reports version metadata, active Design Project (.ipj), CAD workspace root, open document "
                "count, active document summary, and 1-based Origin WorkPlanes (YZ, XZ, XY)."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("session", "snapshot", "workplane", "origin", "ipj", "workspace", "active"),
            min_major=25,
            effect="read",
            handler=inv_session_snapshot,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_entities",
            category="inspection",
            summary="Inspect B-Rep SurfaceBodies, Faces, and Edges of the active part in mm with geometry signatures.",
            description=(
                "Traverses PartComponentDefinition.SurfaceBodies using strict 1-based COM indexing and "
                "returns deterministic B1:F#/B1:E# entity IDs, surface/curve types, centroids, normals, "
                "radii/diameters, lengths, areas, convexity, and SHA-256 geometry signatures in mm."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "body_index": {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "description": "Optional 1-based SurfaceBody index to inspect; null inspects all bodies.",
                    },
                    "include_faces": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include face descriptors in the output.",
                    },
                    "include_edges": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include edge descriptors in the output.",
                    },
                    "max_faces": {
                        "type": "integer",
                        "default": 200,
                        "minimum": 0,
                        "description": "Maximum number of faces serialized per body.",
                    },
                    "max_edges": {
                        "type": "integer",
                        "default": 500,
                        "minimum": 0,
                        "description": "Maximum number of edges serialized per body.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("brep", "entities", "faces", "edges", "topology", "signature", "inspect", "geometry"),
            min_major=25,
            effect="read",
            handler=inv_inspect_entities,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_select_edges_preview",
            category="inspection",
            summary="Preview geometric B-Rep edge selection filters (axis, diameter, bbox, convexity) without mutating the model.",
            description=(
                "Evaluates single or compound edge filters (curve_type, axis, length_mm, min/max_length_mm, "
                "circular, diameter_mm, radius_mm, position_mm, target_x/y/z_mm, min/max_x/y/z_mm, convexity) "
                "against the active part and returns matched descriptors, counts, and rejection diagnostics."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "edge_spec": {
                        "description": "Single filter dictionary or list of compound filter dictionaries.",
                    },
                    "body_index": {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "description": "Optional 1-based SurfaceBody index to restrict inspection.",
                    },
                    "compound_mode": {
                        "type": "string",
                        "enum": ["union", "intersection"],
                        "default": "union",
                        "description": "Combination mode when edge_spec is a list of filters.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("edge", "select", "preview", "filter", "fillet", "chamfer", "convex", "concave", "brep"),
            min_major=25,
            effect="read",
            handler=inv_select_edges_preview,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_select_faces_preview",
            category="inspection",
            summary="Preview geometric B-Rep face selection filters (surface_type, normal, area, diameter, bbox) without mutating the model.",
            description=(
                "Evaluates face selection filters (surface_type, normal, signed_normal, min/max_area_mm2, "
                "diameter_mm, radius_mm, target_x/y/z_mm, min/max_x/y/z_mm, feature_name) on the active "
                "part and returns matched face descriptors and rejection diagnostics."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "face_spec": {
                        "type": ["object", "null"],
                        "description": "Geometric face filter dictionary.",
                    },
                    "body_index": {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "description": "Optional 1-based SurfaceBody index to restrict inspection.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("face", "select", "preview", "filter", "plane", "cylinder", "normal", "brep"),
            min_major=25,
            effect="read",
            handler=inv_select_faces_preview,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_check_sketch_quality",
            category="inspection",
            summary="Audit active or named PlanarSketch(es) for constraint status, mm/deg dimensions, Ground count, and open loops.",
            description=(
                "Inspects PlanarSketch.ConstraintStatus, HealthStatus, entity counts (lines, circles, arcs, "
                "splines, construction), GeometricConstraints (including Ground/Fix detection), driving vs. "
                "driven DimensionConstraints converted to mm/deg, degenerate/open loops, and dangling status."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sketch_name": {
                        "type": ["string", "null"],
                        "description": "Optional PlanarSketch name to audit; null audits the active edit sketch or all part sketches.",
                    },
                    "check_profiles": {
                        "type": "boolean",
                        "default": True,
                        "description": "Inspect profile paths and open curve endpoints for open contours.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("sketch", "quality", "constraint", "dimension", "fully_constrained", "ground", "loop", "audit"),
            min_major=25,
            effect="read",
            handler=inv_check_sketch_quality,
        )
    )

    return reg


# ---------------------------------------------------------------------------
# FastMCP Server Factory
# ---------------------------------------------------------------------------

registry = build_registry()


def build_server(
    discovery_mode: str | None = None,
    tool_registry: ToolRegistry | None = None,
    approval_mode: str | None = None,
    ledger: ApprovalLedger | None = None,
    artifact_access: ArtifactAccess | None = None,
) -> tuple[FastMCP, list[str]]:
    """Construct the FastMCP server configured for 'search' (default) or 'full' mode."""
    mode = (discovery_mode or os.environ.get("INV_MCP_DISCOVERY", "search")).strip().lower()
    if mode not in {"search", "full"}:
        mode = "search"

    resolved_approval = (approval_mode or os.environ.get("INV_MCP_APPROVAL", "auto")).strip().lower()
    reg = tool_registry or registry
    gate = ToolGate(
        reg,
        mode=mode,
        approval_mode=resolved_approval,
        ledger=ledger,
        artifact_access=artifact_access,
    )

    server = FastMCP(
        name="inventor-mcp",
        instructions=(
            "Autodesk Inventor (2021-2027) COM automation and engineering review MCP server. "
            "Use inv_search_tools, inv_describe_tool, and inv_call_tool in search discovery mode. "
            "External units are MMGS (mm, deg, g/kg); internal COM units are cm, rad, kg. "
            "Save all CAD artifacts strictly inside D:\\Antigravity\\CAD-CAM-CAE\\CAD-Workspace\\Inventor."
        ),
    )

    exposed: list[str] = []

    if mode == "search":

        @server.tool(name="inv_search_tools")
        def inv_search_tools(
            query: str = "",
            category: str = "",
            limit: int = 10,
        ) -> dict[str, Any]:
            """Search registered Autodesk Inventor `inv_*` tools by keyword or category."""
            return gate.search(query=query, category=category or None, limit=limit)

        @server.tool(name="inv_describe_tool")
        def inv_describe_tool(tool_name: str) -> dict[str, Any]:
            """Describe an Autodesk Inventor `inv_*` tool's full schema, policy effect, and usage."""
            return gate.describe(tool_name)

        @server.tool(name="inv_call_tool")
        def inv_call_tool(
            tool_name: str,
            arguments: dict[str, Any] | None = None,
            document_target: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Invoke any registered Autodesk Inventor `inv_*` tool through the governance gate."""
            try:
                return gate.call_tool(
                    tool_name,
                    arguments,
                    document_target=document_target,
                )
            except ToolError as exc:
                return {
                    "ok": False,
                    "blocked": True,
                    "tool": tool_name,
                    "error": str(exc),
                }

        exposed.extend(["inv_search_tools", "inv_describe_tool", "inv_call_tool"])
    else:
        for tool_name in reg.names():
            entry = reg.get(tool_name)
            if entry is not None:
                server.tool(name=entry.name, description=entry.description)(entry.handler)
                exposed.append(entry.name)

    return server, exposed


mcp, EXPOSED_TOOLS = build_server()


def main() -> None:
    """Run the Autodesk Inventor MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
