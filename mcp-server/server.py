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

import base64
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
from inv_measure import (  # noqa: E402
    collect_bounding_box,
    collect_mass_properties,
    inspect_cylindrical_features,
    inspect_interference,
    measure_angle,
    measure_distance,
    measure_part,
    measure_section_properties,
)
from inv_document_data import (  # noqa: E402
    activate_configuration,
    create_configuration,
    delete_parameter,
    delete_property,
    inspect_configurations,
    list_parameters,
    read_all_properties,
    read_property,
    set_parameter,
    set_properties,
    set_tcvn_metadata,
    sync_browser_display_names,
)
from inv_appearance import (  # noqa: E402
    get_appearance,
    get_material,
    list_asset_libraries,
    set_appearance,
    set_material,
)
from design_spec import load_design_spec, validate_design_spec  # noqa: E402
from inv_export import (  # noqa: E402
    batch_export_formats,
    export_model,
    export_step,
    export_stl,
    save_document,
    save_document_as,
)
from inv_review import (  # noqa: E402
    capture_review_views,
    capture_view_png,
    run_review,
)
from inv_build_from_spec import (  # noqa: E402
    build_from_spec,
    plan_build_from_spec,
)
from inv_drawing_spec import (  # noqa: E402
    DEFAULT_YCKT_HEADING,
    DEFAULT_YCKT_TEXT_STYLE,
    validate_drawing_spec,
)
from inv_drawing import (  # noqa: E402
    add_base_view,
    add_centermarks_and_centerlines,
    add_detail_view,
    add_hole_and_thread_notes,
    add_projected_view,
    add_section_view,
    add_technical_requirements_note,
    auto_layout_standard_views,
    create_drawing_from_template,
    export_drawing_pdf,
    generate_drawing_from_spec,
    retrieve_model_dimensions,
    save_drawing,
    sync_sheet_names,
)
from inv_gdt_annotation import (  # noqa: E402
    add_datum_identifier,
    add_feature_control_frame,
    add_leader_note,
    add_surface_texture_symbol,
    apply_gdt_annotations,
    configure_gdt_style_options,
    copy_gdt_annotations,
    get_gdt_style_options,
)
from inv_tolerance_extract import (  # noqa: E402
    build_tolerance_summary,
    write_tolerance_csv,
)
from inv_drawing_package import (  # noqa: E402
    add_auto_balloons,
    add_parts_list,
    build_drawing_package,
    format_parts_list_tcvn,
)
from inv_drawing_review import (  # noqa: E402
    review_drawing,
)
from inv_assembly import (  # noqa: E402
    add_angle_constraint,
    add_component,
    add_concentric_mate_by_cylinders,
    add_flush_constraint,
    add_gear_constraint,
    add_insert_constraint,
    add_mate_constraint,
    add_tangent_constraint,
    check_interference,
    delete_component,
    delete_constraint,
    extract_assembly_bom,
    get_active_assembly_document,
    get_assembly_mass_and_bbox,
    get_components,
    inspect_constraints,
    new_metric_assembly,
    open_document as open_inventor_document,
    replace_component,
    set_component_grounded,
    set_component_transform,
    suppress_component,
    unsuppress_component,
)
from inv_sheet_metal import (  # noqa: E402
    add_contour_flange,
    add_corner_chamfer,
    add_corner_round,
    add_corner_seam,
    add_edge_flange,
    add_fold,
    add_hem,
    add_sheet_metal_cut,
    configure_sheet_metal_rule,
    convert_to_sheet_metal,
    create_base_face,
    export_flat_pattern_dxf,
    generate_flat_pattern,
    get_sheet_metal_rule,
    new_sheet_metal_part,
    refold_bends,
    sheet_metal_evidence,
    unfold_bends,
)
from inv_delivery import (  # noqa: E402
    build_release_package,
    export_assembly_bom_csv,
    pack_and_go,
    replace_bom_view,
)
from inv_file_rename import (  # noqa: E402
    build_assembly_rename_plan,
    collect_property_entries,
    plan_renames,
    rename_copy_assembly,
    rename_copy_parts,
    template_fields,
)
from inv_weldment import (  # noqa: E402
    create_structural_member,
    create_weldment_assembly,
    export_cut_list_csv,
    extract_cut_list,
    inspect_weldment,
)
from inv_standard_parts import (  # noqa: E402
    HelicalSpringSpec,
    SprocketSpec,
    SpurGearSpec,
    calculate_external_spur_gear,
    calculate_gear_center_distance,
    calculate_helical_spring,
    calculate_roller_sprocket,
    create_helical_spring,
    create_roller_sprocket,
    create_spur_gear,
)
from inv_import_mesh_reference import (  # noqa: E402
    import_mesh_reference as import_mesh_reference_file,
    inspect_mesh_reference as inspect_mesh_reference_doc,
)
from inv_motion import (  # noqa: E402
    inspect_motion_constraints as inspect_motion_constraints_doc,
    run_kinematic_motion_study,
    validate_motion_study as validate_motion_study_doc,
    validate_motion_study_summary,
)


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
    view_name: str | None = None,
    fit: bool = True,
    clear_selection: bool = True,
    display_mode: str | None = None,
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

    ws_root = default_workspace_root()
    try:
        resolved = ensure_inside_cad_workspace(candidate, workspace_root=ws_root)
    except ValueError as exc:
        return {
            "ok": False,
            "cad_workspace_root": str(ws_root),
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

    try:
        result = capture_view_png(
            app,
            resolved,
            view_name=view_name,
            width=width_int,
            height=height_int,
            fit=fit,
            clear_selection=clear_selection,
            display_mode=display_mode,
            workspace_root=ws_root,
        )
        result["width"] = result.get("width") or width_int
        result["height"] = result.get("height") or height_int
        return result
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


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
    material_preset: str | None = None,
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
                material_preset=material_preset,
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
# Phase 1B-2a Metrology, Document Properties/Parameters & Material/Appearance Tools
# ---------------------------------------------------------------------------


def _require_active_document(app: Any) -> Any:
    doc = getattr(app, "ActiveDocument", None)
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor document is open.")
    return doc


def inv_measure_part(
    density_kg_m3: float | None = None,
    accuracy: str = "high",
    include_holes: bool = True,
    body_index: int | None = None,
) -> dict[str, Any]:
    """Run full B-Rep metrology (Bounding Box, body counts, mass properties, and holes) in MMGS."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return measure_part(
            doc,
            density_kg_m3=density_kg_m3,
            accuracy=accuracy,
            include_holes=include_holes,
            body_index=body_index,
        )
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_sync_browser_names(
    mode: str = "part_subject",
    rebuild: bool = False,
    active_only: bool = False,
) -> dict[str, Any]:
    """Synchronize Inventor browser DisplayName values from iProperties (part_subject or stock_part)."""
    try:
        app = connect_inventor(allow_launch=False)
        mode_key = str(mode or "part_subject").strip().lower()
        target_doc = _require_active_document(app) if (active_only or mode_key == "stock_part") else None
        return sync_browser_display_names(
            app,
            doc=target_doc,
            mode=mode_key,
            rebuild=rebuild,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_measure_section_properties(
    face_spec: dict[str, Any],
    write_custom_properties: bool = False,
) -> dict[str, Any]:
    """Measure planar cross-section area and principal moments of inertia with guaranteed temp-sketch cleanup."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return measure_section_properties(
            app,
            part_doc,
            face_spec=face_spec,
            write_custom_properties=write_custom_properties,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_bounding_box(
    body_index: int | None = None,
    include_bodies: bool = True,
    include_surface_bodies: bool = False,
) -> dict[str, Any]:
    """Read overall and per-body Bounding Box (mm) and body counts of the active document."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        result = collect_bounding_box(
            doc,
            body_index=body_index,
            include_bodies=include_bodies,
            include_surface_bodies=include_surface_bodies,
        )
        ok = not bool(result.get("errors"))
        return {"ok": ok, "status": "pass" if ok else "warn", **result}
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_mass_properties(
    density_kg_m3: float | None = None,
    accuracy: str = "high",
    include_cosmetic_welds: bool = False,
) -> dict[str, Any]:
    """Read mass (kg/g), volume (cm3/mm3), area (mm2), center of mass (mm), and inertia (kg*mm2)."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        result = collect_mass_properties(
            doc,
            density_kg_m3=density_kg_m3,
            accuracy=accuracy,
            include_cosmetic_welds=include_cosmetic_welds,
        )
        ok = not bool(result.get("errors"))
        return {"ok": ok, "status": "pass" if ok else "warn", **result}
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_inspect_holes(
    body_index: int | None = None,
    expected_holes: list[dict[str, Any]] | None = None,
    position_tolerance_mm: float = 0.1,
    diameter_tolerance_mm: float = 0.05,
) -> dict[str, Any]:
    """Inspect cylindrical B-Rep faces classifying internal holes vs bosses and validating expected positions."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return inspect_cylindrical_features(
            part_doc,
            body_index=body_index,
            expected_holes=expected_holes,
            position_tolerance_mm=position_tolerance_mm,
            diameter_tolerance_mm=diameter_tolerance_mm,
        )
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_measure_distance(
    mode: str = "distance",
    point_a_mm: list[float] | None = None,
    point_b_mm: list[float] | None = None,
    vector_a: list[float] | None = None,
    vector_b: list[float] | None = None,
    face_spec_a: dict[str, Any] | None = None,
    face_spec_b: dict[str, Any] | None = None,
    edge_spec_a: dict[str, Any] | None = None,
    edge_spec_b: dict[str, Any] | None = None,
    plane_a: str | None = None,
    plane_b: str | None = None,
    inferred_one: str = "none",
    inferred_two: str = "none",
) -> dict[str, Any]:
    """Measure point-to-point/entity distance (mm) or vector/entity angle (deg)."""
    try:
        mkey = str(mode or "distance").strip().lower()
        needs_com = any(
            x is not None
            for x in (face_spec_a, face_spec_b, edge_spec_a, edge_spec_b, plane_a, plane_b)
        )
        app = None
        doc = None
        if needs_com:
            app = connect_inventor(allow_launch=False)
            doc = _require_active_document(app)

        if mkey == "angle":
            return measure_angle(
                app=app,
                doc=doc,
                vector_a=vector_a,
                vector_b=vector_b,
                face_spec_a=face_spec_a,
                face_spec_b=face_spec_b,
                edge_spec_a=edge_spec_a,
                edge_spec_b=edge_spec_b,
                plane_a=plane_a,
                plane_b=plane_b,
            )
        if mkey == "distance":
            return measure_distance(
                app=app,
                doc=doc,
                point_a_mm=point_a_mm,
                point_b_mm=point_b_mm,
                face_spec_a=face_spec_a,
                face_spec_b=face_spec_b,
                edge_spec_a=edge_spec_a,
                edge_spec_b=edge_spec_b,
                plane_a=plane_a,
                plane_b=plane_b,
                inferred_one=inferred_one,
                inferred_two=inferred_two,
            )
        return {
            "ok": False,
            "error": f"Unsupported mode '{mode}'. Expected 'distance' or 'angle'.",
        }
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_interference_check(
    occurrence_names: list[str] | None = None,
    include_volume: bool = True,
    include_bounding_boxes: bool = True,
) -> dict[str, Any]:
    """Run assembly interference analysis on the active AssemblyDocument (.iam)."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        result = check_interference(
            app,
            doc,
            occurrence_names=occurrence_names,
            include_volume=include_volume,
            include_bounding_boxes=include_bounding_boxes,
        )
        ok = result.get("status") in {"pass", "warn"}
        return {"ok": ok, **result}
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_get_properties(
    name: str | None = None,
    property_set: str | None = None,
    property_sets: list[str] | None = None,
    include_empty: bool = False,
) -> dict[str, Any]:
    """Read a single iProperty or all standard/custom iProperties plus TCVN title-block summary."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        if name is not None and str(name).strip():
            prop = read_property(doc, name, property_set=property_set)
            return {"ok": True, **prop}
        return read_all_properties(doc, property_sets=property_sets, include_empty=include_empty)
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


def inv_set_properties(
    properties: dict[str, Any] | None = None,
    property_set: str | None = None,
    property_type: str = "auto",
    part_number: str | None = None,
    drawing_no: str | None = None,
    title: str | None = None,
    subject: str | None = None,
    description: str | None = None,
    designer: str | None = None,
    author: str | None = None,
    material: str | None = None,
    general_tolerance: str | None = None,
    surface_roughness: str | None = None,
    standard: str | None = None,
    revision_number: str | None = None,
    project: str | None = None,
    company: str | None = None,
    checked_by: str | None = None,
    approved_by: str | None = None,
    save: bool = False,
) -> dict[str, Any]:
    """Write standard, custom, or Vietnam TCVN title-block iProperties with readback verification."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        has_tcvn_fields = any(
            v is not None
            for v in (
                part_number,
                drawing_no,
                title,
                subject,
                description,
                designer,
                author,
                material,
                general_tolerance,
                surface_roughness,
                standard,
                revision_number,
                project,
                company,
                checked_by,
                approved_by,
            )
        )
        if has_tcvn_fields and property_set is None:
            return set_tcvn_metadata(
                doc,
                app=app,
                part_number=part_number,
                drawing_no=drawing_no,
                title=title,
                subject=subject,
                description=description,
                designer=designer,
                author=author,
                material=material,
                general_tolerance=general_tolerance,
                surface_roughness=surface_roughness,
                standard=standard,
                revision_number=revision_number,
                project=project,
                company=company,
                checked_by=checked_by,
                approved_by=approved_by,
                extra_custom=properties,
                save=save,
            )
        if not properties:
            raise ValueError("Provide a non-empty 'properties' mapping or TCVN metadata fields.")
        return set_properties(
            doc,
            properties,
            app=app,
            property_set=property_set,
            property_type=property_type,
            save=save,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_delete_property(
    name: str,
    property_set: str = "Inventor User Defined Properties",
) -> dict[str, Any]:
    """Delete a custom iProperty from Inventor User Defined Properties inside a transaction."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return delete_property(doc, name, app=app, property_set=property_set)
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_list_parameters(
    parameter_type: str = "all",
    include_tolerance: bool = True,
) -> dict[str, Any]:
    """List UserParameters, ModelParameters, and ReferenceParameters in MMGS with tolerance metadata."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return list_parameters(
            doc,
            parameter_type=parameter_type,
            include_tolerance=include_tolerance,
        )
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


