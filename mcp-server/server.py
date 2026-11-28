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
from inv_hole_features import (  # noqa: E402
    add_slot,
    create_counterbore_hole,
    create_countersink_hole,
    create_drilled_hole,
    create_spotface_hole,
    create_tapped_hole,
)
from inv_part import (  # noqa: E402
    add_chamfer,
    add_fillet,
    add_shell,
    create_angled_work_plane,
    create_basic_part,
    create_offset_work_plane,
    delete_feature,
    ensure_mmgs_units,
    list_features,
    new_metric_part,
    revolve_profile,
    set_feature_suppressed,
    sketch_and_extrude,
)
from inv_pattern import (  # noqa: E402
    circular_pattern,
    mirror_feature,
    rectangular_pattern,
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
# Phase 1B-1b 3D Part Modeling, ISO Metric Holes/Slots, Patterns & Mirror Tools
# ---------------------------------------------------------------------------


def inv_new_document(
    doc_type: str = "part",
    template_path: str | None = None,
    create_visible: bool = True,
) -> dict[str, Any]:
    """Create a new Metric Autodesk Inventor document (.ipt/.iam/.idw/.dwg) confirming MMGS units."""
    try:
        app = connect_inventor(allow_launch=False)
        key = str(doc_type or "part").strip().lower()
        if key in {"part", "ipt", ".ipt", "sheet_metal", "sheetmetal"}:
            _doc, meta = new_metric_part(
                app,
                template_path=template_path,
                sheet_metal=(key in {"sheet_metal", "sheetmetal"}),
                create_visible=create_visible,
            )
            return meta
        inv = InventorSession(app=app, keep_open=True, ensure_visible=False, zoom_to_fit=False)
        doc = inv.new(key, template_path=template_path, create_visible=create_visible)
        units = ensure_mmgs_units(doc)
        dt = int(getattr(doc, "DocumentType", 12289))
        return {
            "ok": True,
            "document_type": document_type_name(dt),
            "display_name": str(getattr(doc, "DisplayName", "") or ""),
            "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
            "units": units,
        }
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_basic_part(
    shape: str = "cylinder",
    plane: str = "XY",
    width_mm: float = 80.0,
    height_mm: float = 60.0,
    radius_mm: float = 25.0,
    depth_mm: float = 50.0,
    template_path: str | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Create a Metric box or cylinder .ipt part with health/bbox verification and optional workspace save."""
    try:
        app = connect_inventor(allow_launch=False)
        _doc, result = create_basic_part(
            app,
            shape=shape,
            plane=plane,
            width_mm=width_mm,
            height_mm=height_mm,
            radius_mm=radius_mm,
            depth_mm=depth_mm,
            template_path=template_path,
            output_path=output_path,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_work_plane(
    mode: str = "offset",
    base_plane: str = "XY",
    offset_mm: float = 10.0,
    axis: str = "X",
    angle_deg: float = 45.0,
    face_spec: dict[str, Any] | None = None,
    name: str | None = None,
    construction: bool = False,
) -> dict[str, Any]:
    """Create an offset or angled WorkPlane on the active PartDocument."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        mode_key = str(mode or "offset").strip().lower()
        if mode_key == "offset":
            _wp, result = create_offset_work_plane(
                app,
                part_doc,
                base_plane=base_plane,
                offset_mm=offset_mm,
                face_spec=face_spec,
                name=name,
                construction=construction,
            )
            return result
        if mode_key == "angled":
            _wp, result = create_angled_work_plane(
                app,
                part_doc,
                axis=axis,
                base_plane=base_plane,
                angle_deg=angle_deg,
                face_spec=face_spec,
                name=name,
                construction=construction,
            )
            return result
        return {
            "ok": False,
            "status": "fail",
            "error": f"Unsupported WorkPlane mode '{mode}'. Expected 'offset' or 'angled'.",
        }
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_sketch_and_extrude(
    plane: str = "XY",
    face_spec: dict[str, Any] | None = None,
    shape: str = "circle",
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    radius_mm: float | None = None,
    width_mm: float | None = None,
    height_mm: float | None = None,
    corner_x2_mm: float | None = None,
    corner_y2_mm: float | None = None,
    slot_end_x_mm: float | None = None,
    slot_end_y_mm: float | None = None,
    sides: int = 6,
    operation: str = "join",
    extent_type: str = "distance",
    distance_mm: float | None = None,
    direction: str = "positive",
    taper_angle_deg: float = 0.0,
    sketch_name: str | None = None,
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> dict[str, Any]:
    """Sketch a closed 2D profile on a plane or planar face and extrude it on the active part."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = sketch_and_extrude(
            app,
            part_doc,
            plane=plane,
            face_spec=face_spec,
            shape=shape,
            center_x_mm=center_x_mm,
            center_y_mm=center_y_mm,
            radius_mm=radius_mm,
            width_mm=width_mm,
            height_mm=height_mm,
            corner_x2_mm=corner_x2_mm,
            corner_y2_mm=corner_y2_mm,
            slot_end_x_mm=slot_end_x_mm,
            slot_end_y_mm=slot_end_y_mm,
            sides=sides,
            operation=operation,
            extent_type=extent_type,
            distance_mm=distance_mm,
            direction=direction,
            taper_angle_deg=taper_angle_deg,
            sketch_name=sketch_name,
            feature_name=feature_name,
            audit_sketch=audit_sketch,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_revolve(
    sketch_name: str,
    axis: str = "Z",
    angle_deg: float = 360.0,
    operation: str = "join",
    direction: str = "positive",
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> dict[str, Any]:
    """Revolve a named PlanarSketch around an Origin/named WorkAxis or sketch centerline."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = revolve_profile(
            app,
            part_doc,
            sketch_name,
            axis=axis,
            angle_deg=angle_deg,
            operation=operation,
            direction=direction,
            feature_name=feature_name,
            audit_sketch=audit_sketch,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_fillet(
    radius_mm: float,
    edge_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    body_index: int | None = None,
    compound_mode: str = "union",
    automatic_edge_chain: bool = False,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Apply a constant-radius FilletFeature to B-Rep edges selected by geometric filter."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = add_fillet(
            app,
            part_doc,
            radius_mm,
            edge_spec=edge_spec,
            body_index=body_index,
            compound_mode=compound_mode,
            automatic_edge_chain=automatic_edge_chain,
            dry_run=dry_run,
            feature_name=feature_name,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_chamfer(
    distance_mm: float,
    chamfer_type: str = "equal_distance",
    angle_deg: float = 45.0,
    distance_two_mm: float | None = None,
    edge_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    face_spec: dict[str, Any] | None = None,
    body_index: int | None = None,
    compound_mode: str = "union",
    automatic_edge_chain: bool = False,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Apply an equal-distance, distance-angle, or two-distance ChamferFeature on selected edges."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = add_chamfer(
            app,
            part_doc,
            distance_mm,
            chamfer_type=chamfer_type,
            angle_deg=angle_deg,
            distance_two_mm=distance_two_mm,
            edge_spec=edge_spec,
            face_spec=face_spec,
            body_index=body_index,
            compound_mode=compound_mode,
            automatic_edge_chain=automatic_edge_chain,
            dry_run=dry_run,
            feature_name=feature_name,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_shell(
    thickness_mm: float,
    direction: str = "inside",
    face_spec: dict[str, Any] | None = None,
    body_index: int | None = None,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Hollow out the active part with a ShellFeature (inside/outside/both) and optional removed faces."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = add_shell(
            app,
            part_doc,
            thickness_mm,
            direction=direction,
            face_spec=face_spec,
            body_index=body_index,
            dry_run=dry_run,
            feature_name=feature_name,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_hole_feature(
    feature_kind: str = "through",
    centers_mm: list[list[float]] | list[float] | None = None,
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    diameter_mm: float = 6.0,
    depth_mm: float | None = None,
    through: bool = True,
    secondary_diameter_mm: float | None = None,
    secondary_depth_mm: float | None = None,
    included_angle_deg: float = 90.0,
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = 118.0,
    thread_size: str | None = None,
    pitch_mm: float | None = None,
    thread_type: str = "ISO Metric profile",
    thread_class: str = "6H",
    right_handed: bool = True,
    full_depth: bool = True,
    thread_depth_mm: float | None = None,
    head_type: str = "drilled",
    slot_end_x_mm: float | None = None,
    slot_end_y_mm: float | None = None,
    slot_width_mm: float | None = None,
    slot_operation: str = "cut",
    plane: str = "XY",
    face_spec: dict[str, Any] | None = None,
    direction: str = "negative",
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Create ISO Metric drilled, CBore, CSink, spotface, tapped holes, or straight slots on the active part."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        kind = str(feature_kind or "through").strip().lower()
        pts = centers_mm if centers_mm is not None else [center_x_mm, center_y_mm]

        if kind in {"drilled", "through", "blind"}:
            is_through = True if kind == "through" else (False if kind == "blind" else bool(through))
            _feat, result = create_drilled_hole(
                app,
                part_doc,
                pts,
                diameter_mm,
                through=is_through,
                depth_mm=depth_mm,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                flat_bottom=flat_bottom,
                bottom_tip_angle_deg=bottom_tip_angle_deg,
                feature_name=feature_name,
            )
            return result

        if kind in {"counterbore", "cbore"}:
            if secondary_diameter_mm is None or secondary_depth_mm is None:
                raise ValueError(
                    "Counterbore requires secondary_diameter_mm (counterbore diameter) and secondary_depth_mm."
                )
            _feat, result = create_counterbore_hole(
                app,
                part_doc,
                pts,
                diameter_mm,
                secondary_diameter_mm,
                secondary_depth_mm,
                through=through if depth_mm is None else False,
                depth_mm=depth_mm,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                flat_bottom=flat_bottom,
                bottom_tip_angle_deg=bottom_tip_angle_deg,
                name=feature_name or "Counterbore",
            )
            return result

        if kind in {"countersink", "csink"}:
            if secondary_diameter_mm is None:
                raise ValueError("Countersink requires secondary_diameter_mm (countersink diameter).")
            _feat, result = create_countersink_hole(
                app,
                part_doc,
                pts,
                diameter_mm,
                secondary_diameter_mm,
                included_angle_deg=included_angle_deg,
                through=through if depth_mm is None else False,
                depth_mm=depth_mm,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                flat_bottom=flat_bottom,
                bottom_tip_angle_deg=bottom_tip_angle_deg,
                name=feature_name or "Countersink",
            )
            return result

        if kind == "spotface":
            if secondary_diameter_mm is None or secondary_depth_mm is None:
                raise ValueError("Spotface requires secondary_diameter_mm and secondary_depth_mm.")
            _feat, result = create_spotface_hole(
                app,
                part_doc,
                pts,
                diameter_mm,
                secondary_diameter_mm,
                secondary_depth_mm,
                through=through if depth_mm is None else False,
                depth_mm=depth_mm,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                flat_bottom=flat_bottom,
                bottom_tip_angle_deg=bottom_tip_angle_deg,
                name=feature_name or "Spotface",
            )
            return result

        if kind in {"tapped", "tap", "threaded"}:
            if not thread_size:
                raise ValueError("Tapped hole requires thread_size (e.g. 'M6', 'M8x1.25', 'M10x1.5').")
            _feat, result = create_tapped_hole(
                app,
                part_doc,
                pts,
                thread_size,
                pitch_mm=pitch_mm,
                thread_type=thread_type,
                thread_class=thread_class,
                right_handed=right_handed,
                full_depth=full_depth,
                thread_depth_mm=thread_depth_mm,
                through=through if depth_mm is None else False,
                depth_mm=depth_mm,
                head_type=head_type,
                counterbore_diameter_mm=secondary_diameter_mm if head_type == "counterbore" else None,
                counterbore_depth_mm=secondary_depth_mm if head_type == "counterbore" else None,
                countersink_diameter_mm=secondary_diameter_mm if head_type == "countersink" else None,
                countersink_angle_deg=included_angle_deg,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                flat_bottom=flat_bottom,
                bottom_tip_angle_deg=bottom_tip_angle_deg,
                name=feature_name,
            )
            return result

        if kind in {"slot", "straight_slot", "semicircular_slot"}:
            if slot_end_x_mm is None or slot_end_y_mm is None:
                raise ValueError("Slot requires slot_end_x_mm and slot_end_y_mm.")
            w = slot_width_mm if slot_width_mm is not None else diameter_mm
            _feat, result = add_slot(
                app,
                part_doc,
                [center_x_mm, center_y_mm],
                [slot_end_x_mm, slot_end_y_mm],
                w,
                depth_mm=depth_mm,
                through=through if depth_mm is None else False,
                operation=slot_operation,
                plane=plane,
                face_spec=face_spec,
                direction=direction,
                name=feature_name or "StraightSlot",
            )
            return result

        return {
            "ok": False,
            "status": "fail",
            "error": (
                f"Unsupported feature_kind '{feature_kind}'. Expected one of: "
                "through, blind, drilled, counterbore, countersink, spotface, tapped, slot."
            ),
        }
    except Exception as exc:
        payload = {"ok": False, "status": "fail", **classify_session_error(exc)}
        diag = getattr(exc, "diagnostics", None)
        if diag is not None:
            payload["diagnostics"] = diag
        return payload


def inv_pattern(
    pattern_type: str = "rectangular",
    feature_names: str | list[str] | None = None,
    count: int = 2,
    spacing_mm: float = 10.0,
    direction: str | list[float] = "X",
    natural_direction: bool = True,
    spacing_type: str = "default",
    second_count: int = 1,
    second_spacing_mm: float | None = None,
    second_direction: str | list[float] | None = None,
    second_natural_direction: bool = True,
    second_spacing_type: str = "default",
    axis: str = "Z",
    axis_edge_spec: dict[str, Any] | None = None,
    axis_face_spec: dict[str, Any] | None = None,
    angle_deg: float = 360.0,
    equal_spacing: bool = True,
    midplane: bool = False,
    compute_type: str = "identical",
    pattern_bodies: bool = False,
    body_indices: list[int] | None = None,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Create a 1D/2D rectangular (linear) or circular pattern of features or solid bodies."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        ptype = str(pattern_type or "rectangular").strip().lower()

        if ptype in {"rectangular", "linear"}:
            _feat, result = rectangular_pattern(
                app,
                part_doc,
                feature_names,
                direction=direction,
                spacing_mm=spacing_mm,
                count=count,
                natural_direction=natural_direction,
                spacing_type=spacing_type,
                midplane_x=midplane,
                second_direction=second_direction,
                second_spacing_mm=second_spacing_mm,
                second_count=second_count,
                second_natural_direction=second_natural_direction,
                second_spacing_type=second_spacing_type,
                compute_type=compute_type,
                pattern_bodies=pattern_bodies,
                body_indices=body_indices,
                feature_name=feature_name,
            )
            return result

        if ptype == "circular":
            _feat, result = circular_pattern(
                app,
                part_doc,
                feature_names,
                axis=axis,
                count=count,
                angle_deg=angle_deg,
                equal_spacing=equal_spacing,
                natural_direction=natural_direction,
                midplane=midplane,
                compute_type=compute_type,
                pattern_bodies=pattern_bodies,
                body_indices=body_indices,
                axis_edge_spec=axis_edge_spec,
                axis_face_spec=axis_face_spec,
                feature_name=feature_name,
            )
            return result

        return {
            "ok": False,
            "status": "fail",
            "error": f"Unsupported pattern_type '{pattern_type}'. Expected 'rectangular', 'linear', or 'circular'.",
        }
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_mirror_feature(
    feature_names: str | list[str] | None = None,
    mirror_plane: str = "YZ",
    face_spec: dict[str, Any] | None = None,
    mirror_bodies: bool = False,
    body_indices: list[int] | None = None,
    remove_original: bool = False,
    compute_type: str = "identical",
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Mirror named feature(s) or solid body/bodies across an Origin/named WorkPlane or planar face."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        _feat, result = mirror_feature(
            app,
            part_doc,
            feature_names,
            mirror_plane=mirror_plane,
            face_spec=face_spec,
            mirror_bodies=mirror_bodies,
            body_indices=body_indices,
            remove_original=remove_original,
            compute_type=compute_type,
            feature_name=feature_name,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_list_features() -> dict[str, Any]:
    """List all PartFeatures on the active part with HealthStatus, suppression, and solid-body summary."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return list_features(part_doc)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_set_feature_suppressed(
    feature_name: str,
    suppressed: bool = True,
) -> dict[str, Any]:
    """Suppress or unsuppress a named PartFeature on the active part inside a transaction."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return set_feature_suppressed(app, part_doc, feature_name, suppressed=suppressed)
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_delete_feature(
    feature_name: str,
    retain_consumed_sketches: bool = False,
    retain_dependent_features: bool = False,
    retain_dependent_work_features: bool = False,
) -> dict[str, Any]:
    """Delete a named PartFeature from the active part inside an Inventor transaction."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return delete_feature(
            app,
            part_doc,
            feature_name,
            retain_consumed_sketches=retain_consumed_sketches,
            retain_dependent_features=retain_dependent_features,
            retain_dependent_work_features=retain_dependent_work_features,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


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

    # Phase 1B-1b 3D Part Modeling, ISO Metric Holes/Slots, Patterns & Mirror Tools
    reg.register(
        ToolEntry(
            name="inv_new_document",
            category="documents",
            summary="Create a new Metric Autodesk Inventor document (.ipt, .iam, .idw, or .dwg) with MMGS units.",
            description=(
                "Creates a new Autodesk Inventor part, sheet_metal, assembly, or drawing document from "
                "resolved Metric/company templates inside silent_operation and verifies MMGS units (mm/deg)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "doc_type": {
                        "type": "string",
                        "enum": ["part", "sheet_metal", "assembly", "drawing_idw", "drawing_dwg"],
                        "default": "part",
                        "description": "Document type to create.",
                    },
                    "template_path": {
                        "type": ["string", "null"],
                        "description": "Optional explicit template file path overriding Metric template discovery.",
                    },
                    "create_visible": {
                        "type": "boolean",
                        "default": True,
                        "description": "Open the new document visibly in Inventor.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("new", "document", "part", "ipt", "template", "metric", "mmgs"),
            min_major=25,
            effect="write",
            handler=inv_new_document,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_basic_part",
            category="modeling",
            summary="Create a Metric box or cylinder .ipt part with health/bbox verification and optional save.",
            description=(
                "Creates a new Metric PartDocument, sketches a centered circle or rectangle, extrudes it, "
                "verifies Update2(True) health and bounding box in mm, fits camera, and optionally saves "
                "strictly inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "shape": {
                        "type": "string",
                        "enum": ["cylinder", "box"],
                        "default": "cylinder",
                        "description": "Basic solid primitive shape.",
                    },
                    "plane": {
                        "type": "string",
                        "default": "XY",
                        "description": "Origin sketch plane ('XY', 'XZ', 'YZ' or alias).",
                    },
                    "width_mm": {"type": "number", "exclusiveMinimum": 0, "default": 80.0},
                    "height_mm": {"type": "number", "exclusiveMinimum": 0, "default": 60.0},
                    "radius_mm": {"type": "number", "exclusiveMinimum": 0, "default": 25.0},
                    "depth_mm": {"type": "number", "exclusiveMinimum": 0, "default": 50.0},
                    "template_path": {"type": ["string", "null"]},
                    "output_path": {
                        "type": ["string", "null"],
                        "description": "Optional .ipt save path strictly inside CAD-Workspace\\Inventor.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("basic", "part", "box", "cylinder", "create", "ipt", "extrude"),
            min_major=25,
            effect="write",
            handler=inv_create_basic_part,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_work_plane",
            category="modeling",
            summary="Create an offset or angled WorkPlane on the active part from a plane or planar face.",
            description=(
                "Creates a WorkPlane via WorkPlanes.AddByPlaneAndOffset (mm -> cm) or "
                "WorkPlanes.AddByLinePlaneAndAngle (deg -> rad) inside an Inventor transaction."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["offset", "angled"],
                        "default": "offset",
                        "description": "WorkPlane construction mode.",
                    },
                    "base_plane": {"type": "string", "default": "XY"},
                    "offset_mm": {"type": "number", "default": 10.0},
                    "axis": {"type": "string", "default": "X"},
                    "angle_deg": {"type": "number", "default": 45.0},
                    "face_spec": {
                        "type": ["object", "null"],
                        "description": "Optional inv_edge_select face filter selecting a planar B-Rep base face.",
                    },
                    "name": {"type": ["string", "null"]},
                    "construction": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("workplane", "plane", "offset", "angled", "datum", "reference"),
            min_major=25,
            effect="write",
            handler=inv_create_work_plane,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_sketch_and_extrude",
            category="modeling",
            summary="Sketch a 2D profile (circle, rectangle, slot, polygon) on a plane/face and extrude it.",
            description=(
                "Creates a PlanarSketch on an Origin/named WorkPlane or resolved planar B-Rep face, "
                "draws the profile in mm, creates an ExtrudeFeature (join/cut/intersect/new_body; "
                "distance/through_all/to_face; positive/negative/symmetric; optional taper), updates "
                "the part, and reports feature health, solid body count, bbox, and sketch quality."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "plane": {"type": "string", "default": "XY"},
                    "face_spec": {"type": ["object", "null"]},
                    "shape": {
                        "type": "string",
                        "enum": ["circle", "rectangle", "corner_rectangle", "slot", "polygon"],
                        "default": "circle",
                    },
                    "center_x_mm": {"type": "number", "default": 0.0},
                    "center_y_mm": {"type": "number", "default": 0.0},
                    "radius_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "height_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "corner_x2_mm": {"type": ["number", "null"]},
                    "corner_y2_mm": {"type": ["number", "null"]},
                    "slot_end_x_mm": {"type": ["number", "null"]},
                    "slot_end_y_mm": {"type": ["number", "null"]},
                    "sides": {"type": "integer", "minimum": 3, "maximum": 120, "default": 6},
                    "operation": {
                        "type": "string",
                        "enum": ["join", "boss", "cut", "intersect", "new_body"],
                        "default": "join",
                    },
                    "extent_type": {
                        "type": "string",
                        "enum": ["distance", "through_all", "to_face"],
                        "default": "distance",
                    },
                    "distance_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "direction": {
                        "type": "string",
                        "enum": ["positive", "negative", "symmetric"],
                        "default": "positive",
                    },
                    "taper_angle_deg": {"type": "number", "default": 0.0},
                    "sketch_name": {"type": ["string", "null"]},
                    "feature_name": {"type": ["string", "null"]},
                    "audit_sketch": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("sketch", "extrude", "boss", "cut", "profile", "circle", "rectangle", "slot", "polygon"),
            min_major=25,
            effect="write",
            handler=inv_sketch_and_extrude,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_revolve",
            category="modeling",
            summary="Revolve a named PlanarSketch profile around a WorkAxis or sketch centerline.",
            description=(
                "Creates a full (360 deg) or angled RevolveFeature from an existing PlanarSketch around "
                "Origin axis X/Y/Z, a named WorkAxis, or the sketch's centerline inside an Inventor transaction."
            ),
            input_schema={
                "type": "object",
                "required": ["sketch_name"],
                "properties": {
                    "sketch_name": {"type": "string", "minLength": 1},
                    "axis": {"type": "string", "default": "Z"},
                    "angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 360, "default": 360.0},
                    "operation": {
                        "type": "string",
                        "enum": ["join", "cut", "intersect", "new_body"],
                        "default": "join",
                    },
                    "direction": {
                        "type": "string",
                        "enum": ["positive", "negative", "symmetric"],
                        "default": "positive",
                    },
                    "feature_name": {"type": ["string", "null"]},
                    "audit_sketch": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("revolve", "shaft", "turned", "axis", "centerline", "solid"),
            min_major=25,
            effect="write",
            handler=inv_revolve,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_fillet",
            category="modeling",
            summary="Apply a constant-radius FilletFeature to geometrically selected B-Rep edges.",
            description=(
                "Selects edges deterministically via inv_edge_select into an EdgeCollection, fails loudly "
                "when 0 edges match, supports dry_run preview, and builds FilletFeatures.AddSimple inside a transaction."
            ),
            input_schema={
                "type": "object",
                "required": ["radius_mm"],
                "properties": {
                    "radius_mm": {"type": "number", "exclusiveMinimum": 0},
                    "edge_spec": {"description": "Single or compound inv_edge_select filter specification."},
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "compound_mode": {"type": "string", "enum": ["union", "intersection"], "default": "union"},
                    "automatic_edge_chain": {"type": "boolean", "default": False},
                    "dry_run": {"type": "boolean", "default": False},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("fillet", "round", "radius", "edge", "brep", "convex", "concave"),
            min_major=25,
            effect="write",
            handler=inv_fillet,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_chamfer",
            category="modeling",
            summary="Apply an equal-distance, distance-angle, or two-distance ChamferFeature on selected edges.",
            description=(
                "Selects B-Rep edges via inv_edge_select, resolves reference face when needed for "
                "distance_angle or two_distances modes, supports dry_run preview, and builds ChamferFeatures."
            ),
            input_schema={
                "type": "object",
                "required": ["distance_mm"],
                "properties": {
                    "distance_mm": {"type": "number", "exclusiveMinimum": 0},
                    "chamfer_type": {
                        "type": "string",
                        "enum": ["equal_distance", "distance_angle", "two_distances"],
                        "default": "equal_distance",
                    },
                    "angle_deg": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 90, "default": 45.0},
                    "distance_two_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "edge_spec": {"description": "Single or compound inv_edge_select filter specification."},
                    "face_spec": {"type": ["object", "null"]},
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "compound_mode": {"type": "string", "enum": ["union", "intersection"], "default": "union"},
                    "automatic_edge_chain": {"type": "boolean", "default": False},
                    "dry_run": {"type": "boolean", "default": False},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("chamfer", "bevel", "distance", "angle", "edge", "brep"),
            min_major=25,
            effect="write",
            handler=inv_chamfer,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_shell",
            category="modeling",
            summary="Hollow the active solid with a uniform wall-thickness ShellFeature.",
            description=(
                "Creates a ShellFeature (inside, outside, or both) with wall thickness in mm and optional "
                "removed planar faces resolved via inv_edge_select FaceCollection."
            ),
            input_schema={
                "type": "object",
                "required": ["thickness_mm"],
                "properties": {
                    "thickness_mm": {"type": "number", "exclusiveMinimum": 0},
                    "direction": {
                        "type": "string",
                        "enum": ["inside", "outside", "both"],
                        "default": "inside",
                    },
                    "face_spec": {"type": ["object", "null"]},
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "dry_run": {"type": "boolean", "default": False},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("shell", "hollow", "wall", "thickness", "enclosure", "face"),
            min_major=25,
            effect="write",
            handler=inv_shell,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_hole_feature",
            category="modeling",
            summary="Create ISO Metric drilled, CBore, CSink, spotface, tapped holes, or straight slots.",
            description=(
                "Builds native Inventor HoleFeatures via SketchHolePlacementDefinition (batch or single "
                "mm centers) for drilled, counterbore, countersink (default 90 deg ISO/TCVN), spotface, "
                "and ISO Metric tapped holes (M3-M30, 'ISO Metric profile', class '6H'), or deterministic "
                "straight slots via PlanarSketch (2 lines + 2 tangent 180-deg arcs) + ExtrudeFeatures."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "feature_kind": {
                        "type": "string",
                        "enum": [
                            "through",
                            "blind",
                            "drilled",
                            "counterbore",
                            "countersink",
                            "spotface",
                            "tapped",
                            "slot",
                            "semicircular_slot",
                        ],
                        "default": "through",
                    },
                    "centers_mm": {
                        "description": "Batch list of [x_mm, y_mm] hole centers (overrides center_x_mm/center_y_mm).",
                    },
                    "center_x_mm": {"type": "number", "default": 0.0},
                    "center_y_mm": {"type": "number", "default": 0.0},
                    "diameter_mm": {"type": "number", "exclusiveMinimum": 0, "default": 6.0},
                    "depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "through": {"type": "boolean", "default": True},
                    "secondary_diameter_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "secondary_depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "included_angle_deg": {"type": "number", "minimum": 10.0, "exclusiveMaximum": 170.0, "default": 90.0},
                    "flat_bottom": {"type": "boolean", "default": True},
                    "bottom_tip_angle_deg": {"type": "number", "default": 118.0},
                    "thread_size": {"type": ["string", "null"]},
                    "pitch_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "thread_type": {"type": "string", "default": "ISO Metric profile"},
                    "thread_class": {"type": "string", "default": "6H"},
                    "right_handed": {"type": "boolean", "default": True},
                    "full_depth": {"type": "boolean", "default": True},
                    "thread_depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "head_type": {
                        "type": "string",
                        "enum": ["drilled", "counterbore", "countersink"],
                        "default": "drilled",
                    },
                    "slot_end_x_mm": {"type": ["number", "null"]},
                    "slot_end_y_mm": {"type": ["number", "null"]},
                    "slot_width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "slot_operation": {"type": "string", "enum": ["cut", "join", "new_body"], "default": "cut"},
                    "plane": {"type": "string", "default": "XY"},
                    "face_spec": {"type": ["object", "null"]},
                    "direction": {"type": "string", "enum": ["positive", "negative"], "default": "negative"},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("hole", "tap", "tapped", "thread", "iso", "metric", "counterbore", "countersink", "spotface", "slot"),
            min_major=25,
            effect="write",
            handler=inv_create_hole_feature,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_pattern",
            category="modeling",
            summary="Create a 1D/2D RectangularPatternFeature or CircularPatternFeature on features or bodies.",
            description=(
                "Patterns named PartFeatures or SurfaceBodies via ObjectCollection and TypeLib-verified "
                "CreateDefinition + AddByDefinition, with mm spacing / deg angles and post-update health check."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "pattern_type": {
                        "type": "string",
                        "enum": ["rectangular", "linear", "circular"],
                        "default": "rectangular",
                    },
                    "feature_names": {"description": "Single feature name or list of feature names to pattern."},
                    "count": {"type": "integer", "minimum": 2, "default": 2},
                    "spacing_mm": {"type": "number", "exclusiveMinimum": 0, "default": 10.0},
                    "direction": {"description": "Origin/named WorkAxis string (e.g. 'X', '-Y') or 3-vector [dx, dy, dz].", "default": "X"},
                    "natural_direction": {"type": "boolean", "default": True},
                    "spacing_type": {"type": "string", "enum": ["default", "fitted", "fit_to_path"], "default": "default"},
                    "second_count": {"type": "integer", "minimum": 1, "default": 1},
                    "second_spacing_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "second_direction": {"description": "Optional 2nd direction axis or 3-vector for 2D grid."},
                    "second_natural_direction": {"type": "boolean", "default": True},
                    "second_spacing_type": {"type": "string", "enum": ["default", "fitted", "fit_to_path"], "default": "default"},
                    "axis": {"type": "string", "default": "Z"},
                    "axis_edge_spec": {"type": ["object", "null"]},
                    "axis_face_spec": {"type": ["object", "null"]},
                    "angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 360, "default": 360.0},
                    "equal_spacing": {"type": "boolean", "default": True},
                    "midplane": {"type": "boolean", "default": False},
                    "compute_type": {"type": "string", "enum": ["identical", "adjust", "optimized"], "default": "identical"},
                    "pattern_bodies": {"type": "boolean", "default": False},
                    "body_indices": {"type": ["array", "null"], "items": {"type": "integer", "minimum": 1}},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("pattern", "rectangular", "linear", "circular", "polar", "array", "bolt_circle"),
            min_major=25,
            effect="write",
            handler=inv_pattern,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_mirror_feature",
            category="modeling",
            summary="Mirror named feature(s) or solid body/bodies across a WorkPlane or planar face.",
            description=(
                "Creates a MirrorFeature via ObjectCollection and MirrorFeatures.CreateDefinition + "
                "AddByDefinition across an Origin/named WorkPlane or resolved planar B-Rep face."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "feature_names": {"description": "Single feature name or list of feature names to mirror."},
                    "mirror_plane": {"type": "string", "default": "YZ"},
                    "face_spec": {"type": ["object", "null"]},
                    "mirror_bodies": {"type": "boolean", "default": False},
                    "body_indices": {"type": ["array", "null"], "items": {"type": "integer", "minimum": 1}},
                    "remove_original": {"type": "boolean", "default": False},
                    "compute_type": {"type": "string", "enum": ["identical", "adjust", "optimized"], "default": "identical"},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("mirror", "symmetry", "plane", "feature", "body"),
            min_major=25,
            effect="write",
            handler=inv_mirror_feature,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_features",
            category="modeling",
            summary="List all PartFeatures on the active part with HealthStatus, suppression, and bbox.",
            description=(
                "Enumerates PartComponentDefinition.Features (1-based) and reports each feature's name, "
                "feature type, HealthStatus, suppression state, solid body count, and bounding box in mm."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("features", "tree", "list", "health", "suppressed", "inspect"),
            min_major=25,
            effect="read",
            handler=inv_list_features,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_set_feature_suppressed",
            category="modeling",
            summary="Suppress or unsuppress a named PartFeature on the active part inside a transaction.",
            description=(
                "Toggles PartFeature.Suppressed inside an Inventor transaction and runs Update2(True) "
                "health verification."
            ),
            input_schema={
                "type": "object",
                "required": ["feature_name"],
                "properties": {
                    "feature_name": {"type": "string", "minLength": 1},
                    "suppressed": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("suppress", "unsuppress", "feature", "toggle", "tree"),
            min_major=25,
            effect="write",
            handler=inv_set_feature_suppressed,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_delete_feature",
            category="modeling",
            summary="Delete a named PartFeature from the active part inside an Inventor transaction.",
            description=(
                "Calls PartFeature.Delete(retain_consumed_sketches, retain_dependent_features, "
                "retain_dependent_work_features) inside a transaction and verifies post-update part health."
            ),
            input_schema={
                "type": "object",
                "required": ["feature_name"],
                "properties": {
                    "feature_name": {"type": "string", "minLength": 1},
                    "retain_consumed_sketches": {"type": "boolean", "default": False},
                    "retain_dependent_features": {"type": "boolean", "default": False},
                    "retain_dependent_work_features": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("delete", "remove", "feature", "destructive", "tree"),
            min_major=25,
            effect="destructive",
            handler=inv_delete_feature,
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
