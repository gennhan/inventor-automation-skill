"""Side-effect classification policy for Autodesk Inventor MCP (`inv_*`) tools.

Discovery mode (`inv_search_tools` / `inv_describe_tool` / `inv_call_tool`) and
direct full mode share this single policy source of truth. Unregistered tools
always classify as ``Effect.UNKNOWN`` and are denied by default (fail-closed)
so newly added tools must declare their side effects explicitly.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from typing import Any, Iterable


class Effect(str, Enum):
    """Real side-effect level of an MCP tool call on Inventor, files, or processes."""

    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    UNKNOWN = "unknown"


# Read-only diagnostics, inspection, and pure engineering analysis tools.
_READ: frozenset[str] = frozenset(
    {
        "inv_connect_status",
        "inv_doctor",
        "inv_capability_probe",
        "inv_list_documents",
        "inv_get_active_document_info",
        "inv_dfm_review",
        "inv_design_rule_check",
        "inv_design_audit",
        "inv_drive_sizing",
        "inv_read_artifact",
        # Phase 1B-1a read-only session, B-Rep, edge/face preview, and sketch quality tools
        "inv_session_snapshot",
        "inv_inspect_entities",
        "inv_select_edges_preview",
        "inv_select_faces_preview",
        "inv_check_sketch_quality",
        # Phase 1B-1b read-only feature tree inspection
        "inv_list_features",
        # Phase 1B-2a read-only metrology, properties, parameters, configurations & appearance inspection
        "inv_measure_part",
        "inv_mass_properties",
        "inv_bounding_box",
        "inv_inspect_holes",
        "inv_measure_distance",
        "inv_interference_check",
        "inv_get_properties",
        "inv_list_parameters",
        "inv_list_configurations",
        "inv_get_appearance",
        # Phase 2A read-only TCVN 2D drawing specification & First-Angle layout validator
        "inv_validate_drawing_spec",
        # Phase 2B read-only tolerance extraction & drawing review (write when persisting CSV/JSON/PNG)
        "inv_extract_tolerances",
        "inv_review_drawing",
        # Phase 3A read-only assembly & sheet metal inspection tools
        "inv_list_components",
        "inv_inspect_constraints",
        "inv_extract_assembly_bom",
        "inv_inspect_sheet_metal",
        # Phase 3B-1 read-only rename preview, weldment & GD&T style inspection tools
        "inv_plan_file_rename",
        "inv_extract_cut_list",
        "inv_inspect_weldment",
        "inv_get_gdt_style_options",
        # Phase 3B-2 read-only standard part geometry, mesh inspection & kinematic motion audit tools
        "inv_calculate_standard_part",
        "inv_inspect_mesh_reference",
        "inv_inspect_motion_constraints",
        "inv_validate_motion_study",
        # Planned read-only Phase 1B / Phase 2 / Phase 3 tools
        "inv_measure_geometry",
        "inv_inspect_sketches",
        "inv_validate_design_spec",
    }
)

# Mutating operations (creating/editing models, writing files, capturing images).
_WRITE: frozenset[str] = frozenset(
    {
        "inv_capture_view_png",
        # Phase 1B-1b 3D part modeling, ISO Metric holes/slots, patterns, mirror, and feature control
        "inv_new_document",
        "inv_create_basic_part",
        "inv_create_work_plane",
        "inv_sketch_and_extrude",
        "inv_revolve",
        "inv_fillet",
        "inv_chamfer",
        "inv_shell",
        "inv_create_hole_feature",
        "inv_pattern",
        "inv_mirror_feature",
        "inv_set_feature_suppressed",
        # Phase 1B-2a document properties, parameters, configurations, material & appearance writes
        "inv_set_properties",
        "inv_set_parameter",
        "inv_manage_configuration",
        "inv_set_material",
        "inv_set_appearance",
        # Phase 1B-2b export, visual review, and declarative spec-driven build tools
        "inv_save_document",
        "inv_export_model",
        "inv_export_step",
        "inv_export_stl",
        "inv_review_model",
        "inv_capture_review_views",
        "inv_build_from_spec",
        # Phase 1.6 headless VBA ports (browser DisplayName sync & cross-section inertia)
        "inv_sync_browser_names",
        "inv_measure_section_properties",
        # Phase 2A automated TCVN 2D drawing core (TTCN-Arial - Inventor 2021.idw)
        "inv_create_drawing",
        "inv_add_drawing_view",
        "inv_add_section_view",
        "inv_add_detail_view",
        "inv_add_drawing_annotations",
        "inv_add_technical_requirements",
        "inv_sync_sheet_names",
        "inv_export_drawing_pdf",
        "inv_generate_drawing_from_spec",
        # Phase 2B GD&T annotations, Parts List (MODIFY_BK), Balloons & release package builder
        "inv_add_datum_identifier",
        "inv_add_feature_control_frame",
        "inv_add_surface_texture_symbol",
        "inv_add_leader_note",
        "inv_apply_gdt_annotations",
        "inv_format_parts_list_tcvn",
        "inv_add_parts_list",
        "inv_add_balloons",
        "inv_build_drawing_package",
        # Phase 3A Assembly & Sheet Metal parity tools
        "inv_open_document",
        "inv_create_assembly",
        "inv_add_component",
        "inv_manage_component",
        "inv_add_constraint",
        "inv_create_sheet_metal",
        "inv_configure_sheet_metal_rule",
        "inv_add_sheet_metal_face",
        "inv_add_sheet_metal_flange",
        "inv_add_sheet_metal_cut",
        "inv_generate_flat_pattern",
        "inv_export_flat_pattern_dxf",
        # Phase 3B-1 Delivery, Reference-Safe Rename, Weldments & GD&T Style/Copy parity tools
        "inv_export_assembly_bom",
        "inv_build_release_package",
        "inv_replace_bom_view",
        "inv_rename_copy_parts",
        "inv_rename_copy_assembly",
        "inv_create_weldment",
        "inv_add_structural_member",
        "inv_configure_gdt_style_options",
        "inv_copy_gdt_annotations",
        # Phase 3B-2 Standard mechanical parts, mesh reference import & kinematic motion sweep tools
        "inv_create_spur_gear",
        "inv_create_helical_spring",
        "inv_create_roller_sprocket",
        "inv_import_mesh_reference",
        "inv_run_kinematic_motion",
        # Planned Phase 3B write tools
        "inv_export_active",
        "inv_review_active",
        "inv_generate_drawing",
        "inv_add_gdt_annotation",
        "inv_set_iproperties",
        "inv_export_bom",
    }
)

# Bulk or potentially data-losing operations.
_DESTRUCTIVE: frozenset[str] = frozenset(
    {
        "inv_delete_feature",
        "inv_delete_property",
        "inv_delete_parameter",
        "inv_close_documents",
        "inv_pack_and_go",
        "inv_batch_export_files",
    }
)

_NOTES: dict[str, str] = {
    "inv_connect_status": "Attaches to running Inventor by default; launches Inventor when allow_launch=true.",
    "inv_doctor": "Runs diagnostics without launching Inventor by default; launches Inventor when allow_launch=true.",
    "inv_capability_probe": "Probes running Inventor by default; launches Inventor when allow_launch=true.",
    "inv_capture_view_png": "Captures the active Inventor viewport and writes a PNG inside CAD-Workspace\\Inventor.",
    "inv_dfm_review": "Read-only when output_path is omitted; writes a versioned DFM report JSON when output_path is set.",
    "inv_design_rule_check": "Read-only when output_path is omitted; writes a versioned DRC report JSON when output_path is set.",
    "inv_design_audit": "Pure-function design audit (fingerprints, diff, waivers, risk score, non-regression gate).",
    "inv_drive_sizing": "Pure-function preliminary lead-screw/belt motor torque and inertia sizing check.",
    "inv_session_snapshot": "Read-only session snapshot (version, active .ipj, workspace root, open docs, Origin WorkPlanes).",
    "inv_inspect_entities": "Read-only B-Rep topology inspection returning SurfaceBodies, Faces, and Edges in mm with geometry signatures.",
    "inv_select_edges_preview": "Read-only geometric edge filter preview returning matched counts, descriptors, and rejection diagnostics.",
    "inv_select_faces_preview": "Read-only geometric face filter preview returning matched counts, descriptors, and rejection diagnostics.",
    "inv_check_sketch_quality": "Read-only PlanarSketch audit (ConstraintStatus, HealthStatus, mm/deg dimensions, open loops, Ground count).",
    "inv_list_features": "Read-only PartFeatures tree inspection reporting HealthStatus, suppression, solid body count, and bounding box.",
    "inv_new_document": "Creates a new Metric Autodesk Inventor document (.ipt/.iam/.idw/.dwg) from resolved templates.",
    "inv_create_basic_part": "Creates a Metric box or cylinder .ipt part and optionally saves it inside CAD-Workspace\\Inventor.",
    "inv_create_work_plane": "Adds an offset or angled WorkPlane to the active part inside an Inventor transaction.",
    "inv_sketch_and_extrude": "Creates a 2D sketch profile and ExtrudeFeature on the active part inside an Inventor transaction.",
    "inv_revolve": "Creates a RevolveFeature from a named PlanarSketch on the active part inside an Inventor transaction.",
    "inv_fillet": "Applies a constant-radius FilletFeature to geometrically selected edges (dry_run previews without mutating).",
    "inv_chamfer": "Applies a ChamferFeature (equal_distance, distance_angle, two_distances) to geometrically selected edges.",
    "inv_shell": "Hollows the active solid with a ShellFeature (inside/outside/both) and optional removed faces.",
    "inv_create_hole_feature": "Creates ISO Metric drilled, CBore, CSink, spotface, tapped holes, or deterministic straight slots on the active part.",
    "inv_pattern": "Creates a 1D/2D RectangularPatternFeature or CircularPatternFeature on features or solid bodies.",
    "inv_mirror_feature": "Creates a MirrorFeature on features or solid bodies across a WorkPlane or planar face.",
    "inv_set_feature_suppressed": "Suppresses or unsuppresses a named feature on the active part inside an Inventor transaction.",
    "inv_delete_feature": "Deletes a named PartFeature from the active part; dependent features/sketches may be removed.",
    "inv_measure_part": "Read-only full part metrology (Bounding Box, solid/surface body counts, mass properties, and holes in MMGS).",
    "inv_bounding_box": "Read-only overall and per-body Bounding Box in mm via RangeBox.",
    "inv_mass_properties": "Read-only mass (kg/g), volume (cm3/mm3), area (mm2), center of mass (mm), and inertia (kg*mm2) with non-destructive density override.",
    "inv_inspect_holes": "Read-only cylindrical B-Rep face inspection classifying internal holes vs external bosses with optional position checks.",
    "inv_measure_distance": "Read-only point-to-point or entity-to-entity distance (mm) and angle (deg) via MeasureTools or analytical B-Rep.",
    "inv_interference_check": "Read-only assembly interference analysis via AnalyzeInterference (manual engineering review always required).",
    "inv_get_properties": "Read-only Inventor iProperty inspection across standard and User Defined sets with TCVN title-block summary.",
    "inv_set_properties": "Writes Inventor standard/custom/TCVN iProperties inside a transaction with readback verification.",
    "inv_delete_property": "Deletes a custom iProperty from Inventor User Defined Properties inside a transaction.",
    "inv_list_parameters": "Read-only listing of UserParameters, ModelParameters, and ReferenceParameters in MMGS with tolerance metadata.",
    "inv_set_parameter": "Creates or updates a UserParameter/ModelParameter, executes Update2(True), and verifies readback.",
    "inv_delete_parameter": "Deletes a UserParameter from the active document inside a transaction (refuses ModelParameters).",
    "inv_list_configurations": "Read-only version-gated listing of ModelStates (Major >= 26) or RepresentationsManager views (Major 25 fallback).",
    "inv_manage_configuration": "Creates or activates a ModelState (Major >= 26) or DesignView/LevelOfDetail (Major 25) with readback verification.",
    "inv_set_material": "Assigns PartDocument.ActiveMaterial from document or AssetLibrary (copying if needed) with density readback.",
    "inv_set_appearance": "Assigns a library preset or custom RGB appearance to part, body, faces, feature, or component with RGB readback.",
    "inv_get_appearance": "Read-only inspection of active material/appearance RGB and available Inventor AssetLibraries.",
    "inv_save_document": "Saves the active Inventor document (or Save As) strictly inside CAD-Workspace\\Inventor with SHA-256 verification.",
    "inv_export_model": "Exports the active Inventor document to one or more CAD formats strictly inside CAD-Workspace\\Inventor.",
    "inv_export_step": "Exports the active Inventor document to STEP (AP214 default) via STEP Translator Add-in inside CAD-Workspace\\Inventor.",
    "inv_export_stl": "Exports the active Inventor document to STL (mm units, binary/ASCII) via STL Translator Add-in inside CAD-Workspace\\Inventor.",
    "inv_review_model": "Updates the active document, captures multi-angle PNGs, and writes *_review_report.json and *_review_summary.md inside CAD-Workspace\\Inventor.",
    "inv_capture_review_views": "Orients ActiveView.Camera and captures a multi-angle PNG inspection pack strictly inside CAD-Workspace\\Inventor.",
    "inv_validate_design_spec": "Read-only validation and mm-normalization of a design_spec dict or JSON file without touching Inventor COM.",
    "inv_build_from_spec": "Builds an idempotent .ipt part from a design spec (read-only plan preview when dry_run=true; mutates Inventor and writes artifacts otherwise).",
    "inv_sync_browser_names": "Synchronizes browser DisplayName values from Part Number / Subject or Stock Number / Part Number iProperties with optional Rebuild.",
    "inv_measure_section_properties": "Measures planar cross-section Area and PrincipalMomentsOfInertia via a temporary sketch (cleaned up in finally) with optional custom iProperty write.",
    "inv_validate_drawing_spec": "Read-only STV v1.1.0 validation and First-Angle TCVN layout planning for a DrawingSpec without touching Inventor COM.",
    "inv_create_drawing": "Creates a new TCVN DrawingDocument from TTCN-Arial - Inventor 2021.idw, selects sheet preset, prunes unused sheets, and verifies FirstAngleProjection.",
    "inv_add_drawing_view": "Adds a BaseView, ProjectedView, or First-Angle auto-layout standard view set to the active DrawingDocument.",
    "inv_add_section_view": "Creates a section cutting-line sketch on a parent view and adds a SectionDrawingView to the active DrawingDocument.",
    "inv_add_detail_view": "Creates a circular or rectangular DetailDrawingView magnified from a parent view on the active DrawingDocument.",
    "inv_add_drawing_annotations": "Adds centermarks/bisector centerlines, retrieves/arranges model dimensions, and adds hole/thread notes on the active DrawingDocument.",
    "inv_add_technical_requirements": "Adds a numbered TCVN Technical Requirements (YCKT) GeneralNote using TCVN 2.5 (YCKT) and ISO 2768-mK above the KTM title block.",
    "inv_sync_sheet_names": "Renames drawing sheets to <Stock Number>-<Part Number> (or <Part Number> fallback) from the first view's referenced model iProperties.",
    "inv_export_drawing_pdf": "Exports the active DrawingDocument to PDF inside CAD-Workspace\\Inventor via Inventor PDF Translator Add-in.",
    "inv_generate_drawing_from_spec": "Generates an end-to-end TCVN 2D drawing (.idw + .pdf) from a DrawingSpec (read-only plan preview when dry_run=true).",
    "inv_add_datum_identifier": "Adds an ISO/TCVN Datum Identifier Symbol onto the active DrawingDocument inside a transaction (mm -> cm).",
    "inv_add_feature_control_frame": "Adds a single or multi-row/composite GD&T Feature Control Frame aligned with STV B01/B02 (mm -> cm).",
    "inv_add_surface_texture_symbol": "Adds a Surface Texture Symbol (Ra/Rz, machining requirement, comma decimal) per STV B03 (mm -> cm).",
    "inv_add_leader_note": "Adds a Leader Note via Sheet.DrawingNotes.LeaderNotes.Add inside a transaction (mm -> cm).",
    "inv_apply_gdt_annotations": "Batch-applies datums, FCFs, surface textures, and leader notes onto the active DrawingDocument.",
    "inv_extract_tolerances": "Read-only extraction of 3D/2D dimensional tolerances, ISO fits, threads, FCFs, and roughness backed by STV scripts (writes CSV only when csv_output_path is set).",
    "inv_format_parts_list_tcvn": "Headless MODIFY_BK port formatting TCVN BOM columns (mm -> cm), 3-group sorting/headers, TAI LIEU block, and SaveItemOverridesToBOM().",
    "inv_add_parts_list": "Places a PartsList on the active drawing sheet (mm -> cm) and optionally applies TCVN MODIFY_BK formatting.",
    "inv_add_balloons": "Places aligned TCVN assembly position balloons (STV C09 §5, mm -> cm) around a drawing view.",
    "inv_build_drawing_package": "Builds a multi-format TCVN release package (.idw, .pdf, optional .dxf/.dwg), formats Parts List, runs C10 review, and writes drawing_package_manifest.json.",
    "inv_review_drawing": "Runs 2D geometric/layout QA, STV C10 compliance audit, and PDF visual/text audit (writes *_drawing_review.json / PNGs when output_dir or report_path is set).",
    "inv_open_document": "Opens an existing Autodesk Inventor document (.ipt/.iam/.idw/.dwg) in the attached Inventor session.",
    "inv_create_assembly": "Creates a new Metric Autodesk Inventor AssemblyDocument (.iam) from Standard (mm).iam confirming MMGS units.",
    "inv_add_component": "Inserts a .ipt or .iam component into the active assembly with a 4x4 transform (mm/deg -> cm/rad) inside a transaction.",
    "inv_list_components": "Read-only listing of active assembly occurrences (grounded, suppressed, transforms in mm, bounding boxes, and tree depth).",
    "inv_manage_component": "Grounds/ungrounds, suppresses/unsuppresses, replaces, transforms, or deletes a component occurrence in the active assembly (DESTRUCTIVE when action='delete').",
    "inv_add_constraint": "Adds a native Mate, Flush, Insert, Concentric, Angle, Tangent, or Gear constraint using CreateGeometryProxy inside a transaction (mm -> cm, deg -> rad).",
    "inv_inspect_constraints": "Read-only inspection of native AssemblyConstraints reporting health status, involved occurrences, and parameter values in mm/deg.",
    "inv_extract_assembly_bom": "Read-only extraction of Structured or Parts-Only BOM from BOM.BOMViews (writes CSV inside CAD-Workspace\\Inventor when csv_output_path is set).",
    "inv_create_sheet_metal": "Creates a new Metric Sheet Metal .ipt from Sheet Metal.ipt preset or converts the active .ipt via DocumentSubType GUID with optional initial rule.",
    "inv_configure_sheet_metal_rule": "Configures Sheet Metal style/rule parameters (thickness, bend radius, K-factor, relief shape/width/depth) in MMGS mm inside a transaction.",
    "inv_add_sheet_metal_face": "Creates a Sheet Metal Base Face (closed profile) or ContourFlange (open polyline) inside a transaction (mm -> cm).",
    "inv_add_sheet_metal_flange": "Adds a Sheet Metal Flange, Hem, CornerSeam, CornerRound, CornerChamfer, or Fold feature inside a transaction (mm -> cm, deg -> rad).",
    "inv_add_sheet_metal_cut": "Creates a normal Sheet Metal Cut feature across thickness, through-all, distance, or across bends inside a transaction (mm -> cm).",
    "inv_generate_flat_pattern": "Generates/reads Sheet Metal FlatPattern extents and bend table (mm/deg) or executes Unfold/Refold bend features.",
    "inv_export_flat_pattern_dxf": "Exports a Sheet Metal FlatPattern to DXF via DataIO.WriteDataToFile with ACAD version & layer controls strictly inside CAD-Workspace\\Inventor.",
    "inv_inspect_sheet_metal": "Read-only Sheet Metal audit (subtype, active rule in mm, features, bodies, and flat pattern summary).",
    "inv_read_artifact": "Read-only bounded SHA-256 verified reader for opaque artifact handles strictly inside CAD-Workspace\\Inventor.",
    "inv_close_documents": "May close open Inventor documents; unsaved changes can be lost.",
    "inv_pack_and_go": "Copies assembly and referenced files into a destination folder and may overwrite targets.",
    "inv_export_assembly_bom": "Exports a reviewed UTF-8-SIG assembly BOM CSV strictly inside CAD-Workspace\\Inventor.",
    "inv_build_release_package": "Builds a full manufacturing release package (Pack & Go, STEP/PDF/DXF/flat-pattern DXF, BOM CSV, traceability, SHA-256 delivery_manifest.json, optional ZIP) inside CAD-Workspace\\Inventor.",
    "inv_replace_bom_view": "Version-gated (Major >= 31) BOMView replacement; returns a clean capability_gap skip notice on Inventor 2021 (Major 25).",
    "inv_plan_file_rename": "Read-only rename/copy preview supporting {Property} templates, prefix/suffix, explicit mappings, topological order, and collision checks without touching disk.",
    "inv_rename_copy_parts": "Copies and renames .ipt parts strictly inside CAD-Workspace\\Inventor with SHA-256 & geometry verification (read-only preview when dry_run=true).",
    "inv_rename_copy_assembly": "Reference-safe assembly tree clone/rename (.iam + .ipt/.iam + .idw) updating references via ComponentOccurrence.Replace / FileDescriptor.ReplaceReference (read-only preview when dry_run=true).",
    "inv_create_weldment": "Creates a new Metric Weldment .iam or converts the active assembly via Weldment SubType GUID {28EC8354-9024-440F-A8A2-0E0E55D635B0}.",
    "inv_add_structural_member": "Generates parametric structural frame members (tube, pipe, angle, channel, I/H-beam) along 3D segments (mm -> cm) with miter/trim metadata.",
    "inv_extract_cut_list": "Read-only grouped weldment cut-list extraction (profile, length in mm, miters, material, quantity, mass); writes CSV inside CAD-Workspace\\Inventor when csv_output_path is set.",
    "inv_inspect_weldment": "Read-only weldment audit inspecting WeldmentComponentDefinition.Welds (WeldBeads/CosmeticWelds), Preparations, Machining, and cut-list summary.",
    "inv_get_gdt_style_options": "Read-only inspection of document-level GD&T & drafting style options (ActiveStandardStyle, First-Angle, decimal marker, FCF/Text/Leader styles in mm).",
    "inv_configure_gdt_style_options": "Updates document-level GD&T & drafting style options (standard, First-Angle, decimal marker, text height mm, arrowhead style, FCF style) inside a transaction.",
    "inv_copy_gdt_annotations": "Copies/transfers GD&T annotations between drawing sheets/documents or into an isolated .idw copy inside CAD-Workspace\\Inventor (read-only preview when dry_run=true).",
    "inv_calculate_standard_part": "Pure-function parametric geometry & STV lookup calculator for spur gears, helical springs, and roller chain sprockets without touching Inventor COM.",
    "inv_create_spur_gear": "Generates a headless native Inventor involute spur gear (.ipt) via PlanarSketch, ExtrudeFeatures, and CircularPatternFeatures with optional hub/bore/keyway (read-only preview when dry_run=true).",
    "inv_create_helical_spring": "Generates a headless native Inventor helical spring (.ipt) via CoilFeatures (mm -> cm, deg -> rad) with volume/bounds readback and spring-rate calculations (read-only preview when dry_run=true).",
    "inv_create_roller_sprocket": "Generates a headless native Inventor roller chain sprocket (.ipt) with roller-seat pocket cuts, CircularPatternFeatures, and optional hub/bore/keyway (read-only preview when dry_run=true).",
    "inv_import_mesh_reference": "Headless import of external .stl/.obj/.3mf mesh references into Inventor with unit scaling, bounding-box/facet inspection, optional reference datums, .ipt save, and visual review inside CAD-Workspace\\Inventor.",
    "inv_inspect_mesh_reference": "Read-only inspection of imported MeshFeatureSets, ImportedComponents, SurfaceBodies, facet counts, and mm bounding box on the active Inventor document.",
    "inv_inspect_motion_constraints": "Read-only inspection of drivable assembly constraints (Mate/Flush/Angle/Insert/Tangent), ConstraintLimits, DriveSettings, PositionalRepresentations, and Dynamic Simulation add-in status.",
    "inv_run_kinematic_motion": "Executes a deterministic stepped kinematic motion sweep on a constraint/parameter with 4x4 occurrence transforms (mm/deg), optional AnalyzeInterference collision detection, trace/keyframe export inside CAD-Workspace\\Inventor, and guaranteed initial-state restoration.",
    "inv_validate_motion_study": "Read-only motion study readiness or completed sweep validation against delivery gates (drivable target, steps, rebuild health, interference, restoration) with explicit Dynamic Simulation limitations.",
    "inv_batch_export_files": "Writes multiple exported CAD/PDF files to disk and may overwrite existing outputs.",
}

_EFFECTS: dict[str, Effect] = {
    **{name: Effect.READ for name in _READ},
    **{name: Effect.WRITE for name in _WRITE},
    **{name: Effect.DESTRUCTIVE for name in _DESTRUCTIVE},
}

# Tools that operate on the currently active Inventor document and therefore
# require explicit document identity binding in strict server-approval mode.
_ACTIVE_DOCUMENT_WRITES: frozenset[str] = frozenset(
    {
        "inv_capture_view_png",
        "inv_save_document",
        "inv_close_documents",
        "inv_create_work_plane",
        "inv_sketch_and_extrude",
        "inv_revolve",
        "inv_fillet",
        "inv_chamfer",
        "inv_shell",
        "inv_create_hole_feature",
        "inv_pattern",
        "inv_mirror_feature",
        "inv_set_feature_suppressed",
        "inv_delete_feature",
        "inv_set_properties",
        "inv_delete_property",
        "inv_set_parameter",
        "inv_delete_parameter",
        "inv_manage_configuration",
        "inv_set_material",
        "inv_set_appearance",
        "inv_export_model",
        "inv_export_step",
        "inv_export_stl",
        "inv_review_model",
        "inv_capture_review_views",
        "inv_sync_browser_names",
        "inv_measure_section_properties",
        "inv_add_drawing_view",
        "inv_add_section_view",
        "inv_add_detail_view",
        "inv_add_drawing_annotations",
        "inv_add_technical_requirements",
        "inv_sync_sheet_names",
        "inv_export_drawing_pdf",
        "inv_add_datum_identifier",
        "inv_add_feature_control_frame",
        "inv_add_surface_texture_symbol",
        "inv_add_leader_note",
        "inv_apply_gdt_annotations",
        "inv_format_parts_list_tcvn",
        "inv_add_parts_list",
        "inv_add_balloons",
        "inv_export_active",
        "inv_review_active",
        "inv_add_gdt_annotation",
        "inv_add_component",
        "inv_manage_component",
        "inv_add_constraint",
        "inv_configure_sheet_metal_rule",
        "inv_add_sheet_metal_face",
        "inv_add_sheet_metal_flange",
        "inv_add_sheet_metal_cut",
        "inv_generate_flat_pattern",
        "inv_export_flat_pattern_dxf",
        "inv_set_iproperties",
        "inv_export_bom",
        "inv_pack_and_go",
        "inv_export_assembly_bom",
        "inv_build_release_package",
        "inv_replace_bom_view",
        "inv_add_structural_member",
        "inv_configure_gdt_style_options",
        "inv_copy_gdt_annotations",
        "inv_create_spur_gear",
        "inv_create_helical_spring",
        "inv_create_roller_sprocket",
        "inv_run_kinematic_motion",
    }
)

# Active-document operations that affect multiple documents or cannot be bound
# to a single saved native document path.
_UNSUPPORTED_DOCUMENT_WRITES: frozenset[str] = frozenset(
    {
        "inv_close_documents",
        "inv_pack_and_go",
        "inv_build_release_package",
    }
)

# Argument keys matching these fragments are extracted as file/directory targets.
_PATH_HINT = re.compile(r"path|file|dir|output|target|destination", re.IGNORECASE)


def needs_active_document_identity(tool_name: str) -> bool:
    """Return True if the tool reads or mutates the active Inventor document."""
    return tool_name in _ACTIVE_DOCUMENT_WRITES


def supports_document_identity(tool_name: str) -> bool:
    """Return True if the tool supports single-document PID + path identity binding."""
    return needs_active_document_identity(tool_name) and tool_name not in _UNSUPPORTED_DOCUMENT_WRITES


def _extract_param(arguments: Any, key: str) -> Any:
    """Read a parameter from top-level arguments or a nested 'params' mapping."""
    if not isinstance(arguments, dict):
        return None
    if key in arguments:
        return arguments[key]
    nested = arguments.get("params")
    if isinstance(nested, dict) and key in nested:
        return nested[key]
    return None


def classify(tool_name: str, arguments: Any = None) -> tuple[Effect, str]:
    """Return ``(Effect, explanation)`` for a tool call, considering mutating flags."""
    if tool_name in {"inv_connect_status", "inv_doctor", "inv_capability_probe"}:
        if _extract_param(arguments, "allow_launch") not in (None, False, 0):
            return Effect.WRITE, "Requested launching Autodesk Inventor via COM Dispatch."

    if tool_name in {"inv_dfm_review", "inv_design_rule_check"}:
        output_path = _extract_param(arguments, "output_path")
        if isinstance(output_path, str) and output_path.strip():
            return Effect.WRITE, f"Writes structured report JSON to '{output_path.strip()}'."
        return Effect.READ, "In-memory engineering evaluation without writing files to disk."

    if tool_name in {"inv_build_from_spec", "inv_generate_drawing_from_spec"}:
        if _extract_param(arguments, "dry_run") is True:
            return Effect.READ, "Dry-run spec validation and plan preview without touching Inventor COM or disk."
        return Effect.WRITE, _NOTES[tool_name]

    if tool_name == "inv_extract_tolerances":
        csv_path = _extract_param(arguments, "csv_output_path")
        if isinstance(csv_path, str) and csv_path.strip():
            return Effect.WRITE, f"Writes extracted tolerances CSV to '{csv_path.strip()}'."
        return Effect.READ, _NOTES[tool_name]

    if tool_name == "inv_review_drawing":
        out_dir = _extract_param(arguments, "output_dir")
        rep_path = _extract_param(arguments, "report_path")
        if (isinstance(out_dir, str) and out_dir.strip()) or (isinstance(rep_path, str) and rep_path.strip()):
            return Effect.WRITE, "Writes structured drawing review JSON (and optional PDF PNGs) inside CAD-Workspace\\Inventor."
        return Effect.READ, "In-memory 2D drawing QA, STV C10 compliance audit, and PDF inspection without writing files."

    if tool_name == "inv_extract_assembly_bom":
        csv_path = _extract_param(arguments, "csv_output_path")
        if isinstance(csv_path, str) and csv_path.strip():
            return Effect.WRITE, f"Writes assembly BOM CSV to '{csv_path.strip()}' inside CAD-Workspace\\Inventor."
        return Effect.READ, "Read-only assembly BOM extraction from BOM.BOMViews."

    if tool_name == "inv_extract_cut_list":
        csv_path = _extract_param(arguments, "csv_output_path")
        if isinstance(csv_path, str) and csv_path.strip():
            return Effect.WRITE, f"Writes weldment cut-list CSV to '{csv_path.strip()}' inside CAD-Workspace\\Inventor."
        return Effect.READ, "Read-only weldment cut-list extraction."

    if tool_name in {
        "inv_rename_copy_parts",
        "inv_rename_copy_assembly",
        "inv_copy_gdt_annotations",
        "inv_create_spur_gear",
        "inv_create_helical_spring",
        "inv_create_roller_sprocket",
    }:
        if _extract_param(arguments, "dry_run") is True:
            return Effect.READ, f"Dry-run preview for '{tool_name}' without modifying Inventor documents or disk."
        return Effect.WRITE, _NOTES[tool_name]

    if tool_name == "inv_manage_component":
        action = str(_extract_param(arguments, "action") or "").strip().lower()
        if action == "delete":
            return Effect.DESTRUCTIVE, "Deletes a component occurrence from the active assembly (constraints referencing it may break)."
        return Effect.WRITE, _NOTES[tool_name]

    effect = _EFFECTS.get(tool_name, Effect.UNKNOWN)
    if effect is Effect.UNKNOWN:
        return (
            effect,
            "Unregistered side-effect tool: denied by default (fail-closed); "
            "add an explicit classification in mcp-server/policy.py first.",
        )
    return effect, _NOTES.get(tool_name, "")


def registered_names() -> frozenset[str]:
    """Return all tool names classified in the policy table."""
    return frozenset(_EFFECTS)


def requires_approval(effect: Effect) -> bool:
    """Only WRITE and DESTRUCTIVE operations require explicit approval."""
    return effect in (Effect.WRITE, Effect.DESTRUCTIVE)


def targets(arguments: Any) -> list[str]:
    """Extract file/directory path targets from nested tool arguments."""
    found: list[str] = []
    for key, value in _walk(arguments):
        if not _PATH_HINT.search(key):
            continue
        for item in _strings(value):
            if item not in found:
                found.append(item)
    return found


def canonical_digest(tool_name: str, arguments: Any) -> str:
    """Compute a deterministic SHA-256 digest binding tool name and exact arguments."""
    payload = json.dumps(
        {"tool": tool_name, "arguments": arguments},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def summarize(tool_name: str, arguments: Any, limit: int = 1200) -> str:
    """Return a bounded JSON summary of arguments for approval display."""
    text = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _walk(value: Any, key: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _walk(item, str(name))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item, key)
    else:
        yield key, value


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str) and value.strip():
        yield value.strip()