def inv_set_parameter(
    name: str,
    value: Any = None,
    expression: str | None = None,
    units: str = "mm",
    create_if_missing: bool = True,
    comment: str | None = None,
    is_key: bool | None = None,
    exposed_as_property: bool | None = None,
    update: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Create or update a UserParameter/ModelParameter, run Update2(True), and verify readback."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return set_parameter(
            doc,
            name,
            value=value,
            expression=expression,
            units=units,
            app=app,
            create_if_missing=create_if_missing,
            comment=comment,
            is_key=is_key,
            exposed_as_property=exposed_as_property,
            update=update,
            save=save,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_delete_parameter(
    name: str,
    update: bool = True,
) -> dict[str, Any]:
    """Delete a UserParameter from the active document (safely refuses ModelParameters)."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return delete_parameter(doc, name, app=app, update=update)
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_list_configurations() -> dict[str, Any]:
    """Inspect ModelStates (Major >= 26) or RepresentationsManager views (Major 25 safe fallback)."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return inspect_configurations(doc, app=app)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_manage_configuration(
    action: str = "create",
    configuration_name: str = "",
    scope: str = "auto",
    if_exists: str = "reuse",
    activate: bool = True,
    rebuild: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Create or activate a ModelState (Major >= 26) or DesignView/LevelOfDetail (Major 25)."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        act = str(action or "create").strip().lower()
        if act == "create":
            return create_configuration(
                doc,
                configuration_name,
                app=app,
                scope=scope,
                if_exists=if_exists,
                activate=activate,
                rebuild=rebuild,
                save=save,
            )
        if act == "activate":
            return activate_configuration(
                doc,
                configuration_name,
                app=app,
                scope=scope,
                rebuild=rebuild,
                save=save,
            )
        return {
            "ok": False,
            "success": False,
            "error": f"Unsupported action '{action}'. Expected 'create' or 'activate'.",
        }
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_set_material(
    material_name: str,
    library_name: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Assign an Inventor material to the active PartDocument with density readback and graceful fallback."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return set_material(
            app,
            part_doc,
            material_name,
            library_name=library_name,
            strict=strict,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_set_appearance(
    color: str | list[float] | None = None,
    appearance_name: str | None = None,
    target: str = "part",
    body_index: int | None = None,
    face_spec: dict[str, Any] | None = None,
    feature_name: str | None = None,
    component_keyword: str | None = None,
    transparency: float = 0.0,
    glossiness: float | None = None,
    reflectivity: float | None = None,
    library_name: str | None = None,
    display_name: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Assign a preset library appearance or custom RGB color to part, body, faces, feature, or component."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return set_appearance(
            app,
            doc,
            color=color,
            appearance_name=appearance_name,
            target=target,
            body_index=body_index,
            face_spec=face_spec,
            feature_name=feature_name,
            component_keyword=component_keyword,
            transparency=transparency,
            glossiness=glossiness,
            reflectivity=reflectivity,
            library_name=library_name,
            display_name=display_name,
            strict=strict,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_get_appearance(
    target: str = "part",
    body_index: int | None = None,
    face_spec: dict[str, Any] | None = None,
    feature_name: str | None = None,
    component_keyword: str | None = None,
    include_material: bool = True,
    list_libraries: bool = False,
    filter_keyword: str | None = None,
    limit_per_library: int = 100,
) -> dict[str, Any]:
    """Read active appearance RGB/material info or list available Inventor AssetLibraries."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        if list_libraries:
            return list_asset_libraries(
                app,
                doc=doc,
                filter_keyword=filter_keyword,
                limit_per_library=limit_per_library,
            )
        if doc is None:
            raise RuntimeError("No active Autodesk Inventor document is open.")
        result = get_appearance(
            doc,
            target=target,
            body_index=body_index,
            face_spec=face_spec,
            feature_name=feature_name,
            component_keyword=component_keyword,
        )
        if include_material and target in {"part", "document"}:
            result["material_info"] = get_material(doc)
        return result
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Phase 1B-2b Export, Visual Review, Spec-Driven Builder & Artifact Reader Tools
# ---------------------------------------------------------------------------


def inv_save_document(
    output_path: str | None = None,
    save_copy_as: bool = False,
    save_dependents: bool = False,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Save the active Autodesk Inventor document (or Save As) strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        if output_path is not None and str(output_path).strip():
            return save_document_as(
                app,
                output_path.strip(),
                doc=doc,
                save_copy_as=save_copy_as,
                overwrite=overwrite,
                workspace_root=ws_root,
            )
        return save_document(
            app,
            doc=doc,
            save_dependents=save_dependents,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_export_model(
    output_path: str | None = None,
    formats: list[str] | None = None,
    output_dir: str | None = None,
    basename: str | None = None,
    step_protocol: str = "AP214",
    step_author: str = "",
    step_organization: str = "",
    step_description: str = "",
    stl_units: str = "mm",
    stl_resolution: str = "fine",
    stl_binary: bool = True,
    pdf_all_black: bool = False,
    pdf_vector_resolution: int = 400,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Export the active Inventor document to single or multiple CAD formats inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return export_model(
            app,
            doc,
            output_path=output_path,
            formats=formats,
            output_dir=output_dir,
            basename=basename,
            step_protocol=step_protocol,
            step_author=step_author,
            step_organization=step_organization,
            step_description=step_description,
            stl_units=stl_units,
            stl_resolution=stl_resolution,
            stl_binary=stl_binary,
            pdf_all_black=pdf_all_black,
            pdf_vector_resolution=pdf_vector_resolution,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_export_step(
    output_path: str,
    protocol: str = "AP214",
    author: str = "",
    organization: str = "",
    description: str = "",
    include_sketches: bool = False,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Export the active Inventor document to STEP (AP214 default) strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return export_step(
            app,
            doc,
            output_path,
            protocol=protocol,
            author=author,
            organization=organization,
            description=description,
            include_sketches=include_sketches,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_export_stl(
    output_path: str,
    units: str = "mm",
    resolution: str = "fine",
    binary: bool = True,
    export_file_structure: str = "one_file",
    overwrite: bool = True,
) -> dict[str, Any]:
    """Export the active Inventor document to STL (mm units) strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return export_stl(
            app,
            doc,
            output_path,
            units=units,
            resolution=resolution,
            binary=binary,
            export_file_structure=export_file_structure,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_batch_export_files(
    file_paths: list[str],
    output_dir: str,
    formats: list[str] | None = None,
    overwrite: bool = False,
    close_documents: bool = True,
    step_protocol: str = "AP214",
    stl_units: str = "mm",
    stl_resolution: str = "fine",
    stl_binary: bool = True,
) -> dict[str, Any]:
    """Batch-export multiple Inventor files into multiple formats strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return batch_export_formats(
            app,
            file_paths,
            output_dir,
            formats=formats or [".step"],
            overwrite=overwrite,
            close_documents=close_documents,
            step_protocol=step_protocol,
            stl_units=stl_units,
            stl_resolution=stl_resolution,
            stl_binary=stl_binary,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_capture_review_views(
    output_dir: str,
    basename: str = "review",
    views: list[str] | None = None,
    width: int = 1600,
    height: int = 1000,
    clear_selection: bool = True,
    display_mode: str | None = None,
) -> dict[str, Any]:
    """Capture a multi-angle PNG inspection pack of the active Inventor model inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        return capture_review_views(
            app,
            output_dir,
            basename=basename,
            views=views,
            width=width,
            height=height,
            doc=doc,
            clear_selection=clear_selection,
            display_mode=display_mode,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, **classify_session_error(exc)}


def inv_review_model(
    output_dir: str,
    basename: str = "review",
    views: list[str] | None = None,
    expected_outputs: list[str] | None = None,
    width: int = 1600,
    height: int = 1000,
    capture_views: bool = True,
    density_kg_m3: float | None = None,
) -> dict[str, Any]:
    """Run full model health, sketch, metrology, iProperty, and multi-angle PNG review with DFM-ready inventor_brep."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = _require_active_document(app)
        report, report_path = run_review(
            app,
            doc,
            output_dir=output_dir,
            basename=basename,
            views=views,
            expected_outputs=expected_outputs,
            width=width,
            height=height,
            capture_views=capture_views,
            density_kg_m3=density_kg_m3,
            workspace_root=ws_root,
        )
        evaluation = report.get("evaluation") or {}
        eval_status = evaluation.get("status", "unknown")
        ok = eval_status not in {"fail", "blocked"}
        return {
            "ok": ok,
            "status": (
                "failed"
                if eval_status == "fail"
                else "blocked"
                if eval_status == "blocked"
                else "review_required"
                if evaluation.get("manual_review_required")
                else "ok"
            ),
            "report_path": report_path,
            "summary_path": report.get("summary_path"),
            "evaluation": evaluation,
            "checks": report.get("checks"),
            "previews": report.get("previews", []),
            "preview_paths": report.get("preview_paths", []),
            "sketch_quality": report.get("sketch_quality"),
            "cad_spec": report.get("cad_spec"),
            "inventor_brep": report.get("inventor_brep"),
            "iproperties": report.get("iproperties"),
            "manual_review_required": bool(evaluation.get("manual_review_required", True)),
            "model": report.get("model"),
        }
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_validate_design_spec(
    spec: str | dict[str, Any],
) -> dict[str, Any]:
    """Validate and normalize a parametric design_spec dict or JSON file path without touching Inventor."""
    try:
        if isinstance(spec, str):
            res = load_design_spec(spec)
        elif isinstance(spec, dict):
            res = validate_design_spec(spec)
        else:
            return {"ok": False, "status": "error", "error": "spec must be a dict or JSON file path."}
        return {"ok": res.get("status") == "ok", **res}
    except Exception as exc:
        return {"ok": False, "status": "error", "error": str(exc)}


def inv_build_from_spec(
    spec: str | dict[str, Any],
    template_path: str | None = None,
    apply_fillets: bool = True,
    verify_geometry: bool = True,
    apply_metadata: bool = True,
    apply_material: bool = True,
    output_path: str | None = None,
    export_formats: list[str] | None = None,
    export_step: bool = False,
    run_visual_review: bool = False,
    review_output_dir: str | None = None,
    review_views: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build an idempotent Autodesk Inventor .ipt part from a design_spec dict or JSON path."""
    ws_root = default_workspace_root()
    try:
        if dry_run:
            return plan_build_from_spec(
                spec,
                apply_fillets=apply_fillets,
                verify_geometry=verify_geometry,
                apply_metadata=apply_metadata,
                apply_material=apply_material,
                output_path=output_path,
                export_formats=export_formats,
                export_step=export_step,
                run_visual_review=run_visual_review,
                review_output_dir=review_output_dir,
                review_views=review_views,
                workspace_root=ws_root,
            )
        app = connect_inventor(allow_launch=False)
        return build_from_spec(
            app,
            spec,
            template_path=template_path,
            apply_fillets=apply_fillets,
            verify_geometry=verify_geometry,
            apply_metadata=apply_metadata,
            apply_material=apply_material,
            output_path=output_path,
            export_formats=export_formats,
            export_step=export_step,
            run_visual_review=run_visual_review,
            review_output_dir=review_output_dir,
            review_views=review_views,
            dry_run=False,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "error", **classify_session_error(exc)}


def inv_read_artifact(
    artifact_id: str,
    offset: int = 0,
    max_bytes: int = 65536,
    encoding: str = "auto",
) -> dict[str, Any]:
    """Read a bounded SHA-256 verified slice from a published opaque artifact handle inside CAD-Workspace\\Inventor."""
    try:
        access = ArtifactAccess(root=default_workspace_root())
        path, data, meta = access.read(artifact_id, offset=int(offset), max_bytes=int(max_bytes))
        enc_key = str(encoding or "auto").strip().lower()
        text_exts = {".json", ".md", ".csv", ".svg", ".step", ".stp", ".igs", ".iges", ".sat", ".obj"}
        if enc_key == "utf-8" or (enc_key == "auto" and path.suffix.lower() in text_exts):
            return {
                "ok": True,
                "artifact_id": artifact_id,
                "name": path.name,
                "encoding": "utf-8",
                "content": data.decode("utf-8", errors="replace"),
                **meta,
            }
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "name": path.name,
            "encoding": "base64",
            "content_base64": base64.b64encode(data).decode("ascii"),
            **meta,
        }
    except Exception as exc:
        return {"ok": False, "artifact_id": artifact_id, "error": str(exc)}


# ---------------------------------------------------------------------------
# Phase 2A Automated TCVN 2D Drawing Tools (TTCN-Arial - Inventor 2021.idw)
# ---------------------------------------------------------------------------


def inv_validate_drawing_spec(
    spec: str | dict[str, Any],
) -> dict[str, Any]:
    """Validate a TCVN/ISO 2D DrawingSpec against STV v1.1.0 and compute First-Angle layout preview."""
    try:
        return validate_drawing_spec(spec)
    except Exception as exc:
        return {"ok": False, "status": "blocked", "error": str(exc)}


def inv_create_drawing(
    model_path: str | None = None,
    template_path: str | None = None,
    sheet_preset: str = "BVCT",
    sheet_size: str | None = None,
    orientation: str | None = None,
    prune_unused_sheets: bool = True,
    auto_name_sheet: bool = True,
    create_visible: bool = True,
    auto_layout_views: bool = False,
    model_size_mm: list[float] | None = None,
    model_up_axis: str = "Y",
    base_view_orientation: str = "front",
    side_view: str = "left",
    include_top: bool = True,
    include_side: bool = True,
    include_isometric: bool = False,
    scale: float | str | None = None,
    view_style: str = "hidden_line_removed",
) -> dict[str, Any]:
    """Create a new TCVN 2D drawing from TTCN-Arial - Inventor 2021.idw with optional First-Angle views."""
    try:
        app = connect_inventor(allow_launch=False)
        model_ref: Any = model_path if (model_path and str(model_path).strip()) else getattr(app, "ActiveDocument", None)
        drawing_doc, result = create_drawing_from_template(
            app,
            model_ref,
            template_path=template_path,
            sheet_preset=sheet_preset,
            sheet_size=sheet_size,
            orientation=orientation,
            prune_unused_sheets=prune_unused_sheets,
            auto_name_sheet=auto_name_sheet and not auto_layout_views,
            create_visible=create_visible,
        )
        if auto_layout_views and model_ref is not None:
            sheet = getattr(drawing_doc, "ActiveSheet", None)
            from inv_drawing import _resolve_model_document

            resolved_model, _opened = _resolve_model_document(app, model_ref)
            layout_res = auto_layout_standard_views(
                app,
                sheet,
                resolved_model,
                model_size_mm=model_size_mm,
                paper_size=sheet_size,
                orientation=orientation,
                sheet_preset=result["sheet_preset"],
                model_up_axis=model_up_axis,
                base_view_orientation=base_view_orientation,
                side_view=side_view,
                include_top=include_top,
                include_side=include_side,
                include_isometric=include_isometric,
                requested_scale=scale,
                view_style=view_style,
                auto_name_sheet=auto_name_sheet,
                drawing_doc=drawing_doc,
            )
            result["views_layout"] = layout_res
            result["auto_name_sheet"] = bool(auto_name_sheet)
            if layout_res.get("sheet_naming"):
                result["sheet_naming"] = layout_res["sheet_naming"]
                result["auto_name_pending"] = False
            renamed_sheet = str(getattr(sheet, "Name", "") or "")
            if renamed_sheet:
                result["active_sheet_name"] = renamed_sheet
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_drawing_view(
    view_kind: str = "auto_standard",
    model_path: str | None = None,
    parent_view_name: str | None = None,
    position_mm: list[float] | None = None,
    scale: float | str | None = None,
    orientation: str = "front",
    model_up_axis: str = "Y",
    view_style: str = "hidden_line_removed",
    show_label: bool = False,
    label: str | None = None,
    model_size_mm: list[float] | None = None,
    sheet_preset: str = "BVCT",
    side_view: str = "left",
    include_top: bool = True,
    include_side: bool = True,
    include_isometric: bool = False,
    allow_extended_scales: bool = False,
    gap_mm: float = 20.0,
    dimension_margin_mm: float = 15.0,
    auto_name_sheet: bool = True,
    allow_existing_views: bool = False,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add a BaseView, ProjectedView, or First-Angle auto-layout standard views to the active drawing."""
    try:
        from inv_drawing import _find_view_by_name, _require_drawing_document, _resolve_model_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name)
        kind = str(view_kind or "auto_standard").strip().lower()

        if kind == "projected":
            if position_mm is None or len(position_mm) < 2:
                raise ValueError("ProjectedView requires position_mm [x_mm, y_mm].")
            parent = _find_view_by_name(sheet, parent_view_name)
            _v, meta = add_projected_view(
                app,
                sheet,
                parent,
                position_mm,
                view_style=view_style if view_style != "hidden_line_removed" else "from_base",
                scale=scale,
                show_label=show_label,
                label=label,
                drawing_doc=drawing_doc,
            )
            return meta

        if not model_path:
            raise ValueError(f"view_kind='{kind}' requires model_path to the 3D .ipt/.iam document.")
        model_doc, _opened = _resolve_model_document(app, model_path)

        if kind == "base":
            if position_mm is None or len(position_mm) < 2:
                raise ValueError("BaseView requires position_mm [x_mm, y_mm].")
            _v, meta = add_base_view(
                app,
                sheet,
                model_doc,
                position_mm,
                scale=scale if scale is not None else 1.0,
                orientation=orientation,
                model_up_axis=model_up_axis,
                view_style=view_style,
                show_label=show_label,
                label=label,
                drawing_doc=drawing_doc,
            )
            return meta

        if kind in {"auto_standard", "standard", "auto"}:
            return auto_layout_standard_views(
                app,
                sheet,
                model_doc,
                model_size_mm=model_size_mm,
                sheet_preset=sheet_preset,
                model_up_axis=model_up_axis,
                base_view_orientation=orientation,
                side_view=side_view,
                include_top=include_top,
                include_side=include_side,
                include_isometric=include_isometric,
                requested_scale=scale,
                allow_extended_scales=allow_extended_scales,
                view_style=view_style,
                gap_mm=gap_mm,
                dimension_margin_mm=dimension_margin_mm,
                auto_name_sheet=auto_name_sheet,
                allow_existing_views=allow_existing_views,
                drawing_doc=drawing_doc,
            )

        return {
            "ok": False,
            "status": "fail",
            "error": f"Unsupported view_kind '{view_kind}'. Expected 'base', 'projected', or 'auto_standard'.",
        }
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_section_view(
    cut_start_mm: list[float],
    cut_end_mm: list[float],
    position_mm: list[float],
    parent_view_name: str | None = None,
    label: str = "A",
    scale: float | str | None = None,
    view_style: str = "from_base",
    show_label: bool = True,
    full_depth: bool = True,
    section_depth_mm: float | None = None,
    reverse_direction: bool = False,
    aligned: bool = True,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add a SectionDrawingView to the active DrawingDocument from a cutting line in mm."""
    try:
        from inv_drawing import _find_view_by_name, _require_drawing_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name)
        parent = _find_view_by_name(sheet, parent_view_name)
        _view, meta = add_section_view(
            app,
            sheet,
            parent,
            cut_start_mm,
            cut_end_mm,
            position_mm,
            label=label,
            scale=scale,
            view_style=view_style,
            show_label=show_label,
            full_depth=full_depth,
            section_depth_mm=section_depth_mm,
            reverse_direction=reverse_direction,
            aligned=aligned,
            drawing_doc=drawing_doc,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_detail_view(
    fence_center_mm: list[float],
    position_mm: list[float],
    fence_radius_mm: float | None = None,
    parent_view_name: str | None = None,
    label: str = "B",
    scale: float | str = 2.0,
    view_style: str = "from_base",
    circular_fence: bool = True,
    fence_corner_two_mm: list[float] | None = None,
    show_label: bool = True,
    display_full_boundary: bool = True,
    display_connection_line: bool = True,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add a circular or rectangular DetailDrawingView to the active DrawingDocument in mm."""
    try:
        from inv_drawing import _find_view_by_name, _require_drawing_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name)
        parent = _find_view_by_name(sheet, parent_view_name)
        _view, meta = add_detail_view(
            app,
            sheet,
            parent,
            fence_center_mm,
            fence_radius_mm,
            position_mm,
            label=label,
            scale=scale,
            view_style=view_style,
            circular_fence=circular_fence,
            fence_corner_two_mm=fence_corner_two_mm,
            show_label=show_label,
            display_full_boundary=display_full_boundary,
            display_connection_line=display_connection_line,
            drawing_doc=drawing_doc,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_drawing_annotations(
    add_centermarks: bool = True,
    add_centerlines: bool = True,
    retrieve_dimensions: bool = True,
    arrange_dimensions: bool = True,
    add_hole_notes: bool = True,
    include_hole_quantity: bool = True,
    deduplicate_hole_dimensions: bool = True,
    hole_note_offset_mm: list[float] | None = None,
    view_names: list[str] | None = None,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add centermarks/centerlines, retrieve & arrange model dimensions, and add hole/thread notes."""
    try:
        from inv_drawing import _find_view_by_name, _require_drawing_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name)
        views = [_find_view_by_name(sheet, vn) for vn in view_names] if view_names else None

        report: dict[str, Any] = {"ok": True, "sheet": str(getattr(sheet, "Name", "") or "")}
        if add_centermarks or add_centerlines:
            cm_res = add_centermarks_and_centerlines(
                app,
                sheet,
                views=views,
                add_centermarks=add_centermarks,
                add_centerlines=add_centerlines,
                drawing_doc=drawing_doc,
            )
            report["centermarks_centerlines"] = cm_res
            if not cm_res.get("ok"):
                report["ok"] = False
        if retrieve_dimensions:
            dim_res = retrieve_model_dimensions(
                app,
                sheet,
                views=views,
                arrange=arrange_dimensions,
                drawing_doc=drawing_doc,
            )
            report["dimensions"] = dim_res
            if not dim_res.get("ok"):
                report["ok"] = False
        if add_hole_notes:
            offset = tuple(hole_note_offset_mm[:2]) if hole_note_offset_mm and len(hole_note_offset_mm) >= 2 else (12.0, 12.0)
            hole_res = add_hole_and_thread_notes(
                app,
                sheet,
                views=views,
                offset_mm=offset,
                include_hole_quantity=include_hole_quantity,
                deduplicate_hole_dimensions=deduplicate_hole_dimensions,
                drawing_doc=drawing_doc,
            )
            report["hole_thread_notes"] = hole_res
        return report
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_technical_requirements(
    lines: list[str] | None = None,
    heading: str = DEFAULT_YCKT_HEADING,
    general_tolerance: str = "TCVN 2263-1:2007-mk",
    text_style_name: str = DEFAULT_YCKT_TEXT_STYLE,
    position_mm: list[float] | None = None,
    box_width_mm: float | None = None,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add Technical Requirements (YCKT) GeneralNote above the KTM title block using TCVN 2.5 (YCKT)."""
    try:
        from inv_drawing import _require_drawing_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name)
        return add_technical_requirements_note(
            app,
            sheet,
            lines=lines,
            heading=heading,
            general_tolerance=general_tolerance,
            text_style_name=text_style_name,
            position_mm=position_mm,
            box_width_mm=box_width_mm,
            drawing_doc=drawing_doc,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_sync_sheet_names(
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Auto-name drawing sheets to <Stock Number>-<Part Number> from Design Tracking Properties."""
    try:
        from inv_drawing import _require_drawing_document, _resolve_target_sheet

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        target_sheet = _resolve_target_sheet(drawing_doc, sheet_name=sheet_name) if sheet_name else None
        return sync_sheet_names(app, drawing_doc, sheet=target_sheet)
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_export_drawing_pdf(
    output_path: str,
    save_idw_path: str | None = None,
    all_color_as_black: bool = False,
    remove_line_weights: bool = False,
    vector_resolution: int = 400,
    sheet_range: str = "all",
    from_sheet: int = 1,
    to_sheet: int = 1,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Export the active DrawingDocument to PDF (and optionally save .idw) inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        from inv_drawing import _require_drawing_document

        app = connect_inventor(allow_launch=False)
        drawing_doc = _require_drawing_document(app)
        saved_idw = None
        if save_idw_path and str(save_idw_path).strip():
            saved_idw = save_drawing(
                app,
                drawing_doc,
                save_idw_path.strip(),
                overwrite=overwrite,
                workspace_root=ws_root,
            )
        pdf_res = export_drawing_pdf(
            app,
            drawing_doc,
            output_path,
            all_color_as_black=all_color_as_black,
            remove_line_weights=remove_line_weights,
            vector_resolution=vector_resolution,
            sheet_range=sheet_range,
            from_sheet=from_sheet,
            to_sheet=to_sheet,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
        if saved_idw is not None:
            pdf_res["saved_idw"] = saved_idw
        return pdf_res
    except Exception as exc:
        return {"ok": False, "success": False, **classify_session_error(exc)}


def inv_generate_drawing_from_spec(
    spec: str | dict[str, Any],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a full TCVN 2D drawing (.idw + .pdf) from a DrawingSpec dict or JSON file."""
    ws_root = default_workspace_root()
    try:
        if dry_run:
            return generate_drawing_from_spec(None, spec, dry_run=True, workspace_root=ws_root)
        app = connect_inventor(allow_launch=False)
        return generate_drawing_from_spec(app, spec, dry_run=False, workspace_root=ws_root)
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Phase 2B Handlers: GD&T, Tolerance Extraction, Drawing Package & Drawing Review
# ---------------------------------------------------------------------------


def inv_add_datum_identifier(
    datum_label: str = "A",
    target_point_mm: list[float] | None = None,
    leader_points_mm: list[list[float]] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    arrowhead_type: str = "datum_filled",
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    style_name: str | None = None,
) -> dict[str, Any]:
    """Add an ISO/TCVN Datum Identifier Symbol onto the active DrawingDocument (mm -> cm)."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_datum_identifier(
            app,
            None,
            sheet_name=sheet_name,
            view_name=view_name,
            target_point_mm=target_point_mm,
            leader_points_mm=leader_points_mm,
            datum_label=datum_label,
            arrowhead_type=arrowhead_type,
            attach_to_curve=attach_to_curve,
            curve_index=curve_index,
            style_name=style_name,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_feature_control_frame(
    geometric_characteristic: str | None = None,
    tolerance_mm: float | None = None,
    datum_refs: list[Any] | None = None,
    material_condition: str | None = None,
    diameter_zone: bool = False,
    spherical_diameter: bool = False,
    lower_tolerance_mm: float | None = None,
    projected_zone_mm: float | None = None,
    free_state: bool = False,
    leader_points_mm: list[list[float]] | None = None,
    target_point_mm: list[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    all_around: bool = False,
    datum_identifier: str = "",
    notes: str = "",
    rows: list[dict[str, Any]] | None = None,
    style_name: str | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    comma_decimal: bool = True,
    use_aigdt_tags: bool = False,
    stv_grade: int | None = None,
    stv_nominal_mm: float | None = None,
) -> dict[str, Any]:
    """Add a single or multi-row/composite GD&T FeatureControlFrame aligned with STV B01/B02 (mm -> cm)."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_feature_control_frame(
            app,
            None,
            geometric_characteristic=geometric_characteristic,
            tolerance_mm=tolerance_mm,
            datum_refs=datum_refs or (),
            material_condition=material_condition,
            diameter_zone=diameter_zone,
            spherical_diameter=spherical_diameter,
            lower_tolerance_mm=lower_tolerance_mm,
            projected_zone_mm=projected_zone_mm,
            free_state=free_state,
            leader_points_mm=leader_points_mm,
            target_point_mm=target_point_mm,
            sheet_name=sheet_name,
            view_name=view_name,
            all_around=all_around,
            datum_identifier=datum_identifier,
            notes=notes,
            rows=rows,
            style_name=style_name,
            attach_to_curve=attach_to_curve,
            curve_index=curve_index,
            comma_decimal=comma_decimal,
            use_aigdt_tags=use_aigdt_tags,
            stv_grade=stv_grade,
            stv_nominal_mm=stv_nominal_mm,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_surface_texture_symbol(
    ra_um: float | None = None,
    rz_um: float | None = None,
    ra_min_um: float | None = None,
    machining_requirement: str = "material_removal_required",
    leader_points_mm: list[list[float]] | None = None,
    target_point_mm: list[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    all_around: bool = False,
    majority: bool = False,
    force_tail: bool = False,
    production_method: str = "",
    sampling_length: str = "",
    lay_direction: str | None = None,
    machining_allowance: str = "",
    additional_roughness: str = "",
    style_name: str | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    comma_decimal: bool = True,
    iso_1302_2002_prefix: bool = False,
) -> dict[str, Any]:
    """Add a SurfaceTextureSymbol per STV B03 onto the active DrawingDocument (mm -> cm)."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_surface_texture_symbol(
            app,
            None,
            ra_um=ra_um,
            rz_um=rz_um,
            ra_min_um=ra_min_um,
            machining_requirement=machining_requirement,
            leader_points_mm=leader_points_mm,
            target_point_mm=target_point_mm,
            sheet_name=sheet_name,
            view_name=view_name,
            all_around=all_around,
            majority=majority,
            force_tail=force_tail,
            production_method=production_method,
            sampling_length=sampling_length,
            lay_direction=lay_direction,
            machining_allowance=machining_allowance,
            additional_roughness=additional_roughness,
            style_name=style_name,
            attach_to_curve=attach_to_curve,
            curve_index=curve_index,
            comma_decimal=comma_decimal,
            iso_1302_2002_prefix=iso_1302_2002_prefix,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_leader_note(
    text: str,
    leader_points_mm: list[list[float]] | None = None,
    target_point_mm: list[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    text_style: str | None = None,
    dimension_style: str | None = None,
    arrowhead_type: str | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
) -> dict[str, Any]:
    """Add a LeaderNote via Sheet.DrawingNotes.LeaderNotes.Add onto the active DrawingDocument (mm -> cm)."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_leader_note(
            app,
            None,
            text=text,
            leader_points_mm=leader_points_mm,
            target_point_mm=target_point_mm,
            sheet_name=sheet_name,
            view_name=view_name,
            text_style=text_style,
            dimension_style=dimension_style,
            arrowhead_type=arrowhead_type,
            attach_to_curve=attach_to_curve,
            curve_index=curve_index,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_apply_gdt_annotations(
    annotations_spec: dict[str, Any] | list[dict[str, Any]],
    sheet_name: str | None = None,
    strict_datum_check: bool = False,
) -> dict[str, Any]:
    """Batch-apply datums, FCFs, surface texture symbols, and leader notes onto the active DrawingDocument."""
    try:
        app = connect_inventor(allow_launch=False)
        return apply_gdt_annotations(
            app,
            None,
            annotations_spec,
            sheet_name=sheet_name,
            strict_datum_check=strict_datum_check,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_extract_tolerances(
    sheet_name: str | None = None,
    resolve_stv: bool = True,
    csv_output_path: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Extract dimensional tolerances, ISO fits, threads, FCFs, and roughness backed by STV scripts."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        summary = build_tolerance_summary(
            app,
            None,
            sheet_name=sheet_name,
            resolve_stv=resolve_stv,
        )
        if summary.get("ok") and csv_output_path and str(csv_output_path).strip():
            csv_file = write_tolerance_csv(
                summary.get("dimensions") or [],
                csv_output_path.strip(),
                overwrite=overwrite,
                workspace_root=ws_root,
            )
            summary["csv_path"] = str(csv_file)
        return summary
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_format_parts_list_tcvn(
    sheet_name: str | None = None,
    parts_list_index: int = 1,
    style_config: dict[str, Any] | None = None,
    apply_modify_bk_grouping: bool = True,
    reposition: bool = True,
) -> dict[str, Any]:
    """Headless MODIFY_BK port formatting TCVN Parts List columns, alignments, 3-group headers, and BOM commit."""
    try:
        app = connect_inventor(allow_launch=False)
        return format_parts_list_tcvn(
            app,
            None,
            sheet_name=sheet_name,
            parts_list_index=parts_list_index,
            style_config=style_config,
            apply_modify_bk_grouping=apply_modify_bk_grouping,
            reposition=reposition,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_parts_list(
    view_name: str | None = None,
    sheet_name: str | None = None,
    position_mm: list[float] | None = None,
    level: str = "structured",
    numbering_scheme: str = "numeric",
    number_of_sections: int = 1,
    wrap_left: bool = True,
    format_tcvn: bool = True,
    style_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add a PartsList to the active DrawingDocument (mm -> cm) and optionally run format_parts_list_tcvn."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_parts_list(
            app,
            None,
            view_name,
            sheet_name=sheet_name,
            position_mm=position_mm,
            level=level,
            numbering_scheme=numbering_scheme,
            number_of_sections=number_of_sections,
            wrap_left=wrap_left,
            format_tcvn=format_tcvn,
            style_config=style_config,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_balloons(
    view_name: str | None = None,
    sheet_name: str | None = None,
    balloon_type: str = "linear",
    placement_side: str = "right",
    offset_mm: float = 15.0,
    spacing_mm: float = 10.0,
    targets: list[dict[str, Any]] | None = None,
    max_balloons: int = 40,
) -> dict[str, Any]:
    """Place aligned TCVN assembly position balloons (STV C09 §5, mm -> cm) around a drawing view."""
    try:
        app = connect_inventor(allow_launch=False)
        return add_auto_balloons(
            app,
            None,
            view_name,
            sheet_name=sheet_name,
            balloon_type=balloon_type,
            placement_side=placement_side,
            offset_mm=offset_mm,
            spacing_mm=spacing_mm,
            targets=targets,
            max_balloons=max_balloons,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_build_drawing_package(
    output_dir: str,
    spec: str | dict[str, Any] | None = None,
    basename: str | None = None,
    export_pdf: bool = True,
    export_dxf: bool = False,
    export_dwg: bool = False,
    run_review: bool = True,
    format_parts_list: bool = True,
    parts_list_style_config: dict[str, Any] | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Build a multi-format TCVN release package (.idw, .pdf, optional .dxf/.dwg, review, manifest)."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        target = spec if spec is not None else getattr(app, "ActiveDocument", None)
        return build_drawing_package(
            app,
            target,
            output_dir,
            basename=basename,
            export_pdf=export_pdf,
            export_dxf=export_dxf,
            export_dwg=export_dwg,
            run_review=run_review,
            format_parts_list=format_parts_list,
            parts_list_style_config=parts_list_style_config,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_review_drawing(
    sheet_name: str | None = None,
    pdf_path: str | None = None,
    structure: dict[str, Any] | None = None,
    spec: dict[str, Any] | None = None,
    output_dir: str | None = None,
    report_path: str | None = None,
    basename: str | None = None,
    render_pdf_pngs: bool = False,
    dpi: int = 150,
    allow_extended_scales: bool = True,
) -> dict[str, Any]:
    """Run automated 2D geometric/layout QA, STV C10 pre-release gate, and PDF visual/text audit."""
    ws_root = default_workspace_root()
    try:
        app = None if structure is not None else connect_inventor(allow_launch=False)
        return review_drawing(
            app,
            None,
            sheet_name=sheet_name,
            pdf_path=pdf_path,
            structure=structure,
            spec=spec,
            output_dir=output_dir,
            report_path=report_path,
            basename=basename,
            render_pdf_pngs=render_pdf_pngs,
            dpi=dpi,
            allow_extended_scales=allow_extended_scales,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Phase 3A Assembly & Sheet Metal Parity Tool Implementations
# ---------------------------------------------------------------------------


def inv_open_document(
    path: str,
    open_visible: bool = True,
    expect_assembly: bool = False,
) -> dict[str, Any]:
    """Open an existing Autodesk Inventor document (.ipt/.iam/.idw/.dwg)."""
    try:
        app = connect_inventor(allow_launch=False)
        _doc, meta = open_inventor_document(
            app,
            path,
            open_visible=open_visible,
            expect_assembly=expect_assembly,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_assembly(
    template_path: str | None = None,
    create_visible: bool = True,
) -> dict[str, Any]:
    """Create a new Metric Autodesk Inventor AssemblyDocument (.iam) confirming MMGS units."""
    try:
        app = connect_inventor(allow_launch=False)
        _doc, meta = new_metric_assembly(
            app,
            template_path=template_path,
            create_visible=create_visible,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_component(
    path: str,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    rx_deg: float = 0.0,
    ry_deg: float = 0.0,
    rz_deg: float = 0.0,
    grounded: bool | None = None,
    name: str | None = None,
    fit_view: bool = False,
) -> dict[str, Any]:
    """Insert a .ipt or .iam component into the active assembly with a 4x4 transform (mm/deg -> cm/rad)."""
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        _occ, result = add_component(
            app,
            asm_doc,
            path,
            x_mm=x_mm,
            y_mm=y_mm,
            z_mm=z_mm,
            rx_deg=rx_deg,
            ry_deg=ry_deg,
            rz_deg=rz_deg,
            grounded=grounded,
            name=name,
            fit_view=fit_view,
        )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_list_components(
    top_level_only: bool = True,
    include_suppressed: bool = True,
    include_mass_summary: bool = False,
) -> dict[str, Any]:
    """List occurrences and tree metadata of the active AssemblyDocument (.iam) in MMGS."""
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        components = get_components(
            asm_doc,
            top_level_only=top_level_only,
            include_suppressed=include_suppressed,
        )
        payload: dict[str, Any] = {
            "ok": True,
            "document": str(getattr(asm_doc, "DisplayName", "") or ""),
            "top_level_only": bool(top_level_only),
            "component_count": len(components),
            "components": components,
        }
        if include_mass_summary:
            payload["mass_and_bbox"] = get_assembly_mass_and_bbox(asm_doc)
        return payload
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_manage_component(
    component_keyword: str,
    action: str = "ground",
    new_part_path: str | None = None,
    replace_all: bool = False,
    skip_document_save: bool = True,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    rx_deg: float = 0.0,
    ry_deg: float = 0.0,
    rz_deg: float = 0.0,
    ignore_constraints: bool = False,
) -> dict[str, Any]:
    """Ground/unground, suppress/unsuppress, replace, transform, or delete an assembly component."""
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        act = str(action or "ground").strip().lower()
        if act in {"ground", "fix"}:
            return set_component_grounded(app, asm_doc, component_keyword, grounded=True)
        if act in {"unground", "float"}:
            return set_component_grounded(app, asm_doc, component_keyword, grounded=False)
        if act == "suppress":
            return suppress_component(
                app, asm_doc, component_keyword, skip_document_save=skip_document_save
            )
        if act == "unsuppress":
            return unsuppress_component(app, asm_doc, component_keyword)
        if act == "replace":
            if not new_part_path or not str(new_part_path).strip():
                raise ValueError("action='replace' requires new_part_path.")
            return replace_component(
                app, asm_doc, component_keyword, new_part_path, replace_all=replace_all
            )
        if act == "transform":
            return set_component_transform(
                app,
                asm_doc,
                component_keyword,
                x_mm=x_mm,
                y_mm=y_mm,
                z_mm=z_mm,
                rx_deg=rx_deg,
                ry_deg=ry_deg,
                rz_deg=rz_deg,
                ignore_constraints=ignore_constraints,
            )
        if act == "delete":
            return delete_component(app, asm_doc, component_keyword)
        raise ValueError(
            f"Unsupported component action '{action}'. Expected: ground, unground, suppress, "
            "unsuppress, replace, transform, delete."
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_constraint(
    constraint_type: str,
    component_a: str | None = None,
    entity_a: Any = None,
    component_b: str | None = None,
    entity_b: Any = None,
    offset_mm: float = 0.0,
    distance_mm: float | None = None,
    angle_deg: float = 0.0,
    axes_opposed: bool = True,
    lock_rotation: bool = False,
    inside_tangency: bool = False,
    inferred_a: str = "none",
    inferred_b: str = "none",
    solution_type: str | None = None,
    reference_vector_component: str | None = None,
    reference_vector_entity: Any = None,
    radius_a_min_mm: float = 0.0,
    radius_a_max_mm: float | None = None,
    radius_b_min_mm: float = 0.0,
    radius_b_max_mm: float | None = None,
    ratio: float = 1.0,
    forward_direction: bool = True,
    name: str | None = None,
) -> dict[str, Any]:
    """Add a native assembly constraint (mate, flush, insert, concentric, angle, tangent, gear)."""
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        ctype = str(constraint_type or "").strip().lower()
        eff_offset = float(distance_mm) if distance_mm is not None else float(offset_mm)

        if ctype in {"mate", "coincident", "distance"}:
            _con, res = add_mate_constraint(
                app,
                asm_doc,
                component_a,
                entity_a if entity_a is not None else "XY",
                component_b,
                entity_b if entity_b is not None else "XY",
                offset_mm=eff_offset,
                inferred_a=inferred_a,
                inferred_b=inferred_b,
                solution_type=solution_type,
                name=name,
            )
            return res
        if ctype == "flush":
            _con, res = add_flush_constraint(
                app,
                asm_doc,
                component_a,
                entity_a if entity_a is not None else "XY",
                component_b,
                entity_b if entity_b is not None else "XY",
                offset_mm=eff_offset,
                name=name,
            )
            return res
        if ctype == "insert":
            _con, res = add_insert_constraint(
                app,
                asm_doc,
                component_a,
                entity_a,
                component_b,
                entity_b,
                distance_mm=eff_offset,
                axes_opposed=axes_opposed,
                lock_rotation=lock_rotation,
                name=name,
            )
            return res
        if ctype == "concentric":
            if entity_a is None and entity_b is None:
                if not component_a or not component_b:
                    raise ValueError("concentric constraint by cylinders requires component_a and component_b.")
                _con, res = add_concentric_mate_by_cylinders(
                    app,
                    asm_doc,
                    component_a,
                    component_b,
                    radius_a_min_mm=radius_a_min_mm,
                    radius_a_max_mm=radius_a_max_mm,
                    radius_b_min_mm=radius_b_min_mm,
                    radius_b_max_mm=radius_b_max_mm,
                    offset_mm=eff_offset,
                    solution_type=solution_type or "undirected",
                    name=name,
                )
                return res
            _con, res = add_mate_constraint(
                app,
                asm_doc,
                component_a,
                entity_a,
                component_b,
                entity_b,
                offset_mm=eff_offset,
                inferred_a="line",
                inferred_b="line",
                solution_type=solution_type or "undirected",
                name=name,
            )
            return res
        if ctype == "angle":
            _con, res = add_angle_constraint(
                app,
                asm_doc,
                component_a,
                entity_a,
                component_b,
                entity_b,
                angle_deg=angle_deg,
                solution_type=solution_type or "directed",
                reference_vector_component=reference_vector_component,
                reference_vector_entity=reference_vector_entity,
                name=name,
            )
            return res
        if ctype == "tangent":
            _con, res = add_tangent_constraint(
                app,
                asm_doc,
                component_a,
                entity_a,
                component_b,
                entity_b,
                inside_tangency=inside_tangency,
                offset_mm=eff_offset,
                name=name,
            )
            return res
        if ctype in {"gear", "rotate_rotate"}:
            if not component_a or not component_b:
                raise ValueError("gear constraint requires component_a and component_b.")
            _con, res = add_gear_constraint(
                app,
                asm_doc,
                component_a,
                entity_a if entity_a is not None else {"kind": "cylinder", "min_radius_mm": radius_a_min_mm, "max_radius_mm": radius_a_max_mm},
                component_b,
                entity_b if entity_b is not None else {"kind": "cylinder", "min_radius_mm": radius_b_min_mm, "max_radius_mm": radius_b_max_mm},
                ratio=ratio,
                forward_direction=forward_direction,
                name=name,
            )
            return res
        raise ValueError(
            f"Unsupported constraint_type '{constraint_type}'. Expected: mate, coincident, distance, "
            "flush, insert, concentric, angle, tangent, gear."
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_inspect_constraints() -> dict[str, Any]:
    """Read-only inspection of all AssemblyConstraints on the active AssemblyDocument (.iam)."""
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        return inspect_constraints(asm_doc)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_extract_assembly_bom(
    view_type: str = "structured",
    first_level_only: bool = False,
    include_mass: bool = True,
    csv_output_path: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Extract Structured or Parts-Only BOM from BOM.BOMViews with optional workspace CSV export."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        return extract_assembly_bom(
            asm_doc,
            view_type=view_type,
            first_level_only=first_level_only,
            include_mass=include_mass,
            csv_output_path=csv_output_path,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_sheet_metal(
    convert_active: bool = False,
    template_path: str | None = None,
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    bend_relief_shape: str | None = None,
    create_visible: bool = True,
) -> dict[str, Any]:
    """Create a new Metric Sheet Metal .ipt from Sheet Metal.ipt preset or convert the active part."""
    try:
        app = connect_inventor(allow_launch=False)
        if convert_active:
            res = convert_to_sheet_metal(app)
            if res.get("ok") and any(
                v is not None for v in (thickness_mm, bend_radius_mm, k_factor, bend_relief_shape)
            ):
                rule_res = configure_sheet_metal_rule(
                    app,
                    thickness_mm=thickness_mm,
                    bend_radius_mm=bend_radius_mm,
                    k_factor=k_factor,
                    bend_relief_shape=bend_relief_shape,
                )
                res["rule"] = rule_res.get("rule")
            return res
        _doc, meta = new_sheet_metal_part(
            app,
            template_path=template_path,
            thickness_mm=thickness_mm,
            bend_radius_mm=bend_radius_mm,
            k_factor=k_factor,
            bend_relief_shape=bend_relief_shape,
            create_visible=create_visible,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_configure_sheet_metal_rule(
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    bend_relief_shape: str | None = None,
    bend_relief_width_mm: float | None = None,
    bend_relief_depth_mm: float | None = None,
    minimum_remnant_mm: float | None = None,
    gap_size_mm: float | None = None,
    corner_relief_shape: str | None = None,
    corner_relief_size_mm: float | None = None,
    style_name: str | None = None,
    copy_to_new_style: bool = False,
) -> dict[str, Any]:
    """Configure Sheet Metal rule parameters (thickness, bend radius, K-factor, relief) in MMGS mm."""
    try:
        app = connect_inventor(allow_launch=False)
        return configure_sheet_metal_rule(
            app,
            thickness_mm=thickness_mm,
            bend_radius_mm=bend_radius_mm,
            k_factor=k_factor,
            bend_relief_shape=bend_relief_shape,
            bend_relief_width_mm=bend_relief_width_mm,
            bend_relief_depth_mm=bend_relief_depth_mm,
            minimum_remnant_mm=minimum_remnant_mm,
            gap_size_mm=gap_size_mm,
            corner_relief_shape=corner_relief_shape,
            corner_relief_size_mm=corner_relief_size_mm,
            style_name=style_name,
            copy_to_new_style=copy_to_new_style,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_sheet_metal_face(
    mode: str = "face",
    sketch_name: str | None = None,
    plane: str = "XY",
    shape: str = "rectangle",
    width_mm: float | None = None,
    height_mm: float | None = None,
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    radius_mm: float | None = None,
    sides: int = 6,
    points_mm: list[list[float]] | None = None,
    distance_mm: float = 50.0,
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    direction: str = "positive",
    edge_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Create a Sheet Metal Base Face (closed profile) or ContourFlange (open polyline)."""
    try:
        app = connect_inventor(allow_launch=False)
        mkey = str(mode or "face").strip().lower()
        if mkey in {"face", "base_face", "base_flange"}:
            _feat, res = create_base_face(
                app,
                sketch_name=sketch_name,
                plane=plane,
                shape=shape,
                width_mm=width_mm,
                height_mm=height_mm,
                center_x_mm=center_x_mm,
                center_y_mm=center_y_mm,
                radius_mm=radius_mm,
                sides=sides,
                points_mm=points_mm,
                thickness_mm=thickness_mm,
                bend_radius_mm=bend_radius_mm,
                k_factor=k_factor,
                direction=direction,
                feature_name=feature_name,
            )
            return res
        if mkey in {"contour_flange", "contour"}:
            _feat, res = add_contour_flange(
                app,
                sketch_name=sketch_name,
                plane=plane,
                points_mm=points_mm,
                distance_mm=distance_mm,
                direction=direction,
                bend_radius_mm=bend_radius_mm,
                edge_spec=edge_spec,
                thickness_mm=thickness_mm,
                k_factor=k_factor,
                feature_name=feature_name,
            )
            return res
        raise ValueError(f"Unsupported mode '{mode}'. Expected 'face' or 'contour_flange'.")
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_sheet_metal_flange(
    feature_kind: str = "flange",
    edge_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    distance_mm: float = 20.0,
    angle_deg: float = 90.0,
    bend_position: str = "inside_bend_face",
    height_datum: str = "outer",
    direction: str = "positive",
    bend_radius_mm: float | None = None,
    width_type: str = "edge",
    width_mm: float | None = None,
    auto_miter: bool = True,
    hem_type: str = "single",
    gap_mm: float = 0.5,
    length_mm: float = 6.0,
    radius_mm: float = 2.0,
    on_edge_side: bool = True,
    corner_type: str = "no_overlap",
    ripped_corner: bool = False,
    percent_overlap: float = 0.0,
    sketch_name: str | None = None,
    line_index: int = 1,
    bend_location: str = "centerline",
    positive_direction: bool = True,
    positive_side: bool = True,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Add a Sheet Metal Flange, Hem, CornerSeam, CornerRound, CornerChamfer, or Fold feature."""
    try:
        app = connect_inventor(allow_launch=False)
        kind = str(feature_kind or "flange").strip().lower()
        if kind in {"flange", "edge_flange"}:
            _feat, res = add_edge_flange(
                app,
                edge_spec=edge_spec,
                distance_mm=distance_mm,
                angle_deg=angle_deg,
                bend_position=bend_position,
                height_datum=height_datum,
                direction=direction,
                bend_radius_mm=bend_radius_mm,
                width_type=width_type,
                width_mm=width_mm,
                auto_miter=auto_miter,
                feature_name=feature_name,
            )
            return res
        if kind == "hem":
            _feat, res = add_hem(
                app,
                edge_spec=edge_spec,
                hem_type=hem_type,
                gap_mm=gap_mm,
                length_mm=length_mm,
                radius_mm=radius_mm,
                angle_deg=angle_deg,
                on_edge_side=on_edge_side,
                feature_name=feature_name,
            )
            return res
        if kind == "corner_round":
            _feat, res = add_corner_round(
                app,
                edge_spec=edge_spec,
                radius_mm=radius_mm,
                feature_name=feature_name,
            )
            return res
        if kind == "corner_chamfer":
            _feat, res = add_corner_chamfer(
                app,
                edge_spec=edge_spec,
                distance_mm=distance_mm,
                feature_name=feature_name,
            )
            return res
        if kind == "corner_seam":
            _feat, res = add_corner_seam(
                app,
                edge_spec=edge_spec,
                gap_width_mm=gap_mm,
                corner_type=corner_type,
                ripped_corner=ripped_corner,
                percent_overlap=percent_overlap,
                feature_name=feature_name,
            )
            return res
        if kind == "fold":
            if not sketch_name:
                raise ValueError("feature_kind='fold' requires sketch_name containing the bend line.")
            _feat, res = add_fold(
                app,
                sketch_name=sketch_name,
                line_index=line_index,
                angle_deg=angle_deg,
                bend_location=bend_location,
                bend_radius_mm=bend_radius_mm,
                positive_direction=positive_direction,
                positive_side=positive_side,
                feature_name=feature_name,
            )
            return res
        raise ValueError(
            f"Unsupported feature_kind '{feature_kind}'. Expected: flange, hem, corner_round, "
            "corner_chamfer, corner_seam, fold."
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_sheet_metal_cut(
    sketch_name: str | None = None,
    plane: str = "XY",
    face_spec: dict[str, Any] | None = None,
    shape: str = "rectangle",
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    width_mm: float | None = None,
    height_mm: float | None = None,
    radius_mm: float | None = None,
    slot_end_x_mm: float | None = None,
    slot_end_y_mm: float | None = None,
    sides: int = 6,
    points_mm: list[list[float]] | None = None,
    extent_type: str = "thickness",
    distance_mm: float | None = None,
    direction: str = "negative",
    cut_across_bends: bool = False,
    cut_normal_to_flat: bool = True,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Create a normal Sheet Metal Cut feature across thickness, through-all, distance, or bends."""
    try:
        app = connect_inventor(allow_launch=False)
        _feat, res = add_sheet_metal_cut(
            app,
            sketch_name=sketch_name,
            plane=plane,
            face_spec=face_spec,
            shape=shape,
            center_x_mm=center_x_mm,
            center_y_mm=center_y_mm,
            width_mm=width_mm,
            height_mm=height_mm,
            radius_mm=radius_mm,
            slot_end_x_mm=slot_end_x_mm,
            slot_end_y_mm=slot_end_y_mm,
            sides=sides,
            points_mm=points_mm,
            extent_type=extent_type,
            distance_mm=distance_mm,
            direction=direction,
            cut_across_bends=cut_across_bends,
            cut_normal_to_flat=cut_normal_to_flat,
            feature_name=feature_name,
        )
        return res
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_generate_flat_pattern(
    mode: str = "flat_pattern",
    base_face_spec: dict[str, Any] | None = None,
    exit_flat_pattern_edit: bool = True,
    feature_name: str | None = None,
) -> dict[str, Any]:
    """Generate/read Sheet Metal FlatPattern extents & bend table, or add Unfold/Refold feature."""
    try:
        app = connect_inventor(allow_launch=False)
        mkey = str(mode or "flat_pattern").strip().lower()
        if mkey in {"flat_pattern", "flat"}:
            return generate_flat_pattern(
                app,
                base_face_spec=base_face_spec,
                exit_flat_pattern_edit=exit_flat_pattern_edit,
            )
        if mkey == "unfold":
            _feat, res = unfold_bends(
                app,
                stationary_face_spec=base_face_spec,
                feature_name=feature_name,
            )
            return res
        if mkey == "refold":
            _feat, res = refold_bends(
                app,
                stationary_face_spec=base_face_spec,
                feature_name=feature_name,
            )
            return res
        raise ValueError(f"Unsupported mode '{mode}'. Expected: flat_pattern, unfold, refold.")
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_export_flat_pattern_dxf(
    output_path: str,
    acad_version: str = "2018",
    include_bend_lines: bool = True,
    include_tangent_lines: bool = True,
    include_sketches: bool = False,
    merge_profiles_into_polyline: bool = True,
    simplify_splines: bool = True,
    spline_tolerance_mm: float = 0.01,
    outer_profile_layer: str = "IV_OUTER_PROFILE",
    interior_profiles_layer: str = "IV_INTERIOR_PROFILES",
    bend_up_layer: str = "IV_BEND",
    bend_down_layer: str = "IV_BEND_DOWN",
    exit_flat_pattern_edit: bool = True,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Export active Sheet Metal FlatPattern to DXF via DataIO strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return export_flat_pattern_dxf(
            app,
            output_path=output_path,
            acad_version=acad_version,
            include_bend_lines=include_bend_lines,
            include_tangent_lines=include_tangent_lines,
            include_sketches=include_sketches,
            merge_profiles_into_polyline=merge_profiles_into_polyline,
            simplify_splines=simplify_splines,
            spline_tolerance_mm=spline_tolerance_mm,
            outer_profile_layer=outer_profile_layer,
            interior_profiles_layer=interior_profiles_layer,
            bend_up_layer=bend_up_layer,
            bend_down_layer=bend_down_layer,
            exit_flat_pattern_edit=exit_flat_pattern_edit,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_inspect_sheet_metal() -> dict[str, Any]:
    """Read-only Sheet Metal audit (subtype, active rule in mm, features, bodies, flat pattern)."""
    try:
        app = connect_inventor(allow_launch=False)
        part_doc, _comp_def = get_active_part_document(app)
        return sheet_metal_evidence(part_doc)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Phase 3B-1 Handlers: Delivery/Pack-and-Go, Safe File Rename, Weldments & GD&T Parity
# ---------------------------------------------------------------------------


def inv_pack_and_go(
    output_dir: str,
    include_drawings: bool = True,
    include_libraries: bool = True,
    include_suppressed: bool = False,
    skip_styles: bool = True,
    skip_templates: bool = True,
    flatten: bool = False,
    create_zip: bool = False,
    overwrite: bool = False,
    fallback_policy: str = "stage_dependencies",
) -> dict[str, Any]:
    """Execute Inventor Pack & Go (or deterministic staged fallback) inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        if doc is None:
            raise RuntimeError("No active Autodesk Inventor document is open for Pack & Go.")
        return pack_and_go(
            app,
            doc,
            output_dir,
            include_drawings=include_drawings,
            include_libraries=include_libraries,
            include_suppressed=include_suppressed,
            skip_styles=skip_styles,
            skip_templates=skip_templates,
            flatten=flatten,
            create_zip=create_zip,
            overwrite=overwrite,
            fallback_policy=fallback_policy,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, "status": "fail", **classify_session_error(exc)}


def inv_export_assembly_bom(
    output_path: str,
    include_excluded: bool = False,
    view_type: str = "structured",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Export a reviewed UTF-8-SIG assembly BOM CSV strictly inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        asm_doc, _comp_def = get_active_assembly_document(app)
        return export_assembly_bom_csv(
            asm_doc,
            output_path,
            include_excluded=include_excluded,
            view_type=view_type,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "success": False, "status": "fail", **classify_session_error(exc)}


def inv_build_release_package(
    output_dir: str,
    export_step: bool = True,
    step_protocol: str = "AP214",
    export_pdf: bool = True,
    export_dxf: bool = False,
    export_dwg: bool = False,
    export_sheet_metal_flat_dxf: bool = True,
    include_pack_and_go: bool = True,
    include_drawings: bool = True,
    include_libraries: bool = True,
    include_suppressed: bool = False,
    flatten: bool = False,
    create_zip: bool = False,
    export_bom_csv: bool = True,
    overwrite: bool = False,
    fallback_policy: str = "stage_dependencies",
) -> dict[str, Any]:
    """Build a full manufacturing release package (Pack & Go, neutrals, BOM, delivery_manifest.json)."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        if doc is None:
            raise RuntimeError("No active Autodesk Inventor document is open for release packaging.")
        return build_release_package(
            app,
            doc,
            output_dir,
            export_step_file=export_step,
            step_protocol=step_protocol,
            export_pdf_file=export_pdf,
            export_dxf_file=export_dxf,
            export_dwg_file=export_dwg,
            export_sheet_metal_flat_dxf=export_sheet_metal_flat_dxf,
            include_pack_and_go=include_pack_and_go,
            include_drawings=include_drawings,
            include_libraries=include_libraries,
            include_suppressed=include_suppressed,
            flatten=flatten,
            create_zip=create_zip,
            export_bom_csv=export_bom_csv,
            overwrite=overwrite,
            fallback_policy=fallback_policy,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_replace_bom_view(
    source_view_name: str = "Structured",
    target_view_name: str | None = None,
    target_view_type: str = "parts_only",
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Version-gated (Major >= 31) BOMView replacement; returns clean capability_gap on Major 25."""
    try:
        app = connect_inventor(allow_launch=False)
        return replace_bom_view(
            app,
            None,
            source_view_name=source_view_name,
            target_view_name=target_view_name,
            target_view_type=target_view_type,
            options=options,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_plan_file_rename(
    folder: str | None = None,
    root_assembly: str | None = None,
    entries: list[dict[str, Any]] | None = None,
    template: str | None = None,
    prefix: str = "",
    suffix: str = "",
    mapping: dict[str, str] | None = None,
    output_dir: str | None = None,
    include_drawings: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Read-only rename/copy preview supporting {Property} templates, prefix/suffix, and assembly trees."""
    try:
        if root_assembly and str(root_assembly).strip():
            app = connect_inventor(allow_launch=False)
            return build_assembly_rename_plan(
                app,
                root_assembly,
                output_dir=output_dir,
                prefix=prefix,
                suffix=suffix,
                mapping=mapping,
                template=template,
                include_drawings=include_drawings,
                overwrite=overwrite,
            )

        if entries is not None:
            resolved_entries = entries
        elif folder and str(folder).strip():
            props = template_fields(template) if template else []
            app = connect_inventor(allow_launch=False) if props else None
            resolved_entries = collect_property_entries(app, folder, props)
        else:
            raise ValueError("Provide either root_assembly, folder, or entries for inv_plan_file_rename.")

        plans = plan_renames(
            resolved_entries,
            template=template,
            prefix=prefix,
            suffix=suffix,
            mapping=mapping,
            output_dir=output_dir,
            overwrite=overwrite,
        )
        blocked = [p for p in plans if p.get("status") == "blocked"]
        return {
            "ok": not blocked,
            "dry_run": True,
            "status": "planned" if not blocked else "blocked",
            "count": len(plans),
            "blocked_count": len(blocked),
            "plans": plans,
            "review_required": True,
        }
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_rename_copy_parts(
    plans: list[dict[str, Any]],
    output_dir: str,
    dry_run: bool = False,
    sync_part_number: bool = False,
    verify_geometry: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Copy and rename .ipt parts inside CAD-Workspace\\Inventor with SHA-256 & geometry verification."""
    ws_root = default_workspace_root()
    try:
        app = None if dry_run else (connect_inventor(allow_launch=False) if (verify_geometry or sync_part_number) else None)
        return rename_copy_parts(
            app,
            plans,
            output_dir,
            dry_run=dry_run,
            sync_part_number=sync_part_number,
            verify_geometry=verify_geometry,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_rename_copy_assembly(
    root_assembly: str,
    plans: list[dict[str, Any]],
    output_dir: str,
    dry_run: bool = False,
    sync_part_number: bool = False,
    include_drawings: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Reference-safe assembly tree clone/rename (.iam + child .ipt/.iam + .idw) inside CAD-Workspace\\Inventor."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return rename_copy_assembly(
            app,
            root_assembly,
            plans,
            output_dir,
            dry_run=dry_run,
            sync_part_number=sync_part_number,
            include_drawings=include_drawings,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_weldment(
    convert_active: bool = False,
    template_path: str | None = None,
    weld_bead_material: str | None = None,
    create_visible: bool = True,
) -> dict[str, Any]:
    """Create a new Metric Weldment .iam or convert the active assembly via Weldment SubType GUID."""
    try:
        app = connect_inventor(allow_launch=False)
        _doc, meta = create_weldment_assembly(
            app,
            template_path=template_path,
            convert_active=convert_active,
            weld_bead_material=weld_bead_material,
            create_visible=create_visible,
        )
        return meta
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_add_structural_member(
    profile_type: str,
    dimensions_mm: dict[str, Any],
    segments_mm: list[dict[str, Any]],
    miter_start_deg: float = 0.0,
    miter_end_deg: float = 0.0,
    trim_type: str = "miter",
    material_name: str | None = None,
    member_name: str | None = None,
    output_dir: str | None = None,
    place_in_assembly: bool = True,
) -> dict[str, Any]:
    """Generate parametric structural frame members (tube/pipe/angle/channel/I-beam) along 3D segments (mm -> cm)."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return create_structural_member(
            app,
            None,
            profile_type=profile_type,
            dimensions_mm=dimensions_mm,
            segments_mm=segments_mm,
            miter_start_deg=miter_start_deg,
            miter_end_deg=miter_end_deg,
            trim_type=trim_type,
            material_name=material_name,
            member_name=member_name,
            output_dir=output_dir,
            place_in_assembly=place_in_assembly,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_extract_cut_list(
    group_identical: bool = True,
    csv_output_path: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Extract grouped weldment cut-list (profile, length mm, miters, material, qty, mass) with optional CSV."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        if doc is None:
            raise RuntimeError("No active Autodesk Inventor document is open for cut-list extraction.")
        result = extract_cut_list(doc, group_identical=group_identical)
        if result.get("ok") and csv_output_path and str(csv_output_path).strip():
            result["csv_export"] = export_cut_list_csv(
                result,
                csv_output_path.strip(),
                overwrite=overwrite,
                workspace_root=ws_root,
            )
        return result
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_inspect_weldment() -> dict[str, Any]:
    """Read-only weldment audit inspecting Welds (WeldBeads/CosmeticWelds), Preparations, Machining, and cut-list."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        if doc is None:
            raise RuntimeError("No active Autodesk Inventor document is open for weldment inspection.")
        return inspect_weldment(doc)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_get_gdt_style_options(
    fcf_style_name: str | None = None,
) -> dict[str, Any]:
    """Read-only inspection of document-level GD&T & drafting style options on the active DrawingDocument."""
    try:
        app = connect_inventor(allow_launch=False)
        return get_gdt_style_options(app, None, fcf_style_name=fcf_style_name)
    except Exception as exc:
        return {"ok": False, "status": "blocked", **classify_session_error(exc)}


def inv_configure_gdt_style_options(
    standard_style_name: str | None = None,
    first_angle_projection: bool | None = None,
    decimal_marker: str | None = None,
    fcf_style_name: str | None = None,
    copy_fcf_style_as: str | None = None,
    text_style_name: str | None = None,
    text_height_mm: float | None = None,
    text_font: str | None = None,
    leader_style_name: str | None = None,
    arrowhead_type: str | None = None,
    arrowhead_size_mm: float | None = None,
    fcf_size_mm: float | None = None,
    merge_symbol: bool | None = None,
    merge_tolerance: bool | None = None,
    merge_datum: bool | None = None,
    align_cells_vertically: bool | None = None,
    attach_leader_to_corner: bool | None = None,
) -> dict[str, Any]:
    """Update document-level GD&T & drafting style options on the active DrawingDocument (mm -> cm)."""
    try:
        app = connect_inventor(allow_launch=False)
        return configure_gdt_style_options(
            app,
            None,
            standard_style_name=standard_style_name,
            first_angle_projection=first_angle_projection,
            decimal_marker=decimal_marker,
            fcf_style_name=fcf_style_name,
            copy_fcf_style_as=copy_fcf_style_as,
            text_style_name=text_style_name,
            text_height_mm=text_height_mm,
            text_font=text_font,
            leader_style_name=leader_style_name,
            arrowhead_type=arrowhead_type,
            arrowhead_size_mm=arrowhead_size_mm,
            fcf_size_mm=fcf_size_mm,
            merge_symbol=merge_symbol,
            merge_tolerance=merge_tolerance,
            merge_datum=merge_datum,
            align_cells_vertically=align_cells_vertically,
            attach_leader_to_corner=attach_leader_to_corner,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_copy_gdt_annotations(
    source_sheet_name: str | None = None,
    target_sheet_name: str | None = None,
    include_fcfs: bool = True,
    include_datums: bool = True,
    include_surface_textures: bool = True,
    include_leader_notes: bool = False,
    offset_mm: list[float] | None = None,
    scale_factor: float = 1.0,
    output_copy_path: str | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy/transfer GD&T annotations between drawing sheets or into an isolated .idw copy."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        off = tuple(offset_mm[:2]) if offset_mm and len(offset_mm) >= 2 else (0.0, 0.0)
        return copy_gdt_annotations(
            app,
            None,
            None,
            source_sheet_name=source_sheet_name,
            target_sheet_name=target_sheet_name,
            include_fcfs=include_fcfs,
            include_datums=include_datums,
            include_surface_textures=include_surface_textures,
            include_leader_notes=include_leader_notes,
            offset_mm=off,
            scale_factor=scale_factor,
            output_copy_path=output_copy_path,
            overwrite=overwrite,
            dry_run=dry_run,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


# ---------------------------------------------------------------------------
# Phase 3B-2 Tool Implementations (Standard Parts, Mesh Reference & Motion)
# ---------------------------------------------------------------------------


def inv_calculate_standard_part(
    part_type: str,
    parameters: dict[str, Any],
    mate_teeth: int | None = None,
    mate_profile_shift: float = 0.0,
) -> dict[str, Any]:
    """Pure-function parametric geometry and STV calculation for spur_gear, helical_spring, or roller_sprocket."""
    try:
        kind = str(part_type or "").strip().lower()
        params = dict(parameters or {})
        if kind in {"spur_gear", "gear"}:
            spec = SpurGearSpec(
                module_mm=params["module_mm"],
                teeth=params["teeth"],
                face_width_mm=params.get("face_width_mm", params["module_mm"] * 10.0),
                pressure_angle_deg=params.get("pressure_angle_deg", 20.0),
                bore_diameter_mm=params.get("bore_diameter_mm", 0.0),
                profile_shift_coeff=params.get("profile_shift_coeff", 0.0),
                addendum_coeff=params.get("addendum_coeff", 1.0),
                dedendum_coeff=params.get("dedendum_coeff", 1.25),
                hub_diameter_mm=params.get("hub_diameter_mm", 0.0),
                hub_length_mm=params.get("hub_length_mm", 0.0),
                keyway=bool(params.get("keyway", False)),
                keyway_width_mm=params.get("keyway_width_mm"),
                keyway_depth_mm=params.get("keyway_depth_mm"),
                involute_segments=params.get("involute_segments", 12),
                tip_arc_segments=params.get("tip_arc_segments", 4),
                root_arc_segments=params.get("root_arc_segments", 5),
                build_strategy=params.get("build_strategy", "circular_pattern"),
            )
            geom = calculate_external_spur_gear(spec)
            out = {"ok": True, "part_type": "spur_gear", **geom.evidence()}
            if mate_teeth is not None:
                out["center_distance"] = calculate_gear_center_distance(
                    spec.module_mm,
                    spec.teeth,
                    int(mate_teeth),
                    profile_shift_1=spec.profile_shift_coeff,
                    profile_shift_2=float(mate_profile_shift),
                    pressure_angle_deg=spec.pressure_angle_deg,
                )
            return out
        if kind in {"helical_spring", "spring"}:
            spec = HelicalSpringSpec(
                wire_diameter_mm=params["wire_diameter_mm"],
                mean_diameter_mm=params.get("mean_diameter_mm"),
                outer_diameter_mm=params.get("outer_diameter_mm"),
                free_length_mm=params.get("free_length_mm"),
                helix_height_mm=params.get("helix_height_mm"),
                total_coils=params.get("total_coils"),
                turns=params.get("turns"),
                end_type=params.get("end_type", "open"),
                spring_type=params.get("spring_type", "compression"),
                clockwise=bool(params.get("clockwise", False)),
                coil_mode=params.get("coil_mode", "revolution_and_height"),
                shear_modulus_mpa=params.get("shear_modulus_mpa"),
                flat_transition_angle_deg=params.get("flat_transition_angle_deg", 90.0),
                flat_end_angle_deg=params.get("flat_end_angle_deg", 270.0),
                samples_per_coil=params.get("samples_per_coil", 36),
            )
            geom = calculate_helical_spring(spec)
            return {"ok": True, "part_type": "helical_spring", **geom.evidence()}
        if kind in {"roller_sprocket", "sprocket"}:
            spec = SprocketSpec(
                chain_pitch_mm=params["chain_pitch_mm"],
                roller_diameter_mm=params["roller_diameter_mm"],
                teeth=params["teeth"],
                thickness_mm=params.get("thickness_mm", params["chain_pitch_mm"] * 0.5),
                bore_diameter_mm=params.get("bore_diameter_mm", 0.0),
                hub_diameter_mm=params.get("hub_diameter_mm", 0.0),
                hub_length_mm=params.get("hub_length_mm", 0.0),
                keyway=bool(params.get("keyway", False)),
                keyway_width_mm=params.get("keyway_width_mm"),
                keyway_depth_mm=params.get("keyway_depth_mm"),
                seat_samples=params.get("seat_samples", 8),
                build_strategy=params.get("build_strategy", "circular_pattern"),
            )
            geom = calculate_roller_sprocket(spec)
            return {"ok": True, "part_type": "roller_sprocket", **geom.evidence()}
        raise ValueError(
            f"Unsupported part_type '{part_type}'. Expected 'spur_gear', 'helical_spring', or 'roller_sprocket'."
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", "error": str(exc)}


def inv_create_spur_gear(
    module_mm: float,
    teeth: int,
    face_width_mm: float,
    pressure_angle_deg: float = 20.0,
    bore_diameter_mm: float = 0.0,
    profile_shift_coeff: float = 0.0,
    addendum_coeff: float = 1.0,
    dedendum_coeff: float = 1.25,
    hub_diameter_mm: float = 0.0,
    hub_length_mm: float = 0.0,
    keyway: bool = False,
    keyway_width_mm: float | None = None,
    keyway_depth_mm: float | None = None,
    involute_segments: int = 12,
    tip_arc_segments: int = 4,
    root_arc_segments: int = 5,
    build_strategy: str = "circular_pattern",
    plane_name: str = "XY Plane",
    create_new_part: bool = False,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a headless native Inventor involute spur gear (.ipt) with optional hub/bore/keyway."""
    ws_root = default_workspace_root()
    try:
        spec = SpurGearSpec(
            module_mm=module_mm,
            teeth=teeth,
            face_width_mm=face_width_mm,
            pressure_angle_deg=pressure_angle_deg,
            bore_diameter_mm=bore_diameter_mm,
            profile_shift_coeff=profile_shift_coeff,
            addendum_coeff=addendum_coeff,
            dedendum_coeff=dedendum_coeff,
            hub_diameter_mm=hub_diameter_mm,
            hub_length_mm=hub_length_mm,
            keyway=keyway,
            keyway_width_mm=keyway_width_mm,
            keyway_depth_mm=keyway_depth_mm,
            involute_segments=involute_segments,
            tip_arc_segments=tip_arc_segments,
            root_arc_segments=root_arc_segments,
            build_strategy=build_strategy,
        )
        if dry_run:
            return create_spur_gear(None, spec, plane_name=plane_name, dry_run=True, workspace_root=ws_root)
        app = connect_inventor(allow_launch=False)
        return create_spur_gear(
            app,
            spec,
            plane_name=plane_name,
            create_new_part=create_new_part,
            output_path=output_path,
            dry_run=False,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_helical_spring(
    wire_diameter_mm: float,
    mean_diameter_mm: float | None = None,
    outer_diameter_mm: float | None = None,
    free_length_mm: float | None = None,
    helix_height_mm: float | None = None,
    total_coils: float | None = None,
    turns: float | None = None,
    end_type: str = "open",
    spring_type: str = "compression",
    clockwise: bool = False,
    coil_mode: str = "revolution_and_height",
    shear_modulus_mpa: float | None = None,
    flat_transition_angle_deg: float = 90.0,
    flat_end_angle_deg: float = 270.0,
    plane_name: str = "XZ Plane",
    create_new_part: bool = False,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a headless native Inventor helical spring (.ipt) via CoilFeatures."""
    ws_root = default_workspace_root()
    try:
        spec = HelicalSpringSpec(
            wire_diameter_mm=wire_diameter_mm,
            mean_diameter_mm=mean_diameter_mm,
            outer_diameter_mm=outer_diameter_mm,
            free_length_mm=free_length_mm,
            helix_height_mm=helix_height_mm,
            total_coils=total_coils,
            turns=turns,
            end_type=end_type,
            spring_type=spring_type,
            clockwise=clockwise,
            coil_mode=coil_mode,
            shear_modulus_mpa=shear_modulus_mpa,
            flat_transition_angle_deg=flat_transition_angle_deg,
            flat_end_angle_deg=flat_end_angle_deg,
        )
        if dry_run:
            return create_helical_spring(None, spec, plane_name=plane_name, dry_run=True, workspace_root=ws_root)
        app = connect_inventor(allow_launch=False)
        return create_helical_spring(
            app,
            spec,
            plane_name=plane_name,
            create_new_part=create_new_part,
            output_path=output_path,
            dry_run=False,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_create_roller_sprocket(
    chain_pitch_mm: float,
    roller_diameter_mm: float,
    teeth: int,
    thickness_mm: float,
    bore_diameter_mm: float = 0.0,
    hub_diameter_mm: float = 0.0,
    hub_length_mm: float = 0.0,
    keyway: bool = False,
    keyway_width_mm: float | None = None,
    keyway_depth_mm: float | None = None,
    seat_samples: int = 8,
    build_strategy: str = "circular_pattern",
    plane_name: str = "XY Plane",
    create_new_part: bool = False,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a headless native Inventor roller chain sprocket (.ipt) with optional hub/bore/keyway."""
    ws_root = default_workspace_root()
    try:
        spec = SprocketSpec(
            chain_pitch_mm=chain_pitch_mm,
            roller_diameter_mm=roller_diameter_mm,
            teeth=teeth,
            thickness_mm=thickness_mm,
            bore_diameter_mm=bore_diameter_mm,
            hub_diameter_mm=hub_diameter_mm,
            hub_length_mm=hub_length_mm,
            keyway=keyway,
            keyway_width_mm=keyway_width_mm,
            keyway_depth_mm=keyway_depth_mm,
            seat_samples=seat_samples,
            build_strategy=build_strategy,
        )
        if dry_run:
            return create_roller_sprocket(None, spec, plane_name=plane_name, dry_run=True, workspace_root=ws_root)
        app = connect_inventor(allow_launch=False)
        return create_roller_sprocket(
            app,
            spec,
            plane_name=plane_name,
            create_new_part=create_new_part,
            output_path=output_path,
            dry_run=False,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_import_mesh_reference(
    mesh_path: str,
    output_ipt: str | None = None,
    units: str = "mm",
    model_type: str = "graphics",
    import_strategy: str = "auto",
    reference_model: bool = False,
    create_reference_datums: bool = False,
    review_dir: str | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Import an external .stl/.obj/.3mf mesh reference into Inventor with inspection and optional .ipt save."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return import_mesh_reference_file(
            mesh_path,
            output_ipt=output_ipt,
            app=app,
            units=units,
            model_type=model_type,
            import_strategy=import_strategy,
            reference_model=reference_model,
            create_reference_datums=create_reference_datums,
            review_dir=review_dir,
            overwrite=overwrite,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_inspect_mesh_reference() -> dict[str, Any]:
    """Read-only inspection of imported meshes, bodies, facet counts, and mm bounding box on the active document."""
    try:
        app = connect_inventor(allow_launch=False)
        doc = getattr(app, "ActiveDocument", None)
        return inspect_mesh_reference_doc(doc)
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_inspect_motion_constraints() -> dict[str, Any]:
    """Read-only inspection of drivable assembly constraints, limits, DriveSettings, and Dynamic Simulation status."""
    try:
        app = connect_inventor(allow_launch=False)
        return inspect_motion_constraints_doc(app)
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_run_kinematic_motion(
    constraint_name: str | None = None,
    parameter_name: str | None = None,
    shaft_component: str | None = None,
    rotor_component: str | None = None,
    start_value: float | None = None,
    end_value: float | None = None,
    step_size: float | None = None,
    step_count: int | None = None,
    units: str = "auto",
    rpm: float | None = None,
    duration_seconds: float | None = None,
    reverse: bool = False,
    tracked_occurrences: list[str] | None = None,
    check_interference: bool = False,
    stop_on_interference: bool = False,
    update_drive_settings: bool = False,
    restore_initial: bool = True,
    capture_keyframes: bool = False,
    keyframe_dir: str | None = None,
    keyframe_every: int = 1,
    view_orientation: str = "iso_top_right",
    image_width: int = 1280,
    image_height: int = 960,
    export_trace_json: str | None = None,
    export_trace_csv: str | None = None,
) -> dict[str, Any]:
    """Execute a deterministic stepped kinematic motion study on the active assembly."""
    ws_root = default_workspace_root()
    try:
        app = connect_inventor(allow_launch=False)
        return run_kinematic_motion_study(
            app,
            constraint_name=constraint_name,
            parameter_name=parameter_name,
            shaft_component=shaft_component,
            rotor_component=rotor_component,
            start_value=start_value,
            end_value=end_value,
            step_size=step_size,
            step_count=step_count,
            units=units,
            rpm=rpm,
            duration_seconds=duration_seconds,
            reverse=reverse,
            tracked_occurrences=tracked_occurrences,
            check_interference=check_interference,
            stop_on_interference=stop_on_interference,
            update_drive_settings=update_drive_settings,
            restore_initial=restore_initial,
            capture_keyframes=capture_keyframes,
            keyframe_dir=keyframe_dir,
            keyframe_every=keyframe_every,
            view_orientation=view_orientation,
            image_width=image_width,
            image_height=image_height,
            export_trace_json=export_trace_json,
            export_trace_csv=export_trace_csv,
            workspace_root=ws_root,
        )
    except Exception as exc:
        return {"ok": False, "status": "fail", **classify_session_error(exc)}


def inv_validate_motion_study(
    study_result: dict[str, Any] | None = None,
    target_name: str | None = None,
    minimum_steps: int = 2,
    require_zero_interference: bool = False,
    require_restored: bool = True,
) -> dict[str, Any]:
    """Validate active assembly motion readiness or a completed kinematic sweep result against delivery gates."""
    try:
        if study_result is not None:
            validation = validate_motion_study_summary(
                study_result,
                target_name=target_name,
                minimum_steps=minimum_steps,
                require_zero_interference=require_zero_interference,
                require_restored=require_restored,
            )
            return {"ok": validation["ok"], "summary": study_result, "validation": validation}
        app = connect_inventor(allow_launch=False)
        return validate_motion_study_doc(
            app,
            target_name=target_name,
            minimum_steps=minimum_steps,
            require_zero_interference=require_zero_interference,
            require_restored=require_restored,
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
                    "view_name": {
                        "type": ["string", "null"],
                        "description": "Optional standard orientation (iso_top_right, iso_top_left, front, top, right, bottom, back, left).",
                    },
                    "fit": {
                        "type": "boolean",
                        "default": True,
                        "description": "Fit active camera before capturing.",
                    },
                    "clear_selection": {
                        "type": "boolean",
                        "default": True,
                        "description": "Clear SelectSet highlights before capturing.",
                    },
                    "display_mode": {
                        "type": ["string", "null"],
                        "description": "Optional DisplayModeEnum preset (shaded, shaded_with_edges, wireframe, realistic).",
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
                    "material_preset": {
                        "type": ["string", "null"],
                        "description": (
                            "Optional company .ipt material preset (e.g. standard, sheet_metal, c45, ct38, "
                            "40cr, 40crmo, 65mn, sus304_tam, sus304_ong, nhom_5052, al5052, nhom_6061, al6061, "
                            "hk_dong, brass, copper). Ignored when template_path is explicitly provided."
                        ),
                    },
                    "create_visible": {
                        "type": "boolean",
                        "default": True,
                        "description": "Open the new document visibly in Inventor.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("new", "document", "part", "ipt", "template", "metric", "mmgs", "material", "preset"),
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

    # Phase 1B-2a Metrology, Document Properties/Parameters & Material/Appearance Tools
    reg.register(
        ToolEntry(
            name="inv_measure_part",
            category="metrology",
            summary="Full part B-Rep metrology: Bounding Box, solid/surface body counts, mass properties, and holes in MMGS.",
            description=(
                "Combines RangeBox bounding box (cm -> mm), MassProperties (kg/g, cm3/mm3, mm2, kg*mm2), "
                "solid/surface body counts, and cylindrical hole/boss B-Rep analysis in one verified readout."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "density_kg_m3": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "accuracy": {
                        "type": "string",
                        "enum": ["low", "medium", "high", "very_high"],
                        "default": "high",
                    },
                    "include_holes": {"type": "boolean", "default": True},
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                },
                "additionalProperties": False,
            },
            keywords=("measure", "metrology", "bbox", "mass", "volume", "holes", "verify", "part"),
            min_major=25,
            effect="read",
            handler=inv_measure_part,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_bounding_box",
            category="metrology",
            summary="Read overall and per-body Bounding Box (mm) and solid/surface body counts.",
            description=(
                "Reads SurfaceBody.RangeBox (and ComponentDefinition.RangeBox for assemblies), "
                "normalizing cm to mm and returning min/max/size_x/y/z/diagonal_mm."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "include_bodies": {"type": "boolean", "default": True},
                    "include_surface_bodies": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("bounding_box", "bbox", "envelope", "size", "rangebox", "bodies", "mm"),
            min_major=25,
            effect="read",
            handler=inv_bounding_box,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_mass_properties",
            category="metrology",
            summary="Read mass (kg/g), volume (cm3/mm3), area (mm2), center of mass (mm), and moments of inertia.",
            description=(
                "Reads ComponentDefinition.MassProperties (converting cm^2 -> mm^2, cm^3 -> mm^3, "
                "kg*cm^2 -> kg*mm^2), checks ActiveMaterial density, and supports non-destructive "
                "density_kg_m3 estimation override."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "density_kg_m3": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "accuracy": {
                        "type": "string",
                        "enum": ["low", "medium", "high", "very_high"],
                        "default": "high",
                    },
                    "include_cosmetic_welds": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("mass", "weight", "volume", "area", "inertia", "center_of_mass", "density", "metrology"),
            min_major=25,
            effect="read",
            handler=inv_mass_properties,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_holes",
            category="metrology",
            summary="Inspect cylindrical B-Rep faces, classify internal holes vs bosses, and validate expected hole positions.",
            description=(
                "Analyzes cylindrical SurfaceBody faces via inv_entity_reference to extract diameter_mm, "
                "radius_mm, axis, center_mm, depth_mm, and internal_hole vs external_boss classification, "
                "with optional expected_holes tolerance checks."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "expected_holes": {
                        "type": ["array", "null"],
                        "description": "Optional list of {id, diameter_mm, position_mm: [x,y,z]} expectations.",
                    },
                    "position_tolerance_mm": {"type": "number", "exclusiveMinimum": 0, "default": 0.1},
                    "diameter_tolerance_mm": {"type": "number", "exclusiveMinimum": 0, "default": 0.05},
                },
                "additionalProperties": False,
            },
            keywords=("holes", "cylinder", "boss", "diameter", "position", "inspect", "metrology", "brep"),
            min_major=25,
            effect="read",
            handler=inv_inspect_holes,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_measure_distance",
            category="metrology",
            summary="Measure point-to-point/entity minimum distance (mm) or vector/entity angle (deg).",
            description=(
                "Uses Inventor MeasureTools.GetMinimumDistance (cm -> mm) and GetAngle (rad -> deg) "
                "with B-Rep face/edge/plane resolution or pure analytical point/vector calculations."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["distance", "angle"], "default": "distance"},
                    "point_a_mm": {"type": ["array", "null"], "items": {"type": "number"}},
                    "point_b_mm": {"type": ["array", "null"], "items": {"type": "number"}},
                    "vector_a": {"type": ["array", "null"], "items": {"type": "number"}},
                    "vector_b": {"type": ["array", "null"], "items": {"type": "number"}},
                    "face_spec_a": {"type": ["object", "null"]},
                    "face_spec_b": {"type": ["object", "null"]},
                    "edge_spec_a": {"type": ["object", "null"]},
                    "edge_spec_b": {"type": ["object", "null"]},
                    "plane_a": {"type": ["string", "null"]},
                    "plane_b": {"type": ["string", "null"]},
                    "inferred_one": {"type": "string", "enum": ["none", "line", "point"], "default": "none"},
                    "inferred_two": {"type": "string", "enum": ["none", "line", "point"], "default": "none"},
                },
                "additionalProperties": False,
            },
            keywords=("distance", "angle", "measure", "measuretools", "clearance", "gap", "metrology"),
            min_major=25,
            effect="read",
            handler=inv_measure_distance,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_interference_check",
            category="metrology",
            summary="Run interference analysis on the active AssemblyDocument (.iam) reporting mm^3 volumes.",
            description=(
                "Executes AssemblyComponentDefinition.AnalyzeInterference over active (unsuppressed) "
                "occurrences, converting interference volumes cm^3 -> mm^3 and centroids cm -> mm. "
                "Always sets manual_review_required=True."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "occurrence_names": {"type": ["array", "null"], "items": {"type": "string"}},
                    "include_volume": {"type": "boolean", "default": True},
                    "include_bounding_boxes": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("interference", "clash", "collision", "assembly", "volume", "metrology"),
            min_major=25,
            effect="read",
            handler=inv_interference_check,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_get_properties",
            category="document_data",
            summary="Read Inventor iProperties across standard sets and User Defined Properties with TCVN summary.",
            description=(
                "Reads a single named iProperty or enumerates Inventor Summary Information, Document "
                "Summary Information, Design Tracking Properties, and Inventor User Defined Properties."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": ["string", "null"]},
                    "property_set": {"type": ["string", "null"]},
                    "property_sets": {"type": ["array", "null"], "items": {"type": "string"}},
                    "include_empty": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("iproperties", "properties", "metadata", "title_block", "tcvn", "part_number"),
            min_major=25,
            effect="read",
            handler=inv_get_properties,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_set_properties",
            category="document_data",
            summary="Write standard, custom, or Vietnam TCVN title-block iProperties with readback verification.",
            description=(
                "Updates standard iProperties (Design Tracking / Summary / Document Summary) and creates "
                "or updates Inventor User Defined Properties (including TCVN GeneralTolerance, "
                "SurfaceRoughness, DrawingNo) inside a transaction with readback verification."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "properties": {"type": ["object", "null"]},
                    "property_set": {"type": ["string", "null"]},
                    "property_type": {
                        "type": "string",
                        "enum": ["auto", "text", "number", "double", "yes_no", "date"],
                        "default": "auto",
                    },
                    "part_number": {"type": ["string", "null"]},
                    "drawing_no": {"type": ["string", "null"]},
                    "title": {"type": ["string", "null"]},
                    "subject": {"type": ["string", "null"]},
                    "description": {"type": ["string", "null"]},
                    "designer": {"type": ["string", "null"]},
                    "author": {"type": ["string", "null"]},
                    "material": {"type": ["string", "null"]},
                    "general_tolerance": {"type": ["string", "null"]},
                    "surface_roughness": {"type": ["string", "null"]},
                    "standard": {"type": ["string", "null"]},
                    "revision_number": {"type": ["string", "null"]},
                    "project": {"type": ["string", "null"]},
                    "company": {"type": ["string", "null"]},
                    "checked_by": {"type": ["string", "null"]},
                    "approved_by": {"type": ["string", "null"]},
                    "save": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("iproperties", "set", "properties", "metadata", "tcvn", "title_block", "custom"),
            min_major=25,
            effect="write",
            handler=inv_set_properties,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_delete_property",
            category="document_data",
            summary="Delete a custom iProperty from Inventor User Defined Properties inside a transaction.",
            description=(
                "Deletes a named property from Inventor User Defined Properties and verifies removal via readback."
            ),
            input_schema={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "property_set": {"type": "string", "default": "Inventor User Defined Properties"},
                },
                "additionalProperties": False,
            },
            keywords=("iproperties", "delete", "remove", "custom", "property"),
            min_major=25,
            effect="destructive",
            handler=inv_delete_property,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_parameters",
            category="document_data",
            summary="List UserParameters, ModelParameters, and ReferenceParameters in MMGS with tolerances.",
            description=(
                "Enumerates ComponentDefinition.Parameters (1-based) returning name, type, expression, "
                "MMGS evaluated value (mm/deg/ul), comment, key/export flags, health status, and tolerance."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parameter_type": {
                        "type": "string",
                        "enum": ["all", "user", "model", "reference"],
                        "default": "all",
                    },
                    "include_tolerance": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("parameters", "equations", "dimensions", "user_parameters", "model_parameters", "tolerance"),
            min_major=25,
            effect="read",
            handler=inv_list_parameters,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_set_parameter",
            category="document_data",
            summary="Create or update a UserParameter/ModelParameter, run Update2(True), and verify readback.",
            description=(
                "Updates an existing parameter or creates a new UserParameter via AddByExpression/AddByValue "
                "(converting mm -> cm and deg -> rad), runs doc.Update2(True), and verifies post-update health."
            ),
            input_schema={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "value": {"description": "Numeric value in specified units (e.g. mm/deg/ul), string, or bool."},
                    "expression": {"type": ["string", "null"]},
                    "units": {"type": "string", "default": "mm"},
                    "create_if_missing": {"type": "boolean", "default": True},
                    "comment": {"type": ["string", "null"]},
                    "is_key": {"type": ["boolean", "null"]},
                    "exposed_as_property": {"type": ["boolean", "null"]},
                    "update": {"type": "boolean", "default": True},
                    "save": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("parameter", "equation", "dimension", "user_parameter", "update", "parametric"),
            min_major=25,
            effect="write",
            handler=inv_set_parameter,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_delete_parameter",
            category="document_data",
            summary="Delete a UserParameter from the active document inside a transaction.",
            description=(
                "Deletes a named UserParameter (safely refusing ModelParameters), updates the document, "
                "and verifies deletion via readback."
            ),
            input_schema={
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "update": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("parameter", "delete", "remove", "user_parameter"),
            min_major=25,
            effect="destructive",
            handler=inv_delete_parameter,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_configurations",
            category="document_data",
            summary="List ModelStates (Major >= 26) or RepresentationsManager views (Major 25 safe fallback).",
            description=(
                "Version-gated variant inspection: lists ModelStates on Inventor 2022+ (Major >= 26) "
                "and safely falls back to RepresentationsManager (Design View / Level of Detail) with a "
                "structured capability_gap notice on Inventor 2021 (Major 25)."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("configurations", "model_states", "representations", "design_view", "lod", "variants"),
            min_major=25,
            effect="read",
            handler=inv_list_configurations,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_manage_configuration",
            category="document_data",
            summary="Create or activate a ModelState (Major >= 26) or DesignView/LevelOfDetail (Major 25).",
            description=(
                "Creates or activates document variants with version gating; returns a structured "
                "capability_gap diagnostic if ModelStates is explicitly requested on Inventor 2021 (Major 25)."
            ),
            input_schema={
                "type": "object",
                "required": ["configuration_name"],
                "properties": {
                    "action": {"type": "string", "enum": ["create", "activate"], "default": "create"},
                    "configuration_name": {"type": "string", "minLength": 1},
                    "scope": {
                        "type": "string",
                        "enum": ["auto", "model_state", "design_view", "level_of_detail"],
                        "default": "auto",
                    },
                    "if_exists": {"type": "string", "enum": ["reuse", "error"], "default": "reuse"},
                    "activate": {"type": "boolean", "default": True},
                    "rebuild": {"type": "boolean", "default": True},
                    "save": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("configuration", "model_state", "design_view", "level_of_detail", "create", "activate"),
            min_major=25,
            effect="write",
            handler=inv_manage_configuration,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_set_material",
            category="appearance",
            summary="Assign an engineering material to the active PartDocument with density readback.",
            description=(
                "Searches document MaterialAssets and Inventor AssetLibraries (exact, case-insensitive, "
                "substring), copies library asset into document if needed, assigns ActiveMaterial, and "
                "reads back density. Returns graceful warning + suggestions when absent (unless strict=True)."
            ),
            input_schema={
                "type": "object",
                "required": ["material_name"],
                "properties": {
                    "material_name": {"type": "string", "minLength": 1},
                    "library_name": {"type": ["string", "null"]},
                    "strict": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("material", "steel", "aluminum", "density", "asset_library", "mass"),
            min_major=25,
            effect="write",
            handler=inv_set_material,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_set_appearance",
            category="appearance",
            summary="Assign a preset appearance or custom RGB color to part, body, faces, feature, or component.",
            description=(
                "Applies a library AppearanceAsset OR creates/updates a custom RGB (0..255 / #RRGGBB / "
                "preset) ColorAssetValue with optional transparency/glossiness and verifies RGB readback."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "color": {"description": "Preset color name, #RRGGBB hex, [R,G,B] 0..255, or [r,g,b] 0..1."},
                    "appearance_name": {"type": ["string", "null"]},
                    "target": {
                        "type": "string",
                        "enum": ["part", "document", "body", "face", "faces", "feature", "component", "occurrence"],
                        "default": "part",
                    },
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "face_spec": {"type": ["object", "null"]},
                    "feature_name": {"type": ["string", "null"]},
                    "component_keyword": {"type": ["string", "null"]},
                    "transparency": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.0},
                    "glossiness": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
                    "reflectivity": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
                    "library_name": {"type": ["string", "null"]},
                    "display_name": {"type": ["string", "null"]},
                    "strict": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("appearance", "color", "rgb", "finish", "paint", "transparency", "face", "body"),
            min_major=25,
            effect="write",
            handler=inv_set_appearance,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_get_appearance",
            category="appearance",
            summary="Inspect active material/appearance RGB or list available Inventor AssetLibraries.",
            description=(
                "Reads appearance name, source type, RGB (0..255 and 0..1), hex, opacity, glossiness, "
                "and active material density, or enumerates app.AssetLibraries when list_libraries=True."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "enum": ["part", "document", "body", "face", "faces", "feature", "component", "occurrence"],
                        "default": "part",
                    },
                    "body_index": {"type": ["integer", "null"], "minimum": 1},
                    "face_spec": {"type": ["object", "null"]},
                    "feature_name": {"type": ["string", "null"]},
                    "component_keyword": {"type": ["string", "null"]},
                    "include_material": {"type": "boolean", "default": True},
                    "list_libraries": {"type": "boolean", "default": False},
                    "filter_keyword": {"type": ["string", "null"]},
                    "limit_per_library": {"type": "integer", "minimum": 1, "default": 100},
                },
                "additionalProperties": False,
            },
            keywords=("appearance", "material", "rgb", "color", "libraries", "asset_library", "inspect"),
            min_major=25,
            effect="read",
            handler=inv_get_appearance,
        )
    )

    # Phase 1B-2b Export, Visual Review, Spec-Driven Builder & Artifact Reader Tools
    reg.register(
        ToolEntry(
            name="inv_save_document",
            category="export",
            summary="Save the active Inventor document (or Save As) strictly inside CAD-Workspace\\Inventor.",
            description=(
                "Saves the active .ipt/.iam/.idw/.dwg document inside silent_operation with workspace "
                "boundary enforcement, non-empty file verification, and SHA-256 checksum."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": ["string", "null"],
                        "description": "Optional Save As path (.ipt/.iam/.idw/.dwg) inside CAD-Workspace\\Inventor.",
                    },
                    "save_copy_as": {"type": "boolean", "default": False},
                    "save_dependents": {"type": "boolean", "default": False},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("save", "save_as", "ipt", "iam", "idw", "document", "sha256"),
            min_major=25,
            effect="write",
            handler=inv_save_document,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_model",
            category="export",
            summary="Export the active Inventor document to one or multiple CAD formats inside CAD-Workspace\\Inventor.",
            description=(
                "Unified export dispatcher supporting .ipt, .step/.stp (AP214/AP203/AP242), .stl (mm, binary/ASCII), "
                ".igs/.iges, .sat, .obj, .x_t/.x_b, .pdf, .dxf, .dwg, and .jt via verified Translator Add-in CLSIDs "
                "with SHA-256 verification and structured capability_gap diagnostics when a translator is absent."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "output_path": {"type": ["string", "null"]},
                    "formats": {"type": ["array", "null"], "items": {"type": "string"}},
                    "output_dir": {"type": ["string", "null"]},
                    "basename": {"type": ["string", "null"]},
                    "step_protocol": {"type": "string", "enum": ["AP203", "AP214", "AP242"], "default": "AP214"},
                    "step_author": {"type": "string", "default": ""},
                    "step_organization": {"type": "string", "default": ""},
                    "step_description": {"type": "string", "default": ""},
                    "stl_units": {"type": "string", "default": "mm"},
                    "stl_resolution": {"type": "string", "enum": ["fine", "high", "medium", "coarse", "low", "custom", "brep"], "default": "fine"},
                    "stl_binary": {"type": "boolean", "default": True},
                    "pdf_all_black": {"type": "boolean", "default": False},
                    "pdf_vector_resolution": {"type": "integer", "minimum": 72, "default": 400},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("export", "step", "stl", "iges", "sat", "obj", "parasolid", "pdf", "dxf", "dwg", "translator"),
            min_major=25,
            effect="write",
            handler=inv_export_model,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_step",
            category="export",
            summary="Export the active Inventor document to STEP (AP214 default) strictly inside CAD-Workspace\\Inventor.",
            description=(
                "Invokes the verified Inventor STEP Translator Add-in ({90AF7F40-0C01-11D5-8E83-0010B541CD80}) "
                "with ApplicationProtocolType=3 (AP214 default), optional Author/Organization/Description metadata, "
                "and SHA-256 artifact verification."
            ),
            input_schema={
                "type": "object",
                "required": ["output_path"],
                "properties": {
                    "output_path": {"type": "string", "minLength": 1},
                    "protocol": {"type": "string", "enum": ["AP203", "AP214", "AP242"], "default": "AP214"},
                    "author": {"type": "string", "default": ""},
                    "organization": {"type": "string", "default": ""},
                    "description": {"type": "string", "default": ""},
                    "include_sketches": {"type": "boolean", "default": False},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("export", "step", "stp", "ap214", "ap203", "ap242", "cad"),
            min_major=25,
            effect="write",
            handler=inv_export_step,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_stl",
            category="export",
            summary="Export the active Inventor document to STL (mm units, binary/ASCII, fine/medium/coarse).",
            description=(
                "Invokes the verified Inventor STL Export Translator Add-in ({533E9A98-FC3B-11D4-8E7E-0010B541CD80}) "
                "with explicit mm units (ExportUnits=5), binary/ASCII mode, resolution control, and SHA-256 verification."
            ),
            input_schema={
                "type": "object",
                "required": ["output_path"],
                "properties": {
                    "output_path": {"type": "string", "minLength": 1},
                    "units": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft", "um"], "default": "mm"},
                    "resolution": {"type": "string", "enum": ["fine", "high", "medium", "coarse", "low", "custom", "brep"], "default": "fine"},
                    "binary": {"type": "boolean", "default": True},
                    "export_file_structure": {"type": "string", "enum": ["one_file", "one_file_per_instance"], "default": "one_file"},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("export", "stl", "mesh", "3d_printing", "binary", "ascii", "mm"),
            min_major=25,
            effect="write",
            handler=inv_export_stl,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_batch_export_files",
            category="export",
            summary="Batch-export multiple Inventor files into multiple formats with collision and overwrite guards.",
            description=(
                "Opens each source Inventor file (preserving already-open user documents), exports all requested "
                "formats strictly inside CAD-Workspace\\Inventor, prevents stem collisions, enforces overwrite=False "
                "by default, and reports SHA-256 + produced_this_run evidence."
            ),
            input_schema={
                "type": "object",
                "required": ["file_paths", "output_dir"],
                "properties": {
                    "file_paths": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "output_dir": {"type": "string", "minLength": 1},
                    "formats": {"type": ["array", "null"], "items": {"type": "string"}},
                    "overwrite": {"type": "boolean", "default": False},
                    "close_documents": {"type": "boolean", "default": True},
                    "step_protocol": {"type": "string", "enum": ["AP203", "AP214", "AP242"], "default": "AP214"},
                    "stl_units": {"type": "string", "default": "mm"},
                    "stl_resolution": {"type": "string", "default": "fine"},
                    "stl_binary": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("batch", "export", "files", "step", "stl", "iges", "bulk"),
            min_major=25,
            effect="destructive",
            handler=inv_batch_export_files,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_capture_review_views",
            category="review",
            summary="Capture a deterministic multi-angle PNG screenshot pack of the active Inventor model.",
            description=(
                "Orients ActiveView.Camera (iso_top_right, front, top, right, iso_top_left, bottom, back), "
                "fits without transition, clears selection highlights, saves PNGs inside CAD-Workspace\\Inventor, "
                "and inspects pixel diversity for blank detection."
            ),
            input_schema={
                "type": "object",
                "required": ["output_dir"],
                "properties": {
                    "output_dir": {"type": "string", "minLength": 1},
                    "basename": {"type": "string", "default": "review"},
                    "views": {"type": ["array", "null"], "items": {"type": "string"}},
                    "width": {"type": "integer", "minimum": 1, "default": 1600},
                    "height": {"type": "integer", "minimum": 1, "default": 1000},
                    "clear_selection": {"type": "boolean", "default": True},
                    "display_mode": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("review", "views", "capture", "png", "multi_angle", "screenshots", "camera"),
            min_major=25,
            effect="write",
            handler=inv_capture_review_views,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_review_model",
            category="review",
            summary="Run full model health, sketch, metrology, iProperty, and multi-angle PNG review with inventor_brep.",
            description=(
                "Executes Update2(True), audits PartFeatures HealthStatus and sick/comatose nodes, inspects "
                "PlanarSketches, measures B-Rep RangeBox/MassProperties/holes, reads iProperties, captures "
                "multi-angle PNGs, and emits *_review_report.json + *_review_summary.md + DFM-ready inventor_brep."
            ),
            input_schema={
                "type": "object",
                "required": ["output_dir"],
                "properties": {
                    "output_dir": {"type": "string", "minLength": 1},
                    "basename": {"type": "string", "default": "review"},
                    "views": {"type": ["array", "null"], "items": {"type": "string"}},
                    "expected_outputs": {"type": ["array", "null"], "items": {"type": "string"}},
                    "width": {"type": "integer", "minimum": 1, "default": 1600},
                    "height": {"type": "integer", "minimum": 1, "default": 1000},
                    "capture_views": {"type": "boolean", "default": True},
                    "density_kg_m3": {"type": ["number", "null"], "exclusiveMinimum": 0},
                },
                "additionalProperties": False,
            },
            keywords=("review", "audit", "health", "report", "png", "inventor_brep", "verification"),
            min_major=25,
            effect="write",
            handler=inv_review_model,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_validate_design_spec",
            category="spec",
            summary="Validate and normalize a parametric design_spec dict or JSON file without touching Inventor.",
            description=(
                "Runs scripts/design_spec.py validation and MMGS unit normalization on a declarative part "
                "specification dict or JSON file path."
            ),
            input_schema={
                "type": "object",
                "required": ["spec"],
                "properties": {
                    "spec": {"description": "Inline design_spec JSON object or path to a spec JSON file."},
                },
                "additionalProperties": False,
            },
            keywords=("spec", "design_spec", "validate", "parametric", "schema", "mm"),
            min_major=25,
            effect="read",
            handler=inv_validate_design_spec,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_build_from_spec",
            category="spec",
            summary="Build an idempotent .ipt part from a design_spec with verification, TCVN metadata, export, and review.",
            description=(
                "Declaratively constructs a Metric .ipt part (base solid, expanded hole patterns, fillets, TCVN "
                "iProperties, material/appearance), compares measured B-Rep geometry against verify tolerances, "
                "and optionally exports .ipt/STEP and runs inv_review. Set dry_run=true for COM-free plan preview."
            ),
            input_schema={
                "type": "object",
                "required": ["spec"],
                "properties": {
                    "spec": {"description": "Inline design_spec dict or path to a design_spec JSON file."},
                    "template_path": {"type": ["string", "null"]},
                    "apply_fillets": {"type": "boolean", "default": True},
                    "verify_geometry": {"type": "boolean", "default": True},
                    "apply_metadata": {"type": "boolean", "default": True},
                    "apply_material": {"type": "boolean", "default": True},
                    "output_path": {"type": ["string", "null"]},
                    "export_formats": {"type": ["array", "null"], "items": {"type": "string"}},
                    "export_step": {"type": "boolean", "default": False},
                    "run_visual_review": {"type": "boolean", "default": False},
                    "review_output_dir": {"type": ["string", "null"]},
                    "review_views": {"type": ["array", "null"], "items": {"type": "string"}},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("build", "spec", "design_spec", "declarative", "idempotent", "part", "tcvn", "dry_run"),
            min_major=25,
            effect="write",
            handler=inv_build_from_spec,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_sync_browser_names",
            category="documents",
            summary="Synchronize browser DisplayName values from Part Number / Subject or Stock Number / Part Number.",
            description=(
                "Headless port of legacy browser rename utilities. In 'part_subject' mode, formats "
                "'<Part Number> (<Subject>)' across open or active documents. In 'stock_part' mode, "
                "iterates AllReferencedDocuments on an assembly (or active doc), sets "
                "'<Stock Number> - <Part Number>', and optionally triggers Rebuild()."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["part_subject", "stock_part"],
                        "default": "part_subject",
                        "description": "DisplayName sync format mode.",
                    },
                    "rebuild": {
                        "type": "boolean",
                        "default": False,
                        "description": "Call Rebuild() after updating DisplayName values.",
                    },
                    "active_only": {
                        "type": "boolean",
                        "default": False,
                        "description": "Restrict 'part_subject' mode to the active document instead of all open documents.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("browser", "display_name", "sync", "rename", "part_number", "subject", "stock_number", "assembly"),
            min_major=25,
            effect="write",
            handler=inv_sync_browser_names,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_measure_section_properties",
            category="metrology",
            summary="Measure planar face cross-section Area and PrincipalMomentsOfInertia (Ix, Iy, Iz) headlessly.",
            description=(
                "Resolves a single planar face via face_spec, creates a temporary PlanarSketch to evaluate "
                "Profile.RegionProperties Area (cm^2 & mm^2) and PrincipalMomentsOfInertia (cm^4 & mm^4), "
                "always cleans up the temporary sketch/transaction in finally, and optionally writes "
                "Section_Ix and Section_Iy to Inventor User Defined Properties."
            ),
            input_schema={
                "type": "object",
                "required": ["face_spec"],
                "properties": {
                    "face_spec": {
                        "type": "object",
                        "description": "Geometric face filter selecting exactly one planar B-Rep face.",
                    },
                    "write_custom_properties": {
                        "type": "boolean",
                        "default": False,
                        "description": "Write Section_Ix and Section_Iy ('<val:.3f> cm^4') to User Defined Properties after cleanup.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("section", "inertia", "moment", "area", "region", "planar", "face", "ix", "iy", "metrology"),
            min_major=25,
            effect="write",
            handler=inv_measure_section_properties,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_read_artifact",
            category="artifacts",
            summary="Read a bounded SHA-256 verified slice from a published opaque artifact handle.",
            description=(
                "Safely reads a published CAD-Workspace\\Inventor artifact by opaque artifact_id "
                "(inv-<hex>-<index>) verifying SHA-256 integrity on a single read handle."
            ),
            input_schema={
                "type": "object",
                "required": ["artifact_id"],
                "properties": {
                    "artifact_id": {"type": "string", "minLength": 1},
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "max_bytes": {"type": "integer", "minimum": 1, "maximum": 8388608, "default": 65536},
                    "encoding": {"type": "string", "enum": ["auto", "utf-8", "base64"], "default": "auto"},
                },
                "additionalProperties": False,
            },
            keywords=("artifact", "read", "handle", "sha256", "delivery", "report", "png"),
            min_major=25,
            effect="read",
            handler=inv_read_artifact,
        )
    )

    # Phase 2A Automated TCVN 2D Drawing Tools
    reg.register(
        ToolEntry(
            name="inv_validate_drawing_spec",
            category="drawing",
            summary="Validate a TCVN/ISO DrawingSpec against STV v1.1.0 and preview First-Angle layout.",
            description=(
                "Validates a 2D DrawingSpec dict or JSON file against STV Mechanical Standard v1.1.0 "
                "(C01 paper sizes/margins/KTM title block, C02 scale series, A05 TCVN 2263-1:2007-mk general "
                "tolerance, First-Angle projection) and computes non-overlapping view coordinates in mm "
                "without touching Inventor COM."
            ),
            input_schema={
                "type": "object",
                "required": ["spec"],
                "properties": {
                    "spec": {"description": "Inline DrawingSpec JSON object or path to a spec JSON file."},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "spec", "validate", "tcvn", "stv", "first_angle", "layout", "scale"),
            min_major=25,
            effect="read",
            handler=inv_validate_drawing_spec,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_drawing",
            category="drawing",
            summary="Create a TCVN 2D drawing from TTCN-Arial - Inventor 2021.idw with sheet preset and pruning.",
            description=(
                "Creates a new Inventor DrawingDocument using TTCN-Arial - Inventor 2021.idw (ISO.idw fallback "
                "with warning), activates the target preset sheet (BVCT, Ban ve lap, Bang ke, Danh ke, "
                "Ban ve so do nguyen ly), optionally prunes unused template sheets, resizes paper/orientation "
                "preserving KV border and KTM title block, verifies ActiveStandardStyle=='TCVN' and "
                "FirstAngleProjection==True, and optionally lays out standard First-Angle views."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "model_path": {"type": ["string", "null"], "description": "Optional path to source .ipt/.iam (defaults to ActiveDocument)."},
                    "template_path": {"type": ["string", "null"], "description": "Optional explicit .idw template path override."},
                    "sheet_preset": {
                        "type": "string",
                        "default": "BVCT",
                        "description": "Company template sheet preset: BVCT, Ban ve lap, Bang ke, Danh ke, Ban ve so do nguyen ly, or auto.",
                    },
                    "sheet_size": {"type": ["string", "null"], "enum": ["A4", "A3", "A2", "A1", "A0", None]},
                    "orientation": {"type": ["string", "null"], "enum": ["portrait", "landscape", None]},
                    "prune_unused_sheets": {"type": "boolean", "default": True},
                    "auto_name_sheet": {"type": "boolean", "default": True},
                    "create_visible": {"type": "boolean", "default": True},
                    "auto_layout_views": {"type": "boolean", "default": False},
                    "model_size_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "model_up_axis": {"type": "string", "enum": ["Y", "Z"], "default": "Y"},
                    "base_view_orientation": {"type": "string", "default": "front"},
                    "side_view": {"type": "string", "enum": ["left", "right"], "default": "left"},
                    "include_top": {"type": "boolean", "default": True},
                    "include_side": {"type": "boolean", "default": True},
                    "include_isometric": {"type": "boolean", "default": False},
                    "scale": {"description": "Optional scale float or ratio string (e.g. '1:2')."},
                    "view_style": {"type": "string", "default": "hidden_line_removed"},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "create", "idw", "template", "ttcn", "bvct", "ktm", "tcvn", "first_angle"),
            min_major=25,
            effect="write",
            handler=inv_create_drawing,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_drawing_view",
            category="drawing",
            summary="Add a BaseView, ProjectedView, or First-Angle auto-layout standard views to the active drawing.",
            description=(
                "Adds orthographic or isometric views onto the active DrawingDocument converting external mm "
                "coordinates to Inventor internal cm (mm / 10.0) and honoring Inventor Y-up coordinates and "
                "TCVN First-Angle layout with STV C02 standard scale fitting."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "view_kind": {"type": "string", "enum": ["auto_standard", "base", "projected"], "default": "auto_standard"},
                    "model_path": {"type": ["string", "null"]},
                    "parent_view_name": {"type": ["string", "null"]},
                    "position_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "scale": {"description": "Optional scale float or ratio string (e.g. '1:2', '2:1')."},
                    "orientation": {"type": "string", "default": "front"},
                    "model_up_axis": {"type": "string", "enum": ["Y", "Z"], "default": "Y"},
                    "view_style": {"type": "string", "default": "hidden_line_removed"},
                    "show_label": {"type": "boolean", "default": False},
                    "label": {"type": ["string", "null"]},
                    "model_size_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "sheet_preset": {"type": "string", "default": "BVCT"},
                    "side_view": {"type": "string", "enum": ["left", "right"], "default": "left"},
                    "include_top": {"type": "boolean", "default": True},
                    "include_side": {"type": "boolean", "default": True},
                    "include_isometric": {"type": "boolean", "default": False},
                    "allow_extended_scales": {"type": "boolean", "default": False},
                    "gap_mm": {"type": "number", "default": 20.0},
                    "dimension_margin_mm": {"type": "number", "default": 15.0},
                    "auto_name_sheet": {"type": "boolean", "default": True},
                    "allow_existing_views": {"type": "boolean", "default": False},
                    "sheet_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "view", "base", "projected", "isometric", "first_angle", "layout", "scale"),
            min_major=25,
            effect="write",
            handler=inv_add_drawing_view,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_section_view",
            category="drawing",
            summary="Add a SectionDrawingView on the active drawing sheet from a 2-point cutting line in mm.",
            description=(
                "Creates a section cutting-line DrawingSketch on the parent view converting mm coordinates to "
                "Inventor internal cm, calls DrawingViews.AddSectionView, and supports full/partial depth, "
                "direction reversal, and alignment control."
            ),
            input_schema={
                "type": "object",
                "required": ["cut_start_mm", "cut_end_mm", "position_mm"],
                "properties": {
                    "cut_start_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "cut_end_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "position_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "parent_view_name": {"type": ["string", "null"]},
                    "label": {"type": "string", "default": "A"},
                    "scale": {"description": "Optional section scale float or ratio string."},
                    "view_style": {"type": "string", "default": "from_base"},
                    "show_label": {"type": "boolean", "default": True},
                    "full_depth": {"type": "boolean", "default": True},
                    "section_depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "reverse_direction": {"type": "boolean", "default": False},
                    "aligned": {"type": "boolean", "default": True},
                    "sheet_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "section", "cut", "view", "hatch", "tcvn"),
            min_major=25,
            effect="write",
            handler=inv_add_section_view,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_detail_view",
            category="drawing",
            summary="Add a circular or rectangular DetailDrawingView magnified from a parent view (mm -> cm).",
            description=(
                "Calls DrawingViews.AddDetailView with circular or rectangular fence geometry converted from "
                "mm to Inventor internal cm (mm / 10.0), scale magnification, and view label."
            ),
            input_schema={
                "type": "object",
                "required": ["fence_center_mm", "position_mm"],
                "properties": {
                    "fence_center_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "position_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "fence_radius_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "parent_view_name": {"type": ["string", "null"]},
                    "label": {"type": "string", "default": "B"},
                    "scale": {"default": 2.0, "description": "Magnification scale float or ratio string (e.g. '2:1', '5:1')."},
                    "view_style": {"type": "string", "default": "from_base"},
                    "circular_fence": {"type": "boolean", "default": True},
                    "fence_corner_two_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "show_label": {"type": "boolean", "default": True},
                    "display_full_boundary": {"type": "boolean", "default": True},
                    "display_connection_line": {"type": "boolean", "default": True},
                    "sheet_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "detail", "magnify", "enlarged", "fence", "view"),
            min_major=25,
            effect="write",
            handler=inv_add_detail_view,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_drawing_annotations",
            category="drawing",
            summary="Add centermarks, bisector centerlines, retrieved/arranged dimensions, and hole/thread notes.",
            description=(
                "Annotates orthographic views on the active DrawingDocument using Centermarks.Add, "
                "Centerlines.AddBisector (avoiding sheet-point E_FAIL), GeneralDimensions.Retrieve + Arrange, "
                "and HoleThreadNotes.Add with mm -> cm placement."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "add_centermarks": {"type": "boolean", "default": True},
                    "add_centerlines": {"type": "boolean", "default": True},
                    "retrieve_dimensions": {"type": "boolean", "default": True},
                    "arrange_dimensions": {"type": "boolean", "default": True},
                    "add_hole_notes": {"type": "boolean", "default": True},
                    "include_hole_quantity": {"type": "boolean", "default": True},
                    "deduplicate_hole_dimensions": {"type": "boolean", "default": True},
                    "hole_note_offset_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "view_names": {"type": ["array", "null"], "items": {"type": "string"}},
                    "sheet_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "annotations", "centermark", "centerline", "dimensions", "retrieve", "hole", "thread"),
            min_major=25,
            effect="write",
            handler=inv_add_drawing_annotations,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_technical_requirements",
            category="drawing",
            summary="Add Technical Requirements (YCKT) note above the KTM title block using TCVN 2.5 (YCKT).",
            description=(
                "Creates a GeneralNote formatted per STV C08 §4 and A05 "
                "('Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.') "
                "using Arial TextStyle 'TCVN 2.5 (YCKT)' placed cleanly above the title block (mm -> cm). "
                "Rejects disallowed legacy ISO 2768-mK wording."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "lines": {"type": ["array", "null"], "items": {"type": "string"}},
                    "heading": {"type": "string", "default": DEFAULT_YCKT_HEADING},
                    "general_tolerance": {"type": "string", "default": "TCVN 2263-1:2007-mk"},
                    "text_style_name": {"type": "string", "default": DEFAULT_YCKT_TEXT_STYLE},
                    "position_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "box_width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "sheet_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "yckt", "technical_requirements", "note", "iso_2768", "tcvn", "general_notes"),
            min_major=25,
            effect="write",
            handler=inv_add_technical_requirements,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_sync_sheet_names",
            category="drawing",
            summary="Auto-name drawing sheets to <Stock Number>-<Part Number> from Design Tracking Properties.",
            description=(
                "Headless port of RULE INVENTOR TEN SHEET va MA BAN VE.txt: reads Stock Number (PropId 55) "
                "and Part Number (PropId 5) from each sheet's first view model and assigns '<Stock Number>-<Part Number>' "
                "(falling back to '<Part Number>' when Stock Number is empty)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sheet_name": {"type": ["string", "null"], "description": "Optional single sheet name to sync (defaults to all sheets)."},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "sheet", "name", "rename", "stock_number", "part_number", "vba", "tcvn"),
            min_major=25,
            effect="write",
            handler=inv_sync_sheet_names,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_drawing_pdf",
            category="drawing",
            summary="Export the active DrawingDocument to PDF (and optionally save .idw) inside CAD-Workspace\\Inventor.",
            description=(
                "Exports the active .idw DrawingDocument via Inventor PDF Translator Add-in "
                "({0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}) reusing inv_export.export_via_translator and the "
                "verified _set_nvm_option DISPATCH_PROPERTYPUT overwrite fix for All_Color_AS_Black, "
                "Remove_Line_Weights, Vector_Resolution, and Sheet_Range."
            ),
            input_schema={
                "type": "object",
                "required": ["output_path"],
                "properties": {
                    "output_path": {"type": "string", "minLength": 1},
                    "save_idw_path": {"type": ["string", "null"], "description": "Optional .idw save path before PDF export."},
                    "all_color_as_black": {"type": "boolean", "default": False},
                    "remove_line_weights": {"type": "boolean", "default": False},
                    "vector_resolution": {"type": "integer", "minimum": 72, "default": 400},
                    "sheet_range": {"type": "string", "enum": ["all", "current", "range"], "default": "all"},
                    "from_sheet": {"type": "integer", "minimum": 1, "default": 1},
                    "to_sheet": {"type": "integer", "minimum": 1, "default": 1},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "pdf", "export", "idw", "translator", "line_weights", "tcvn"),
            min_major=25,
            effect="write",
            handler=inv_export_drawing_pdf,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_generate_drawing_from_spec",
            category="drawing",
            summary="End-to-end automated TCVN 2D drawing generator (.idw + .pdf) from a declarative DrawingSpec.",
            description=(
                "Validates DrawingSpec against STV v1.1.0, pre-checks model <SUBJECT>/<PART NUMBER>/<MATERIAL>, "
                "creates drawing from TTCN-Arial - Inventor 2021.idw, prunes unused sheets, lays out First-Angle "
                "views + sections + details, adds centermarks/centerlines/dimensions/hole notes/YCKT note, "
                "syncs sheet names, saves .idw, and exports .pdf inside CAD-Workspace\\Inventor. "
                "Set dry_run=true for COM-free plan preview."
            ),
            input_schema={
                "type": "object",
                "required": ["spec"],
                "properties": {
                    "spec": {"description": "Inline DrawingSpec JSON object or path to a spec JSON file."},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "generate", "spec", "tcvn", "stv", "ttcn", "idw", "pdf", "end_to_end", "dry_run"),
            min_major=25,
            effect="write",
            handler=inv_generate_drawing_from_spec,
        )
    )

    # Phase 2B GD&T, Tolerance Extraction, TCVN Drawing Package (MODIFY_BK), and 2D Drawing QA/Review Tools
    reg.register(
        ToolEntry(
            name="inv_add_datum_identifier",
            category="drawing",
            summary="Add an ISO/TCVN Datum Identifier Symbol onto the active drawing sheet (mm -> cm).",
            description=(
                "Creates a Datum Identifier Symbol via Sheet.DatumIdentifierSymbols when available, "
                "falling back cleanly on Inventor 2021 (Major 25) to FeatureControlFrames.Add(DatumIdentifier) "
                "or a framed ISO filled-triangle LeaderNote (kDatum60FilledArrowheadType=71955 per STV B01 §6)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "datum_label": {"type": "string", "default": "A", "description": "1-2 uppercase ISO datum letters (e.g. 'A')."},
                    "target_point_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "leader_points_mm": {
                        "type": ["array", "null"],
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    },
                    "sheet_name": {"type": ["string", "null"]},
                    "view_name": {"type": ["string", "null"]},
                    "arrowhead_type": {"type": "string", "default": "datum_filled"},
                    "attach_to_curve": {"type": "boolean", "default": False},
                    "curve_index": {"type": ["integer", "null"], "minimum": 1},
                    "style_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "datum", "identifier", "symbol", "iso_1101", "b01", "drawing"),
            min_major=25,
            effect="write",
            handler=inv_add_datum_identifier,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_feature_control_frame",
            category="drawing",
            summary="Add a single or composite GD&T Feature Control Frame aligned with STV B01/B02 (mm -> cm).",
            description=(
                "Creates a native FeatureControlFrame via Sheet.FeatureControlFrames supporting perpendicularity, "
                "flatness, parallelism, concentricity/coaxiality, circular/total runout, position, cylindricity, "
                "circularity, profile, material conditions (M/L/S), diameter zones, comma decimals, and optional "
                "STV B02 grade lookup via standards/scripts/geom_tol.py --json."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "geometric_characteristic": {"type": ["string", "null"]},
                    "tolerance_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "datum_refs": {"type": ["array", "null"], "description": "Up to 3 ordered datum references (strings or modifier dicts)."},
                    "material_condition": {"type": ["string", "null"], "enum": ["M", "MMC", "L", "LMC", "S", "RFS", None]},
                    "diameter_zone": {"type": "boolean", "default": False},
                    "spherical_diameter": {"type": "boolean", "default": False},
                    "lower_tolerance_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "projected_zone_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "free_state": {"type": "boolean", "default": False},
                    "leader_points_mm": {
                        "type": ["array", "null"],
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    },
                    "target_point_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "sheet_name": {"type": ["string", "null"]},
                    "view_name": {"type": ["string", "null"]},
                    "all_around": {"type": "boolean", "default": False},
                    "datum_identifier": {"type": "string", "default": ""},
                    "notes": {"type": "string", "default": ""},
                    "rows": {"type": ["array", "null"], "description": "Optional multi-row / composite FCF row specifications."},
                    "style_name": {"type": ["string", "null"]},
                    "attach_to_curve": {"type": "boolean", "default": False},
                    "curve_index": {"type": ["integer", "null"], "minimum": 1},
                    "comma_decimal": {"type": "boolean", "default": True},
                    "use_aigdt_tags": {"type": "boolean", "default": False},
                    "stv_grade": {"type": ["integer", "null"], "minimum": 3, "maximum": 12},
                    "stv_nominal_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "fcf", "feature_control_frame", "perpendicularity", "flatness", "runout", "position", "b01", "b02"),
            min_major=25,
            effect="write",
            handler=inv_add_feature_control_frame,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_surface_texture_symbol",
            category="drawing",
            summary="Add a Surface Texture Symbol (Ra/Rz, comma decimal) per STV B03 (mm -> cm).",
            description=(
                "Creates a native SurfaceTextureSymbol via Sheet.SurfaceTextureSymbols with STV B03 machining "
                "requirement types (basic, material_removal_required, material_removal_prohibited), comma-decimal "
                "Ra/Rz formatting, lay direction, and read-only STV B03 preferred roughness checking."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "ra_um": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "rz_um": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "ra_min_um": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "machining_requirement": {
                        "type": "string",
                        "default": "material_removal_required",
                        "enum": ["basic", "material_removal_required", "material_removal_prohibited"],
                    },
                    "leader_points_mm": {
                        "type": ["array", "null"],
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    },
                    "target_point_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "sheet_name": {"type": ["string", "null"]},
                    "view_name": {"type": ["string", "null"]},
                    "all_around": {"type": "boolean", "default": False},
                    "majority": {"type": "boolean", "default": False},
                    "force_tail": {"type": "boolean", "default": False},
                    "production_method": {"type": "string", "default": ""},
                    "sampling_length": {"type": "string", "default": ""},
                    "lay_direction": {"type": ["string", "null"]},
                    "machining_allowance": {"type": "string", "default": ""},
                    "additional_roughness": {"type": "string", "default": ""},
                    "style_name": {"type": ["string", "null"]},
                    "attach_to_curve": {"type": "boolean", "default": False},
                    "curve_index": {"type": ["integer", "null"], "minimum": 1},
                    "comma_decimal": {"type": "boolean", "default": True},
                    "iso_1302_2002_prefix": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("surface", "texture", "roughness", "ra", "rz", "b03", "gdt", "drawing"),
            min_major=25,
            effect="write",
            handler=inv_add_surface_texture_symbol,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_leader_note",
            category="drawing",
            summary="Add a Leader Note onto the active drawing sheet via LeaderNotes.Add (mm -> cm).",
            description=(
                "Creates a native LeaderNote via Sheet.DrawingNotes.LeaderNotes.Add converting external mm "
                "leader coordinates to Inventor internal cm (mm / 10.0) with optional TCVN TextStyle override."
            ),
            input_schema={
                "type": "object",
                "required": ["text"],
                "properties": {
                    "text": {"type": "string", "minLength": 1},
                    "leader_points_mm": {
                        "type": ["array", "null"],
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    },
                    "target_point_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "sheet_name": {"type": ["string", "null"]},
                    "view_name": {"type": ["string", "null"]},
                    "text_style": {"type": ["string", "null"]},
                    "dimension_style": {"type": ["string", "null"]},
                    "arrowhead_type": {"type": ["string", "null"]},
                    "attach_to_curve": {"type": "boolean", "default": False},
                    "curve_index": {"type": ["integer", "null"], "minimum": 1},
                },
                "additionalProperties": False,
            },
            keywords=("leader", "note", "callout", "annotation", "drawing", "tcvn"),
            min_major=25,
            effect="write",
            handler=inv_add_leader_note,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_apply_gdt_annotations",
            category="drawing",
            summary="Batch-apply datums, FCFs, surface texture symbols, and leader notes onto a drawing.",
            description=(
                "Pre-validates and applies a structured batch of GD&T datums, Feature Control Frames, "
                "Surface Texture Symbols, and Leader Notes onto the active DrawingDocument, returning "
                "per-symbol evidence."
            ),
            input_schema={
                "type": "object",
                "required": ["annotations_spec"],
                "properties": {
                    "annotations_spec": {
                        "description": "Categorized dict ({datums, feature_control_frames, surface_textures, leader_notes}) or typed list.",
                    },
                    "sheet_name": {"type": ["string", "null"]},
                    "strict_datum_check": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "batch", "datum", "fcf", "surface_texture", "leader_note", "drawing"),
            min_major=25,
            effect="write",
            handler=inv_apply_gdt_annotations,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_extract_tolerances",
            category="drawing",
            summary="Extract tolerances, ISO fits, threads, FCFs, and roughness backed by STV scripts.",
            description=(
                "Read-only extractor across 3D parts (Parameters, HoleFeatures, ThreadFeatures, iProperties) "
                "and 2D .idw sheets (DrawingDimensions, HoleThreadNotes, FeatureControlFrames, "
                "SurfaceTextureSymbols). Delegates ISO 286 fit and metric thread lookups to "
                "standards/scripts/*.py --json (-B) and tags [KN] / 'Chưa có' without fabricating values."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sheet_name": {"type": ["string", "null"]},
                    "resolve_stv": {"type": "boolean", "default": True},
                    "csv_output_path": {"type": ["string", "null"], "description": "Optional CSV output path inside CAD-Workspace\\Inventor."},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("tolerance", "extract", "fit", "thread", "gdt", "roughness", "stv", "iso_286", "a09"),
            min_major=25,
            effect="read",
            handler=inv_extract_tolerances,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_format_parts_list_tcvn",
            category="drawing",
            summary="Format an Inventor Parts List to TCVN/company rules (headless MODIFY_BK VBA port).",
            description=(
                "Headless Python port of MODIFY_BK: applies TCVN 3824:1983 column widths (parsed read-only from "
                "STV C09, converted mm -> cm), alignments, TCVN 2.5 text style, KTM BL bottom-up / KTM BK top-down "
                "placement, 3-group suffix classification (00/DON VI LAP, manufactured/CHI TIET, TC/CHI TIET MUA SAN), "
                "top TAI LIEU (<Part Number>.BL + <Subject>) block, and SaveItemOverridesToBOM() with zero UI dialogs."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sheet_name": {"type": ["string", "null"]},
                    "parts_list_index": {"type": "integer", "minimum": 1, "default": 1},
                    "style_config": {"type": ["object", "null"], "description": "Optional column width/alignment/direction/style overrides."},
                    "apply_modify_bk_grouping": {"type": "boolean", "default": True},
                    "reposition": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("parts_list", "bom", "modify_bk", "tcvn", "bang_ke", "ktm_bk", "ktm_bl", "vba", "drawing"),
            min_major=25,
            effect="write",
            handler=inv_format_parts_list_tcvn,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_parts_list",
            category="drawing",
            summary="Place a Parts List on an assembly/BOM drawing sheet (mm -> cm) with optional TCVN formatting.",
            description=(
                "Calls Sheet.PartsLists.Add on the active DrawingDocument converting placement coordinates "
                "mm -> cm and optionally invokes format_parts_list_tcvn (MODIFY_BK port)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "view_name": {"type": ["string", "null"]},
                    "sheet_name": {"type": ["string", "null"]},
                    "position_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "level": {"type": "string", "enum": ["structured", "first_level", "parts_only", "structured_all_levels"], "default": "structured"},
                    "numbering_scheme": {"type": "string", "enum": ["numeric", "lowercase_alpha", "uppercase_alpha"], "default": "numeric"},
                    "number_of_sections": {"type": "integer", "minimum": 1, "default": 1},
                    "wrap_left": {"type": "boolean", "default": True},
                    "format_tcvn": {"type": "boolean", "default": True},
                    "style_config": {"type": ["object", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("parts_list", "bom", "assembly", "drawing", "tcvn", "c09"),
            min_major=25,
            effect="write",
            handler=inv_add_parts_list,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_balloons",
            category="drawing",
            summary="Place aligned TCVN assembly position balloons around a drawing view (mm -> cm).",
            description=(
                "Places aligned position balloons (STV C09 §5) on the active DrawingDocument converting "
                "leader coordinates from mm to Inventor internal cm (mm / 10.0)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "view_name": {"type": ["string", "null"]},
                    "sheet_name": {"type": ["string", "null"]},
                    "balloon_type": {
                        "type": "string",
                        "enum": ["linear", "underline", "none", "circular_one", "circular_two", "hexagon", "rectangle"],
                        "default": "linear",
                    },
                    "placement_side": {"type": "string", "enum": ["right", "left", "top", "bottom"], "default": "right"},
                    "offset_mm": {"type": "number", "default": 15.0},
                    "spacing_mm": {"type": "number", "default": 10.0},
                    "targets": {"type": ["array", "null"], "description": "Optional explicit balloon target/position pairs in mm."},
                    "max_balloons": {"type": "integer", "minimum": 1, "default": 40},
                },
                "additionalProperties": False,
            },
            keywords=("balloon", "item_number", "assembly", "drawing", "tcvn", "c09"),
            min_major=25,
            effect="write",
            handler=inv_add_balloons,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_build_drawing_package",
            category="drawing",
            summary="Build a multi-format TCVN 2D release package (.idw, .pdf, optional .dxf/.dwg, review, manifest).",
            description=(
                "Orchestrates .idw creation/update, MODIFY_BK Parts List formatting, PDF/DXF/DWG export via "
                "inv_export.export_via_translator (_set_nvm_option safe), automated inv_drawing_review STV C10 "
                "gate, and SHA-256 drawing_package_manifest.json strictly inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "required": ["output_dir"],
                "properties": {
                    "output_dir": {"type": "string", "minLength": 1},
                    "spec": {"description": "Optional DrawingSpec dict or JSON file path (omit to package the active DrawingDocument)."},
                    "basename": {"type": ["string", "null"]},
                    "export_pdf": {"type": "boolean", "default": True},
                    "export_dxf": {"type": "boolean", "default": False},
                    "export_dwg": {"type": "boolean", "default": False},
                    "run_review": {"type": "boolean", "default": True},
                    "format_parts_list": {"type": "boolean", "default": True},
                    "parts_list_style_config": {"type": ["object", "null"]},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "package", "release", "pdf", "dxf", "dwg", "manifest", "modify_bk", "review"),
            min_major=25,
            effect="write",
            handler=inv_build_drawing_package,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_review_drawing",
            category="drawing",
            summary="Run automated 2D layout QA, STV C10 pre-release gate, and PDF visual/text audit.",
            description=(
                "Audits .idw layout in mm (view overlaps, KV border margin violations, KTM/KTM BL/KTM BK titleblock "
                "collisions, note/parts-list overlaps), STV C10 rules (First-Angle B1, TCVN standard, C02 scales, "
                "TCVN 2263-1:2007-mk and disallowed ISO 2768-mK block, <SUBJECT>/<PART NUMBER>/<MATERIAL>/<MASS>, comma decimals), "
                "and PyMuPDF PDF visual/text audit (degrading gracefully if fitz is absent)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sheet_name": {"type": ["string", "null"]},
                    "pdf_path": {"type": ["string", "null"]},
                    "structure": {"type": ["object", "null"], "description": "Optional offline normalized mm structure dict (skips COM)."},
                    "spec": {"type": ["object", "null"]},
                    "output_dir": {"type": ["string", "null"], "description": "Optional directory inside CAD-Workspace\\Inventor for *_drawing_review.json."},
                    "report_path": {"type": ["string", "null"]},
                    "basename": {"type": ["string", "null"]},
                    "render_pdf_pngs": {"type": "boolean", "default": False},
                    "dpi": {"type": "integer", "minimum": 72, "default": 150},
                    "allow_extended_scales": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("drawing", "review", "qa", "c10", "stv", "collision", "pdf", "pymupdf", "tcvn", "audit"),
            min_major=25,
            effect="read",
            handler=inv_review_drawing,
        )
    )

    # Phase 3A Assembly & Sheet Metal Parity Tools
    reg.register(
        ToolEntry(
            name="inv_open_document",
            category="assembly",
            summary="Open an existing Autodesk Inventor document (.ipt/.iam/.idw/.dwg) by path.",
            description=(
                "Opens an existing Autodesk Inventor document via Documents.Open inside silent_operation(app). "
                "1:1 parity with solidworks_open_document."
            ),
            input_schema={
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string", "minLength": 1},
                    "open_visible": {"type": "boolean", "default": True},
                    "expect_assembly": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("open", "document", "assembly", "part", "drawing", "iam", "ipt"),
            min_major=25,
            effect="write",
            handler=inv_open_document,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_assembly",
            category="assembly",
            summary="Create a new Metric Autodesk Inventor AssemblyDocument (.iam) confirming MMGS units.",
            description=(
                "Resolves Standard (mm).iam / Standard.iam via resolve_metric_templates(app), opens a new "
                "AssemblyDocument inside silent_operation(app), and confirms MMGS display units."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "template_path": {"type": ["string", "null"]},
                    "create_visible": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("create", "new", "assembly", "iam", "metric", "mmgs"),
            min_major=25,
            effect="write",
            handler=inv_create_assembly,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_component",
            category="assembly",
            summary="Insert a .ipt or .iam component into the active assembly with 4x4 transform (mm/deg -> cm/rad).",
            description=(
                "Inserts an existing part or subassembly into the active AssemblyDocument via "
                "ComponentOccurrences.Add using a 4x4 Matrix converted from external mm/deg to internal cm/rad, "
                "with optional Grounded state and custom occurrence name."
            ),
            input_schema={
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string", "minLength": 1},
                    "x_mm": {"type": "number", "default": 0.0},
                    "y_mm": {"type": "number", "default": 0.0},
                    "z_mm": {"type": "number", "default": 0.0},
                    "rx_deg": {"type": "number", "default": 0.0},
                    "ry_deg": {"type": "number", "default": 0.0},
                    "rz_deg": {"type": "number", "default": 0.0},
                    "grounded": {"type": ["boolean", "null"]},
                    "name": {"type": ["string", "null"]},
                    "fit_view": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("assembly", "component", "occurrence", "insert", "add", "place", "matrix", "transform"),
            min_major=25,
            effect="write",
            handler=inv_add_component,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_components",
            category="assembly",
            summary="Read-only listing of occurrences, transforms (mm), bounding boxes, and tree depth in the active assembly.",
            description=(
                "Traverses ComponentOccurrences strictly 1-based, reporting occurrence name, file path, "
                "grounded/suppressed/visible flags, BOMStructure, translation in mm, bounding box in mm, "
                "and optional assembly mass properties summary."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "top_level_only": {"type": "boolean", "default": True},
                    "include_suppressed": {"type": "boolean", "default": True},
                    "include_mass_summary": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("assembly", "components", "occurrences", "tree", "list", "inspect"),
            min_major=25,
            effect="read",
            handler=inv_list_components,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_manage_component",
            category="assembly",
            summary="Ground/unground, suppress/unsuppress, replace, transform, or delete an assembly occurrence.",
            description=(
                "Performs occurrence lifecycle operations on a matched ComponentOccurrence inside a transaction "
                "with Update2(True) verification. action='delete' classifies as DESTRUCTIVE in policy.py."
            ),
            input_schema={
                "type": "object",
                "required": ["component_keyword", "action"],
                "properties": {
                    "component_keyword": {"type": "string", "minLength": 1},
                    "action": {
                        "type": "string",
                        "enum": ["ground", "unground", "fix", "float", "suppress", "unsuppress", "replace", "transform", "delete"],
                    },
                    "new_part_path": {"type": ["string", "null"]},
                    "replace_all": {"type": "boolean", "default": False},
                    "skip_document_save": {"type": "boolean", "default": True},
                    "x_mm": {"type": "number", "default": 0.0},
                    "y_mm": {"type": "number", "default": 0.0},
                    "z_mm": {"type": "number", "default": 0.0},
                    "rx_deg": {"type": "number", "default": 0.0},
                    "ry_deg": {"type": "number", "default": 0.0},
                    "rz_deg": {"type": "number", "default": 0.0},
                    "ignore_constraints": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("assembly", "component", "ground", "unground", "fix", "float", "suppress", "replace", "delete", "transform"),
            min_major=25,
            effect="write",
            handler=inv_manage_component,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_constraint",
            category="assembly",
            summary="Add a native assembly constraint (mate, flush, insert, concentric, angle, tangent, gear) via proxy geometry.",
            description=(
                "Resolves deterministic WorkPlane/WorkAxis/Face/Cylinder/Edge proxies via CreateGeometryProxy "
                "and adds Mate, Flush, Insert (with optional LockRotation), Concentric, Angle, Tangent, or "
                "RotateRotate (gear) constraints converting external mm -> cm and deg -> rad."
            ),
            input_schema={
                "type": "object",
                "required": ["constraint_type"],
                "properties": {
                    "constraint_type": {
                        "type": "string",
                        "enum": ["mate", "coincident", "distance", "flush", "insert", "concentric", "angle", "tangent", "gear", "rotate_rotate"],
                    },
                    "component_a": {"type": ["string", "null"]},
                    "entity_a": {"description": "Plane/axis string name or structured entity_ref dict ({kind: work_plane|work_axis|face|cylinder|edge, ...})."},
                    "component_b": {"type": ["string", "null"]},
                    "entity_b": {"description": "Plane/axis string name or structured entity_ref dict ({kind: work_plane|work_axis|face|cylinder|edge, ...})."},
                    "offset_mm": {"type": "number", "default": 0.0},
                    "distance_mm": {"type": ["number", "null"]},
                    "angle_deg": {"type": "number", "default": 0.0},
                    "axes_opposed": {"type": "boolean", "default": True},
                    "lock_rotation": {"type": "boolean", "default": False},
                    "inside_tangency": {"type": "boolean", "default": False},
                    "inferred_a": {"type": "string", "default": "none", "enum": ["none", "line", "point"]},
                    "inferred_b": {"type": "string", "default": "none", "enum": ["none", "line", "point"]},
                    "solution_type": {"type": ["string", "null"]},
                    "reference_vector_component": {"type": ["string", "null"]},
                    "reference_vector_entity": {},
                    "radius_a_min_mm": {"type": "number", "default": 0.0, "minimum": 0.0},
                    "radius_a_max_mm": {"type": ["number", "null"], "minimum": 0.0},
                    "radius_b_min_mm": {"type": "number", "default": 0.0, "minimum": 0.0},
                    "radius_b_max_mm": {"type": ["number", "null"], "minimum": 0.0},
                    "ratio": {"type": "number", "default": 1.0},
                    "forward_direction": {"type": "boolean", "default": True},
                    "name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("assembly", "constraint", "mate", "flush", "insert", "concentric", "angle", "tangent", "gear", "proxy"),
            min_major=25,
            effect="write",
            handler=inv_add_constraint,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_constraints",
            category="assembly",
            summary="Read-only inspection of native AssemblyConstraints with health status and MMGS parameter values.",
            description=(
                "Lists all constraints in AssemblyComponentDefinition.Constraints reporting name, constraint type, "
                "health status, suppression, occurrences, and offsets/distances (mm) or angles (deg)."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            keywords=("assembly", "constraints", "mates", "inspect", "health"),
            min_major=25,
            effect="read",
            handler=inv_inspect_constraints,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_extract_assembly_bom",
            category="assembly",
            summary="Extract Structured or Parts-Only BOM from BOM.BOMViews with optional CSV export.",
            description=(
                "Reads AssemblyComponentDefinition.BOM.BOMViews (structured or parts_only), extracting item number, "
                "part number, stock number, subject, description, material, quantity, total quantity, and mass (kg/g). "
                "Optionally writes UTF-8-SIG CSV strictly inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "view_type": {"type": "string", "enum": ["structured", "parts_only", "model_data"], "default": "structured"},
                    "first_level_only": {"type": "boolean", "default": False},
                    "include_mass": {"type": "boolean", "default": True},
                    "csv_output_path": {"type": ["string", "null"]},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("assembly", "bom", "parts_list", "structured", "parts_only", "mass", "csv"),
            min_major=25,
            effect="read",
            handler=inv_extract_assembly_bom,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_sheet_metal",
            category="sheet_metal",
            summary="Create a new Metric Sheet Metal .ipt from Sheet Metal.ipt preset or convert the active part.",
            description=(
                "Resolves Sheet Metal.ipt via resolve_material_part_template('sheet_metal') or converts the active "
                "PartDocument via PartDocument.SubType = '{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}', with optional "
                "initial thickness (mm), bend radius (mm), K-factor, and bend relief configuration."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "convert_active": {"type": "boolean", "default": False},
                    "template_path": {"type": ["string", "null"]},
                    "thickness_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "bend_radius_mm": {"type": ["number", "null"], "minimum": 0},
                    "k_factor": {"type": ["number", "null"], "exclusiveMinimum": 0, "exclusiveMaximum": 1},
                    "bend_relief_shape": {"type": ["string", "null"], "enum": ["straight", "round", "tear", "default", None]},
                    "create_visible": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "create", "convert", "template", "subtype", "ipt"),
            min_major=25,
            effect="write",
            handler=inv_create_sheet_metal,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_configure_sheet_metal_rule",
            category="sheet_metal",
            summary="Configure Sheet Metal style/rule parameters (thickness, bend radius, K-factor, relief) in mm.",
            description=(
                "Updates active SheetMetalStyle / UnfoldMethod / SheetMetalComponentDefinition parameters "
                "converting mm -> cm on Parameter.Value and formatting mm expressions on SheetMetalStyle."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "thickness_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "bend_radius_mm": {"type": ["number", "null"], "minimum": 0},
                    "k_factor": {"type": ["number", "null"], "exclusiveMinimum": 0, "exclusiveMaximum": 1},
                    "bend_relief_shape": {"type": ["string", "null"], "enum": ["straight", "rectangular", "round", "obround", "tear", "default", None]},
                    "bend_relief_width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "bend_relief_depth_mm": {"type": ["number", "null"], "minimum": 0},
                    "minimum_remnant_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "gap_size_mm": {"type": ["number", "null"], "minimum": 0},
                    "corner_relief_shape": {"type": ["string", "null"]},
                    "corner_relief_size_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "style_name": {"type": ["string", "null"]},
                    "copy_to_new_style": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "rule", "style", "thickness", "bend_radius", "k_factor", "relief"),
            min_major=25,
            effect="write",
            handler=inv_configure_sheet_metal_rule,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_sheet_metal_face",
            category="sheet_metal",
            summary="Create a Sheet Metal Base Face (closed profile) or ContourFlange (open polyline) in mm.",
            description=(
                "1:1 parity with sw_sheet_metal.create_base_flange: creates a native FaceFeature from a closed "
                "planar sketch/profile or a ContourFlangeFeature from an open polyline path inside a transaction."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["face", "base_face", "base_flange", "contour_flange", "contour"], "default": "face"},
                    "sketch_name": {"type": ["string", "null"]},
                    "plane": {"type": "string", "default": "XY"},
                    "shape": {"type": "string", "enum": ["rectangle", "circle", "polygon", "slot"], "default": "rectangle"},
                    "width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "height_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "center_x_mm": {"type": "number", "default": 0.0},
                    "center_y_mm": {"type": "number", "default": 0.0},
                    "radius_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "sides": {"type": "integer", "minimum": 3, "default": 6},
                    "points_mm": {"type": ["array", "null"], "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
                    "distance_mm": {"type": "number", "exclusiveMinimum": 0, "default": 50.0},
                    "thickness_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "bend_radius_mm": {"type": ["number", "null"], "minimum": 0},
                    "k_factor": {"type": ["number", "null"], "exclusiveMinimum": 0, "exclusiveMaximum": 1},
                    "direction": {"type": "string", "enum": ["positive", "negative", "symmetric"], "default": "positive"},
                    "edge_spec": {},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "base_face", "base_flange", "contour_flange", "face"),
            min_major=25,
            effect="write",
            handler=inv_add_sheet_metal_face,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_sheet_metal_flange",
            category="sheet_metal",
            summary="Add a Sheet Metal Flange, Hem, CornerSeam, CornerRound, CornerChamfer, or Fold feature.",
            description=(
                "Adds edge-based or bend-line Sheet Metal features (FlangeFeatures, HemFeatures, CornerFeatures, "
                "CornerRoundFeatures, CornerChamferFeatures, FoldFeatures) converting external mm -> cm and deg -> rad."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "feature_kind": {
                        "type": "string",
                        "enum": ["flange", "edge_flange", "hem", "corner_round", "corner_chamfer", "corner_seam", "fold"],
                        "default": "flange",
                    },
                    "edge_spec": {},
                    "distance_mm": {"type": "number", "exclusiveMinimum": 0, "default": 20.0},
                    "angle_deg": {"type": "number", "exclusiveMinimum": 0, "default": 90.0},
                    "bend_position": {"type": "string", "default": "inside_bend_face"},
                    "height_datum": {"type": "string", "default": "outer"},
                    "direction": {"type": "string", "enum": ["positive", "negative", "symmetric"], "default": "positive"},
                    "bend_radius_mm": {"type": ["number", "null"], "minimum": 0},
                    "width_type": {"type": "string", "enum": ["edge", "centered"], "default": "edge"},
                    "width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "auto_miter": {"type": "boolean", "default": True},
                    "hem_type": {"type": "string", "enum": ["single", "double", "teardrop", "rolled"], "default": "single"},
                    "gap_mm": {"type": "number", "minimum": 0, "default": 0.5},
                    "length_mm": {"type": "number", "exclusiveMinimum": 0, "default": 6.0},
                    "radius_mm": {"type": "number", "exclusiveMinimum": 0, "default": 2.0},
                    "on_edge_side": {"type": "boolean", "default": True},
                    "corner_type": {"type": "string", "enum": ["no_overlap", "overlap", "reverse_overlap", "symmetric_gap"], "default": "no_overlap"},
                    "ripped_corner": {"type": "boolean", "default": False},
                    "percent_overlap": {"type": "number", "minimum": 0, "default": 0.0},
                    "sketch_name": {"type": ["string", "null"]},
                    "line_index": {"type": "integer", "minimum": 1, "default": 1},
                    "bend_location": {"type": "string", "enum": ["centerline", "start", "end"], "default": "centerline"},
                    "positive_direction": {"type": "boolean", "default": True},
                    "positive_side": {"type": "boolean", "default": True},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "flange", "edge_flange", "hem", "corner_seam", "corner_round", "corner_chamfer", "fold"),
            min_major=25,
            effect="write",
            handler=inv_add_sheet_metal_flange,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_sheet_metal_cut",
            category="sheet_metal",
            summary="Create a normal Sheet Metal Cut feature across thickness, through-all, distance, or bends.",
            description=(
                "Creates a native CutFeature via SheetMetalFeatures.CutFeatures converting profile and cut depth "
                "from mm -> cm, with optional CutAcrossBends and CutNormalToFlat flags."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sketch_name": {"type": ["string", "null"]},
                    "plane": {"type": "string", "default": "XY"},
                    "face_spec": {"type": ["object", "null"]},
                    "shape": {"type": "string", "enum": ["rectangle", "circle", "polygon", "slot"], "default": "rectangle"},
                    "center_x_mm": {"type": "number", "default": 0.0},
                    "center_y_mm": {"type": "number", "default": 0.0},
                    "width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "height_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "radius_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "slot_end_x_mm": {"type": ["number", "null"]},
                    "slot_end_y_mm": {"type": ["number", "null"]},
                    "sides": {"type": "integer", "minimum": 3, "default": 6},
                    "points_mm": {"type": ["array", "null"]},
                    "extent_type": {"type": "string", "enum": ["thickness", "through_all", "to_next", "distance"], "default": "thickness"},
                    "distance_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "direction": {"type": "string", "enum": ["positive", "negative", "symmetric"], "default": "negative"},
                    "cut_across_bends": {"type": "boolean", "default": False},
                    "cut_normal_to_flat": {"type": "boolean", "default": True},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "cut", "cutout", "punch", "normal_cut", "thickness"),
            min_major=25,
            effect="write",
            handler=inv_add_sheet_metal_cut,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_generate_flat_pattern",
            category="sheet_metal",
            summary="Generate/read Sheet Metal FlatPattern extents & bend table (mm/deg) or run Unfold/Refold.",
            description=(
                "Invokes SheetMetalComponentDefinition.Unfold()/Unfold2() to generate FlatPattern, reading "
                "flat length (mm), flat width (mm), area (mm^2), bend count, and FlatBendResults bend table; "
                "or adds native UnfoldFeature / RefoldFeature on a stationary planar face."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["flat_pattern", "flat", "unfold", "refold"], "default": "flat_pattern"},
                    "base_face_spec": {"type": ["object", "null"]},
                    "exit_flat_pattern_edit": {"type": "boolean", "default": True},
                    "feature_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "flat_pattern", "unfold", "refold", "bend_table", "extents"),
            min_major=25,
            effect="write",
            handler=inv_generate_flat_pattern,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_flat_pattern_dxf",
            category="sheet_metal",
            summary="Export Sheet Metal FlatPattern to DXF via DataIO.WriteDataToFile inside CAD-Workspace\\Inventor.",
            description=(
                "Exports the active Sheet Metal part's FlatPattern via FlatPattern.DataIO.WriteDataToFile with "
                "ACAD version, profile/bend layer names, polyline merge, and spline simplification options, "
                "verifying non-empty output and SHA-256 strictly inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "required": ["output_path"],
                "properties": {
                    "output_path": {"type": "string", "minLength": 1},
                    "acad_version": {"type": "string", "enum": ["2018", "2013", "2010", "2007", "2004", "2000", "R12"], "default": "2018"},
                    "include_bend_lines": {"type": "boolean", "default": True},
                    "include_tangent_lines": {"type": "boolean", "default": True},
                    "include_sketches": {"type": "boolean", "default": False},
                    "merge_profiles_into_polyline": {"type": "boolean", "default": True},
                    "simplify_splines": {"type": "boolean", "default": True},
                    "spline_tolerance_mm": {"type": "number", "exclusiveMinimum": 0, "default": 0.01},
                    "outer_profile_layer": {"type": "string", "default": "IV_OUTER_PROFILE"},
                    "interior_profiles_layer": {"type": "string", "default": "IV_INTERIOR_PROFILES"},
                    "bend_up_layer": {"type": "string", "default": "IV_BEND"},
                    "bend_down_layer": {"type": "string", "default": "IV_BEND_DOWN"},
                    "exit_flat_pattern_edit": {"type": "boolean", "default": True},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("sheet_metal", "flat_pattern", "dxf", "export", "laser", "cnc", "dataio"),
            min_major=25,
            effect="write",
            handler=inv_export_flat_pattern_dxf,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_sheet_metal",
            category="sheet_metal",
            summary="Read-only Sheet Metal audit (subtype, active rule in mm, features, bodies, flat pattern).",
            description=(
                "1:1 parity with sw_sheet_metal.sheet_metal_evidence: inspects DocumentSubType, active rule "
                "(thickness_mm, bend_radius_mm, k_factor, relief), feature tree health, bodies, and flat pattern."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            keywords=("sheet_metal", "inspect", "evidence", "rule", "flat_pattern", "audit"),
            min_major=25,
            effect="read",
            handler=inv_inspect_sheet_metal,
        )
    )

    # Phase 3B-1 Delivery/Pack-and-Go, Reference-Safe File Rename, Weldments & GD&T Parity Tools
    reg.register(
        ToolEntry(
            name="inv_pack_and_go",
            category="delivery",
            summary="Run native Inventor Pack & Go (or deterministic staged fallback) inside CAD-Workspace\\Inventor.",
            description=(
                "1:1 parity with solidworks_pack_and_go: collects full dependency graph (AllReferencedDocuments + "
                "linked .idw/.dwg drawings), executes PackAndGoComponent or deterministic reference-preserving "
                "staged copy fallback, builds completeness audit matrix with SHA-256 checksums, and optional ZIP."
            ),
            input_schema={
                "type": "object",
                "required": ["output_dir"],
                "properties": {
                    "output_dir": {"type": "string", "minLength": 1},
                    "include_drawings": {"type": "boolean", "default": True},
                    "include_libraries": {"type": "boolean", "default": True},
                    "include_suppressed": {"type": "boolean", "default": False},
                    "skip_styles": {"type": "boolean", "default": True},
                    "skip_templates": {"type": "boolean", "default": True},
                    "flatten": {"type": "boolean", "default": False},
                    "create_zip": {"type": "boolean", "default": False},
                    "overwrite": {"type": "boolean", "default": False},
                    "fallback_policy": {"type": "string", "enum": ["stage_dependencies", "blocked"], "default": "stage_dependencies"},
                },
                "additionalProperties": False,
            },
            keywords=("pack_and_go", "delivery", "package", "dependencies", "zip", "archive"),
            min_major=25,
            effect="destructive",
            handler=inv_pack_and_go,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_export_assembly_bom",
            category="delivery",
            summary="Export a reviewed UTF-8-SIG assembly BOM CSV strictly inside CAD-Workspace\\Inventor.",
            description=(
                "1:1 parity with solidworks_export_assembly_bom: extracts active assembly BOM rows via BOM.BOMViews "
                "or occurrences fallback and writes UTF-8-SIG CSV with SHA-256 verification."
            ),
            input_schema={
                "type": "object",
                "required": ["output_path"],
                "properties": {
                    "output_path": {"type": "string", "minLength": 1},
                    "include_excluded": {"type": "boolean", "default": False},
                    "view_type": {"type": "string", "enum": ["structured", "parts_only", "model_data"], "default": "structured"},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("delivery", "bom", "csv", "export", "assembly", "traceability"),
            min_major=25,
            effect="write",
            handler=inv_export_assembly_bom,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_build_release_package",
            category="delivery",
            summary="Build a full release package (Pack & Go, STEP/PDF/DXF/flat-pattern DXF, BOM CSV, manifest, ZIP).",
            description=(
                "Orchestrates Pack & Go, neutral manufacturing exports (STEP AP214/AP242, PDF, DXF/DWG, Sheet Metal "
                "flat-pattern DXFs for sheet metal parts/children), BOM CSV + traceability matrix, SHA-256 "
                "delivery_manifest.json, and optional ZIP archive strictly inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "required": ["output_dir"],
                "properties": {
                    "output_dir": {"type": "string", "minLength": 1},
                    "export_step": {"type": "boolean", "default": True},
                    "step_protocol": {"type": "string", "enum": ["AP203", "AP214", "AP242"], "default": "AP214"},
                    "export_pdf": {"type": "boolean", "default": True},
                    "export_dxf": {"type": "boolean", "default": False},
                    "export_dwg": {"type": "boolean", "default": False},
                    "export_sheet_metal_flat_dxf": {"type": "boolean", "default": True},
                    "include_pack_and_go": {"type": "boolean", "default": True},
                    "include_drawings": {"type": "boolean", "default": True},
                    "include_libraries": {"type": "boolean", "default": True},
                    "include_suppressed": {"type": "boolean", "default": False},
                    "flatten": {"type": "boolean", "default": False},
                    "create_zip": {"type": "boolean", "default": False},
                    "export_bom_csv": {"type": "boolean", "default": True},
                    "overwrite": {"type": "boolean", "default": False},
                    "fallback_policy": {"type": "string", "enum": ["stage_dependencies", "blocked"], "default": "stage_dependencies"},
                },
                "additionalProperties": False,
            },
            keywords=("delivery", "release", "package", "manifest", "step", "pdf", "flat_pattern", "zip", "sha256"),
            min_major=25,
            effect="write",
            handler=inv_build_release_package,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_replace_bom_view",
            category="delivery",
            summary="Version-gated (Major >= 31) BOMView replacement; returns clean capability_gap on Major 25.",
            description=(
                "Replaces an assembly BOM view on Autodesk Inventor 2027 (Major >= 31). On Inventor 2021-2026 "
                "(Major 25-30), performs a clean capability check and returns a structured capability_gap skip notice."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "source_view_name": {"type": "string", "default": "Structured"},
                    "target_view_name": {"type": ["string", "null"]},
                    "target_view_type": {"type": "string", "enum": ["structured", "parts_only", "model_data"], "default": "parts_only"},
                    "options": {"type": ["object", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("delivery", "bom", "replace_bom_view", "major31", "capability_gap"),
            min_major=31,
            effect="write",
            handler=inv_replace_bom_view,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_plan_file_rename",
            category="file_rename",
            summary="Read-only rename/copy preview with {Property} templates, prefix/suffix, mapping, and collision checks.",
            description=(
                "1:1 parity with sw_file_rename: previews old -> new file paths, Windows reserved/illegal name checks, "
                "cross-file collisions, and (for assemblies) topological order & reference update plans without touching disk."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "folder": {"type": ["string", "null"]},
                    "root_assembly": {"type": ["string", "null"]},
                    "entries": {"type": ["array", "null"], "items": {"type": "object"}},
                    "template": {"type": ["string", "null"]},
                    "prefix": {"type": "string", "default": ""},
                    "suffix": {"type": "string", "default": ""},
                    "mapping": {"type": ["object", "null"]},
                    "output_dir": {"type": ["string", "null"]},
                    "include_drawings": {"type": "boolean", "default": True},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("rename", "preview", "dry_run", "file_rename", "collision", "plan", "template"),
            min_major=25,
            effect="read",
            handler=inv_plan_file_rename,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_rename_copy_parts",
            category="file_rename",
            summary="Reference-safe .ipt part rename-copy inside CAD-Workspace\\Inventor with SHA-256 & geometry checks.",
            description=(
                "1:1 parity with sw_rename_copy: validates part rename plan (dry_run=true previews without touching disk), "
                "copies .ipt files preserving source immutability, optionally syncs Part Number iProperty & verifies geometry."
            ),
            input_schema={
                "type": "object",
                "required": ["plans", "output_dir"],
                "properties": {
                    "plans": {"type": "array", "items": {"type": "object"}, "minItems": 1},
                    "output_dir": {"type": "string", "minLength": 1},
                    "dry_run": {"type": "boolean", "default": False},
                    "sync_part_number": {"type": "boolean", "default": False},
                    "verify_geometry": {"type": "boolean", "default": True},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("rename", "copy", "part", "ipt", "clone", "safe_rename", "dry_run"),
            min_major=25,
            effect="write",
            handler=inv_rename_copy_parts,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_rename_copy_assembly",
            category="file_rename",
            summary="Reference-safe assembly tree rename/clone (.iam + .ipt/.iam + .idw) with zero broken links.",
            description=(
                "1:1 parity with sw_assembly_rename: copies assembly tree in topological order (children before parents) "
                "strictly inside CAD-Workspace\\Inventor, updates references via ComponentOccurrence.Replace and "
                "FileDescriptor.ReplaceReference + Update2(True), verifies zero broken links, and optionally syncs Part Number."
            ),
            input_schema={
                "type": "object",
                "required": ["root_assembly", "plans", "output_dir"],
                "properties": {
                    "root_assembly": {"type": "string", "minLength": 1},
                    "plans": {"type": "array", "items": {"type": "object"}, "minItems": 1},
                    "output_dir": {"type": "string", "minLength": 1},
                    "dry_run": {"type": "boolean", "default": False},
                    "sync_part_number": {"type": "boolean", "default": False},
                    "include_drawings": {"type": "boolean", "default": True},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("rename", "copy", "assembly", "iam", "idw", "replace_reference", "clone", "dry_run"),
            min_major=25,
            effect="write",
            handler=inv_rename_copy_assembly,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_weldment",
            category="weldment",
            summary="Create a new Metric Weldment .iam or convert the active assembly via Weldment SubType GUID.",
            description=(
                "Creates a native Autodesk Inventor Weldment Assembly from Weldment (ISO).iam / Weldment.iam metric "
                "template or converts the active .iam via SubType GUID {28EC8354-9024-440F-A8A2-0E0E55D635B0}."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "convert_active": {"type": "boolean", "default": False},
                    "template_path": {"type": ["string", "null"]},
                    "weld_bead_material": {"type": ["string", "null"]},
                    "create_visible": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("weldment", "create", "convert", "assembly", "frame", "subtype"),
            min_major=25,
            effect="write",
            handler=inv_create_weldment,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_add_structural_member",
            category="weldment",
            summary="Generate parametric structural frame members (tube, pipe, angle, channel, I/H-beam) along 3D paths.",
            description=(
                "1:1 parity with sw_weldment.create_structural_member: creates parametric structural sections "
                "(rectangular_tube, square_tube, round_pipe, angle_l, channel_u, i_beam, h_beam) along 3D skeleton "
                "segments converting external mm -> cm, with miter/trim metadata and 4x4 Matrix placement."
            ),
            input_schema={
                "type": "object",
                "required": ["profile_type", "dimensions_mm", "segments_mm"],
                "properties": {
                    "profile_type": {
                        "type": "string",
                        "enum": ["rectangular_tube", "square_tube", "round_pipe", "angle_l", "channel_u", "channel_c", "i_beam", "h_beam"],
                    },
                    "dimensions_mm": {"type": "object"},
                    "segments_mm": {"type": "array", "items": {"type": "object"}, "minItems": 1},
                    "miter_start_deg": {"type": "number", "default": 0.0},
                    "miter_end_deg": {"type": "number", "default": 0.0},
                    "trim_type": {"type": "string", "enum": ["miter", "butt", "notch", "none"], "default": "miter"},
                    "material_name": {"type": ["string", "null"]},
                    "member_name": {"type": ["string", "null"]},
                    "output_dir": {"type": ["string", "null"]},
                    "place_in_assembly": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("weldment", "structural_member", "frame", "tube", "pipe", "angle", "channel", "beam"),
            min_major=25,
            effect="write",
            handler=inv_add_structural_member,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_extract_cut_list",
            category="weldment",
            summary="Extract grouped weldment cut-list (profile, length mm, miters, material, qty, mass) + optional CSV.",
            description=(
                "1:1 parity with sw_weldment cut-list extraction: groups identical structural members by profile, "
                "length (mm), miter angles (deg), and material, optionally writing UTF-8-SIG CSV inside CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "group_identical": {"type": "boolean", "default": True},
                    "csv_output_path": {"type": ["string", "null"]},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("weldment", "cut_list", "bom", "frame", "length", "csv"),
            min_major=25,
            effect="read",
            handler=inv_extract_cut_list,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_weldment",
            category="weldment",
            summary="Read-only weldment audit inspecting Welds (WeldBeads/CosmeticWelds), Preparations, Machining, and cut-list.",
            description=(
                "1:1 parity with sw_weldment.weldment_evidence: inspects WeldmentComponentDefinition subtype, "
                "WeldBeads (lengths cm -> mm), CosmeticWelds (areas cm^2 -> mm^2), Preparations, Machining, and cut-list."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            keywords=("weldment", "inspect", "weld_bead", "preparations", "machining", "evidence", "audit"),
            min_major=25,
            effect="read",
            handler=inv_inspect_weldment,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_get_gdt_style_options",
            category="gdt",
            summary="Read-only inspection of document-level GD&T & drafting style options on the active DrawingDocument.",
            description=(
                "Closes sw_gdt_options parity: inspects DrawingStylesManager ActiveStandardStyle (FirstAngleProjection, "
                "DecimalMarkerType), FeatureControlFrameStyle, TextStyle (height in mm), and LeaderStyle (arrowhead style/size)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "fcf_style_name": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "style", "options", "fcf", "standard", "decimal_marker", "text_height", "arrowhead"),
            min_major=25,
            effect="read",
            handler=inv_get_gdt_style_options,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_configure_gdt_style_options",
            category="gdt",
            summary="Configure document-level GD&T & drafting style options (standard, decimal, text height mm, arrowhead, FCF).",
            description=(
                "Closes sw_gdt_options parity: updates ActiveStandardStyle, FirstAngleProjection, DecimalMarkerType, "
                "FeatureControlFrameStyle, TextStyle (mm -> cm), and LeaderStyle (mm -> cm) inside a transaction with readback."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "standard_style_name": {"type": ["string", "null"]},
                    "first_angle_projection": {"type": ["boolean", "null"]},
                    "decimal_marker": {"type": ["string", "null"], "enum": ["comma", "period", None]},
                    "fcf_style_name": {"type": ["string", "null"]},
                    "copy_fcf_style_as": {"type": ["string", "null"]},
                    "text_style_name": {"type": ["string", "null"]},
                    "text_height_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "text_font": {"type": ["string", "null"]},
                    "leader_style_name": {"type": ["string", "null"]},
                    "arrowhead_type": {"type": ["string", "null"]},
                    "arrowhead_size_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "fcf_size_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "merge_symbol": {"type": ["boolean", "null"]},
                    "merge_tolerance": {"type": ["boolean", "null"]},
                    "merge_datum": {"type": ["boolean", "null"]},
                    "align_cells_vertically": {"type": ["boolean", "null"]},
                    "attach_leader_to_corner": {"type": ["boolean", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "style", "configure", "options", "fcf", "decimal_marker", "text_height", "arrowhead"),
            min_major=25,
            effect="write",
            handler=inv_configure_gdt_style_options,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_copy_gdt_annotations",
            category="gdt",
            summary="Copy/transfer GD&T annotations between drawing sheets or into an isolated .idw copy.",
            description=(
                "Closes sw_gdt_copy parity: extracts FCFs, datums, surface textures, and optional leader notes from a source "
                "sheet (cm -> mm), applies offset/scale, and transfers to target sheet or an isolated .idw copy inside "
                "CAD-Workspace\\Inventor (dry_run=true previews transfer plan without modifying disk or drawing)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "source_sheet_name": {"type": ["string", "null"]},
                    "target_sheet_name": {"type": ["string", "null"]},
                    "include_fcfs": {"type": "boolean", "default": True},
                    "include_datums": {"type": "boolean", "default": True},
                    "include_surface_textures": {"type": "boolean", "default": True},
                    "include_leader_notes": {"type": "boolean", "default": False},
                    "offset_mm": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "scale_factor": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
                    "output_copy_path": {"type": ["string", "null"]},
                    "overwrite": {"type": "boolean", "default": False},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("gdt", "copy", "transfer", "sheet", "drawing", "fcf", "datum", "dry_run"),
            min_major=25,
            effect="write",
            handler=inv_copy_gdt_annotations,
        )
    )

    # Phase 3B-2 Standard Mechanical Parts, Mesh Reference Import & Kinematic Motion Study Tools
    reg.register(
        ToolEntry(
            name="inv_calculate_standard_part",
            category="standard_parts",
            summary="Pure-function geometry & STV calculation for spur gears, helical springs, and roller sprockets.",
            description=(
                "1:1 parity with standard_parts_geometry.py: computes analytical dimensions, undercut/bounds checks, "
                "center distance, spring rate/solid height, and read-only STV keyway/span lookups without touching COM."
            ),
            input_schema={
                "type": "object",
                "required": ["part_type", "parameters"],
                "properties": {
                    "part_type": {"type": "string", "enum": ["spur_gear", "helical_spring", "roller_sprocket"]},
                    "parameters": {"type": "object"},
                    "mate_teeth": {"type": ["integer", "null"], "minimum": 6, "maximum": 300},
                    "mate_profile_shift": {"type": "number", "default": 0.0},
                },
                "additionalProperties": False,
            },
            keywords=("standard_parts", "gear", "spring", "sprocket", "calculate", "involute", "center_distance"),
            min_major=25,
            effect="read",
            handler=inv_calculate_standard_part,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_spur_gear",
            category="standard_parts",
            summary="Generate a headless native Inventor involute spur gear (.ipt) with optional hub/bore/keyway.",
            description=(
                "1:1 parity with sw_gear.py: creates a parametric external involute spur gear via PlanarSketch "
                "(SketchSplines/SketchArcs/SketchLines), ExtrudeFeatures, and CircularPatternFeatures (mm -> cm, "
                "deg -> rad), with optional hub, bore, and read-only STV parallel keyway (dry_run=true previews only)."
            ),
            input_schema={
                "type": "object",
                "required": ["module_mm", "teeth", "face_width_mm"],
                "properties": {
                    "module_mm": {"type": "number", "exclusiveMinimum": 0},
                    "teeth": {"type": "integer", "minimum": 6, "maximum": 300},
                    "face_width_mm": {"type": "number", "exclusiveMinimum": 0},
                    "pressure_angle_deg": {"type": "number", "minimum": 10.0, "maximum": 35.0, "default": 20.0},
                    "bore_diameter_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "profile_shift_coeff": {"type": "number", "default": 0.0},
                    "addendum_coeff": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
                    "dedendum_coeff": {"type": "number", "exclusiveMinimum": 0, "default": 1.25},
                    "hub_diameter_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "hub_length_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "keyway": {"type": "boolean", "default": False},
                    "keyway_width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "keyway_depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "involute_segments": {"type": "integer", "minimum": 4, "maximum": 64, "default": 12},
                    "tip_arc_segments": {"type": "integer", "minimum": 2, "maximum": 32, "default": 4},
                    "root_arc_segments": {"type": "integer", "minimum": 2, "maximum": 32, "default": 5},
                    "build_strategy": {"type": "string", "enum": ["circular_pattern", "full_profile"], "default": "circular_pattern"},
                    "plane_name": {"type": "string", "default": "XY Plane"},
                    "create_new_part": {"type": "boolean", "default": False},
                    "output_path": {"type": ["string", "null"]},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("standard_parts", "spur_gear", "gear", "involute", "circular_pattern", "keyway", "ipt"),
            min_major=25,
            effect="write",
            handler=inv_create_spur_gear,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_helical_spring",
            category="standard_parts",
            summary="Generate a headless native Inventor helical spring (.ipt) via CoilFeatures with spring calculations.",
            description=(
                "1:1 parity with sw_spring.py: builds a parametric helical compression/extension/torsion coil via "
                "native CoilFeatures (PlanarSketch wire circle + coplanar axis, mm -> cm, deg -> rad), reading back "
                "CoilExtent, volume, bounding box, solid height, Wahl factor, and spring rate (dry_run=true previews only)."
            ),
            input_schema={
                "type": "object",
                "required": ["wire_diameter_mm"],
                "properties": {
                    "wire_diameter_mm": {"type": "number", "exclusiveMinimum": 0},
                    "mean_diameter_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "outer_diameter_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "free_length_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "helix_height_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "total_coils": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "turns": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "end_type": {"type": "string", "enum": ["open", "closed", "closed_ground"], "default": "open"},
                    "spring_type": {"type": "string", "enum": ["compression", "extension", "torsion"], "default": "compression"},
                    "clockwise": {"type": "boolean", "default": False},
                    "coil_mode": {
                        "type": "string",
                        "enum": ["revolution_and_height", "pitch_and_height", "pitch_and_revolution"],
                        "default": "revolution_and_height",
                    },
                    "shear_modulus_mpa": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "flat_transition_angle_deg": {"type": "number", "minimum": 0.0, "maximum": 360.0, "default": 90.0},
                    "flat_end_angle_deg": {"type": "number", "minimum": 0.0, "maximum": 360.0, "default": 270.0},
                    "plane_name": {"type": "string", "default": "XZ Plane"},
                    "create_new_part": {"type": "boolean", "default": False},
                    "output_path": {"type": ["string", "null"]},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("standard_parts", "helical_spring", "spring", "coil", "coil_feature", "compression", "ipt"),
            min_major=25,
            effect="write",
            handler=inv_create_helical_spring,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_create_roller_sprocket",
            category="standard_parts",
            summary="Generate a headless native Inventor roller chain sprocket (.ipt) with optional hub/bore/keyway.",
            description=(
                "1:1 parity with sw_sprocket.py: creates a parametric ANSI/ISO roller chain sprocket with roller-seat "
                "pocket cuts and CircularPatternFeatures (mm -> cm, deg -> rad), optional hub/bore/STV keyway, and "
                "pitch/outside/root diameter calculations (dry_run=true previews only)."
            ),
            input_schema={
                "type": "object",
                "required": ["chain_pitch_mm", "roller_diameter_mm", "teeth", "thickness_mm"],
                "properties": {
                    "chain_pitch_mm": {"type": "number", "exclusiveMinimum": 0},
                    "roller_diameter_mm": {"type": "number", "exclusiveMinimum": 0},
                    "teeth": {"type": "integer", "minimum": 6, "maximum": 300},
                    "thickness_mm": {"type": "number", "exclusiveMinimum": 0},
                    "bore_diameter_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "hub_diameter_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "hub_length_mm": {"type": "number", "minimum": 0.0, "default": 0.0},
                    "keyway": {"type": "boolean", "default": False},
                    "keyway_width_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "keyway_depth_mm": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "seat_samples": {"type": "integer", "minimum": 3, "maximum": 64, "default": 8},
                    "build_strategy": {"type": "string", "enum": ["circular_pattern", "full_profile"], "default": "circular_pattern"},
                    "plane_name": {"type": "string", "default": "XY Plane"},
                    "create_new_part": {"type": "boolean", "default": False},
                    "output_path": {"type": ["string", "null"]},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            keywords=("standard_parts", "sprocket", "chain", "roller_chain", "circular_pattern", "keyway", "ipt"),
            min_major=25,
            effect="write",
            handler=inv_create_roller_sprocket,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_import_mesh_reference",
            category="mesh_reference",
            summary="Import an external .stl/.obj/.3mf mesh reference into Inventor with mm bbox, datums & optional .ipt save.",
            description=(
                "1:1 parity with sw_import_mesh_reference.py: headlessly imports .stl/.obj/.3mf via STL/OBJ Import "
                "Translator Add-ins, ImportedComponents, or MeshFeatureSets with unit scaling (mm default), extracts "
                "mm bounding box and facet/body counts, optionally creates reference datums, saves .ipt, and runs review."
            ),
            input_schema={
                "type": "object",
                "required": ["mesh_path"],
                "properties": {
                    "mesh_path": {"type": "string", "minLength": 1},
                    "output_ipt": {"type": ["string", "null"]},
                    "units": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft", "um", "source"], "default": "mm"},
                    "model_type": {"type": "string", "enum": ["graphics", "mesh", "surface", "solid"], "default": "graphics"},
                    "import_strategy": {
                        "type": "string",
                        "enum": ["auto", "translator", "imported_component", "mesh_feature_set"],
                        "default": "auto",
                    },
                    "reference_model": {"type": "boolean", "default": False},
                    "create_reference_datums": {"type": "boolean", "default": False},
                    "review_dir": {"type": ["string", "null"]},
                    "overwrite": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("mesh", "stl", "obj", "3mf", "import", "reference", "reverse_engineering", "datum"),
            min_major=25,
            effect="write",
            handler=inv_import_mesh_reference,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_mesh_reference",
            category="mesh_reference",
            summary="Read-only inspection of imported meshes (MeshFeatureSets, ImportedComponents, mm bbox & facets).",
            description=(
                "Inspects MeshFeatureSets, MeshFeatures, ImportedComponents, and SurfaceBodies on the active document, "
                "returning combined bounding box (min/max/size/center in mm) and facet/vertex/body counts."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            keywords=("mesh", "inspect", "bounding_box", "facets", "mesh_feature", "reference"),
            min_major=25,
            effect="read",
            handler=inv_inspect_mesh_reference,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_inspect_motion_constraints",
            category="motion",
            summary="Read-only inspection of drivable assembly constraints, limits, DriveSettings, and Dynamic Simulation status.",
            description=(
                "1:1 parity with solidworks_inspect_motion_studies: inspects drivable assembly constraints "
                "(Mate/Flush/Angle/Insert/Tangent), ConstraintLimits (mm/deg), DriveSettings, PositionalRepresentations, "
                "and Inventor 2021 Dynamic Simulation add-in availability."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            keywords=("motion", "kinematic", "constraints", "drive", "limits", "dynamic_simulation", "inspect"),
            min_major=25,
            effect="read",
            handler=inv_inspect_motion_constraints,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_run_kinematic_motion",
            category="motion",
            summary="Run a deterministic stepped kinematic motion sweep with transforms, interference & trace export.",
            description=(
                "1:1 parity with sw_motion.py: drives an assembly constraint or parameter across [start, end, step] "
                "(or rotary rpm + duration_seconds), converting mm -> cm / deg -> rad, recording 4x4 occurrence "
                "transforms (mm/deg), optional per-step AnalyzeInterference, optional keyframe PNGs & JSON/CSV traces "
                "inside CAD-Workspace\\Inventor, and guaranteeing initial-state restoration."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "constraint_name": {"type": ["string", "null"]},
                    "parameter_name": {"type": ["string", "null"]},
                    "shaft_component": {"type": ["string", "null"]},
                    "rotor_component": {"type": ["string", "null"]},
                    "start_value": {"type": ["number", "null"]},
                    "end_value": {"type": ["number", "null"]},
                    "step_size": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "step_count": {"type": ["integer", "null"], "minimum": 1, "maximum": 499},
                    "units": {"type": "string", "enum": ["auto", "mm", "deg"], "default": "auto"},
                    "rpm": {"type": ["number", "null"]},
                    "duration_seconds": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "reverse": {"type": "boolean", "default": False},
                    "tracked_occurrences": {"type": ["array", "null"], "items": {"type": "string"}},
                    "check_interference": {"type": "boolean", "default": False},
                    "stop_on_interference": {"type": "boolean", "default": False},
                    "update_drive_settings": {"type": "boolean", "default": False},
                    "restore_initial": {"type": "boolean", "default": True},
                    "capture_keyframes": {"type": "boolean", "default": False},
                    "keyframe_dir": {"type": ["string", "null"]},
                    "keyframe_every": {"type": "integer", "minimum": 1, "default": 1},
                    "view_orientation": {"type": "string", "default": "iso_top_right"},
                    "image_width": {"type": "integer", "minimum": 160, "maximum": 4096, "default": 1280},
                    "image_height": {"type": "integer", "minimum": 120, "maximum": 4096, "default": 960},
                    "export_trace_json": {"type": ["string", "null"]},
                    "export_trace_csv": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
            keywords=("motion", "kinematic", "sweep", "drive", "rotary", "interference", "collision", "trace", "keyframe"),
            min_major=25,
            effect="write",
            handler=inv_run_kinematic_motion,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_validate_motion_study",
            category="motion",
            summary="Validate active assembly motion readiness or completed kinematic motion sweep evidence.",
            description=(
                "1:1 parity with solidworks_validate_motion_study: enforces drivable target, step count, rebuild "
                "health, optional zero-interference gate, and initial-state restoration, while explicitly reporting "
                "Inventor 2021 Dynamic Simulation UI-only physics limitations."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "study_result": {"type": ["object", "null"]},
                    "target_name": {"type": ["string", "null"]},
                    "minimum_steps": {"type": "integer", "minimum": 1, "default": 2},
                    "require_zero_interference": {"type": "boolean", "default": False},
                    "require_restored": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            keywords=("motion", "validate", "gate", "audit", "kinematic", "interference", "delivery"),
            min_major=25,
            effect="read",
            handler=inv_validate_motion_study,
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
    resolved_artifacts = artifact_access if artifact_access is not None else ArtifactAccess()
    gate = ToolGate(
        reg,
        mode=mode,
        approval_mode=resolved_approval,
        ledger=ledger,
        artifact_access=resolved_artifacts,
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
