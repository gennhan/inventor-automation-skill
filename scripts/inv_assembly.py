"""Autodesk Inventor Assembly automation, constraints, interference, and BOM engine.

1-to-1 functional port of ``sw_assembly.py`` adapted natively to Autodesk Inventor
(2021-2027, Major 25-31):
- External API uses MMGS units (``mm``, ``deg``, ``kg``/``g``, ``mm^3``); every COM call
  converts lengths ``mm -> cm`` (``mm / 10.0``) and angles ``deg -> rad``
  (``math.radians``) explicitly via ``inv_connect`` helpers.
- Strict 1-based COM collection indexing via ``iter_com_collection()`` / ``get_com_item()``.
- Wraps all assembly mutations in ``inventor_transaction(app, asm_doc, name)`` and
  dialog-prone file operations in ``silent_operation(app)``.
- Deterministic proxy geometry mapping via ``ComponentOccurrence.CreateGeometryProxy``
  supporting WorkPlanes, WorkAxes, WorkPoints, planar/cylindrical B-Rep faces
  (``inv_edge_select`` & ``inv_entity_reference``), largest cylinder lookup, and edges.
- Native Inventor assembly constraints: ``Mate`` (coincident / distance / concentric axis),
  ``Flush``, ``Insert`` (concentric + axial offset + optional LockRotation), ``Angle``,
  ``Tangent``, and ``RotateRotate`` (gear ratio).
- Interference verification via ``AssemblyComponentDefinition.AnalyzeInterference``
  returning volumes (``mm^3``), centroids (``mm``), and interference/occurrence bounding
  boxes (``mm``) with mandatory ``manual_review_required=True``.
- Native BOM extraction via ``AssemblyComponentDefinition.BOM.BOMViews`` (``Structured``
  and ``Parts Only``), exposing item number, part number, stock number, subject,
  description, material, quantity, and mass, plus assembly mass properties and bounding box.
"""

from __future__ import annotations

import csv
import hashlib
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        resolve_metric_templates,
        silent_operation,
    )
    from inv_document_data import (
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_NAME,
        read_property,
        sync_browser_display_names,
    )
    from inv_edge_select import (
        filter_edges,
        filter_faces,
        iter_model_edges,
        iter_model_faces,
    )
    from inv_entity_reference import (
        SemanticEntityReference,
        describe_face,
        resolve_semantic_reference,
    )
    from inv_enums import (
        AngleConstraintSolutionTypeEnum,
        BOMStructureEnum,
        BOMViewTypeEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        InferredTypeEnum,
        MateConstraintSolutionTypeEnum,
        ObjectTypeEnum,
        SurfaceTypeEnum,
        bom_structure_name,
        bom_view_type_name,
        constraint_object_type_name,
        document_type_name,
        health_status_name,
    )
    from inv_measure import (
        collect_bounding_box,
        collect_mass_properties,
        measure_distance,
    )
    from inv_part import ensure_mmgs_units
    from inv_session import (
        ORIGIN_WORK_AXIS_INDEX,
        ORIGIN_WORK_PLANE_INDEX,
        fit_active_view,
        resolve_work_axis,
        resolve_work_plane,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        resolve_metric_templates,
        silent_operation,
    )
    from .inv_document_data import (  # type: ignore[no-redef]
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_NAME,
        read_property,
        sync_browser_display_names,
    )
    from .inv_edge_select import (  # type: ignore[no-redef]
        filter_edges,
        filter_faces,
        iter_model_edges,
        iter_model_faces,
    )
    from .inv_entity_reference import (  # type: ignore[no-redef]
        SemanticEntityReference,
        describe_face,
        resolve_semantic_reference,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        AngleConstraintSolutionTypeEnum,
        BOMStructureEnum,
        BOMViewTypeEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        InferredTypeEnum,
        MateConstraintSolutionTypeEnum,
        ObjectTypeEnum,
        SurfaceTypeEnum,
        bom_structure_name,
        bom_view_type_name,
        constraint_object_type_name,
        document_type_name,
        health_status_name,
    )
    from .inv_measure import (  # type: ignore[no-redef]
        collect_bounding_box,
        collect_mass_properties,
        measure_distance,
    )
    from .inv_part import ensure_mmgs_units  # type: ignore[no-redef]
    from .inv_session import (  # type: ignore[no-redef]
        ORIGIN_WORK_AXIS_INDEX,
        ORIGIN_WORK_PLANE_INDEX,
        fit_active_view,
        resolve_work_axis,
        resolve_work_plane,
    )


_CM_TO_MM = 10.0
_CM2_TO_MM2 = 100.0
_CM3_TO_MM3 = 1000.0

_UNHEALTHY_HEALTH_CODES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kDriverLostHealth),
        int(HealthStatusEnum.kInErrorHealth),
        int(HealthStatusEnum.kCannotComputeHealth),
        int(HealthStatusEnum.kInconsistentHealth),
        int(HealthStatusEnum.kInvalidLimitsHealth),
    }
)

_INFERRED_TYPE_MAP: dict[str, int] = {
    "none": int(InferredTypeEnum.kNoInference),
    "no_inference": int(InferredTypeEnum.kNoInference),
    "line": int(InferredTypeEnum.kInferredLine),
    "axis": int(InferredTypeEnum.kInferredLine),
    "inferred_line": int(InferredTypeEnum.kInferredLine),
    "point": int(InferredTypeEnum.kInferredPoint),
    "inferred_point": int(InferredTypeEnum.kInferredPoint),
}

_MATE_SOLUTION_MAP: dict[str, int] = {
    "opposed": int(MateConstraintSolutionTypeEnum.kOpposedSolutionType),
    "aligned": int(MateConstraintSolutionTypeEnum.kAlignedSolutionType),
    "undirected": int(MateConstraintSolutionTypeEnum.kUndirectedSolutionType),
    "none": int(MateConstraintSolutionTypeEnum.kNoSolutionType),
}

_ANGLE_SOLUTION_MAP: dict[str, int] = {
    "directed": int(AngleConstraintSolutionTypeEnum.kDirectedSolution),
    "undirected": int(AngleConstraintSolutionTypeEnum.kUndirectedSolution),
    "reference_vector": int(AngleConstraintSolutionTypeEnum.kReferenceVectorSolution),
}

_BOM_VIEW_TYPE_MAP: dict[str, int] = {
    "structured": int(BOMViewTypeEnum.kStructuredBOMViewType),
    "parts_only": int(BOMViewTypeEnum.kPartsOnlyBOMViewType),
    "parts-only": int(BOMViewTypeEnum.kPartsOnlyBOMViewType),
    "partsonly": int(BOMViewTypeEnum.kPartsOnlyBOMViewType),
    "model_data": int(BOMViewTypeEnum.kModelDataBOMViewType),
    "model-data": int(BOMViewTypeEnum.kModelDataBOMViewType),
}


# ---------------------------------------------------------------------------
# Internal Numeric, Geometry & Health Helpers
# ---------------------------------------------------------------------------


def _round(value: Any, digits: int = 6) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    rounded = round(num, digits)
    return 0.0 if rounded == 0.0 else rounded


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number; got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return num


def _point_cm_to_mm(point: Any) -> list[float] | None:
    """Convert an Inventor Point/Vector (cm) or 3-sequence (cm) to mm."""
    if point is None:
        return None
    if isinstance(point, (list, tuple)) and len(point) >= 3:
        vals = [float(point[0]), float(point[1]), float(point[2])]
    else:
        try:
            vals = [float(point.X), float(point.Y), float(point.Z)]
        except Exception:
            return None
    if not all(math.isfinite(v) for v in vals):
        return None
    # Convert internal Inventor cm -> external MMGS mm (cm * 10.0)
    return [_round(cm_to_mm(v), 6) or 0.0 for v in vals]


def _box_cm_to_mm(box: Any) -> dict[str, Any] | None:
    """Convert an Inventor Box (MinPoint/MaxPoint in cm) to MMGS mm metrics."""
    if box is None:
        return None
    lo = _point_cm_to_mm(getattr(box, "MinPoint", None))
    hi = _point_cm_to_mm(getattr(box, "MaxPoint", None))
    if lo is None or hi is None:
        return None
    size = [_round(abs(hi[i] - lo[i]), 6) or 0.0 for i in range(3)]
    return {
        "min_mm": lo,
        "max_mm": hi,
        "size_mm": size,
    }


def _safe_health(obj: Any) -> tuple[int | None, str]:
    raw = getattr(obj, "HealthStatus", None)
    if raw is None:
        return None, "unknown"
    try:
        code = int(raw)
        return code, health_status_name(code)
    except (TypeError, ValueError):
        return None, "unknown"


def _set_name_safe(obj: Any, name: str | None) -> str:
    if obj is None:
        return ""
    if name and str(name).strip():
        try:
            obj.Name = str(name).strip()
        except Exception:
            pass
    try:
        return str(getattr(obj, "Name", "") or "")
    except Exception:
        return str(name or "")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 1. Active Assembly Resolution, Creation & Opening
# ---------------------------------------------------------------------------


def get_active_assembly_document(
    app: Any,
    doc: Any = None,
) -> tuple[Any, Any]:
    """Return ``(asm_doc, asm_comp_def)`` for the target or active AssemblyDocument (.iam).

    Raises:
        RuntimeError: If no document is open, the document is not an AssemblyDocument
            (``DocumentTypeEnum.kAssemblyDocumentObject = 12291``), or ``ComponentDefinition``
            is unavailable.
    """
    target = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        raise RuntimeError(
            "No active Autodesk Inventor document is open. Open or create a .iam assembly first."
        )
    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        raise RuntimeError(
            f"Expected an Autodesk Inventor AssemblyDocument (.iam, DocumentType="
            f"{int(DocumentTypeEnum.kAssemblyDocumentObject)}), but active document "
            f"'{getattr(target, 'DisplayName', '')}' is {document_type_name(doc_type)} ({doc_type})."
        )
    comp_def = getattr(target, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError(
            f"AssemblyDocument '{getattr(target, 'DisplayName', '')}' has no accessible ComponentDefinition."
        )
    return target, comp_def


def new_metric_assembly(
    app: Any,
    *,
    template_path: str | Path | None = None,
    create_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a new Metric Autodesk Inventor AssemblyDocument (.iam) confirming MMGS units."""
    if template_path is not None and str(template_path).strip():
        resolved = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Requested assembly template does not exist: {resolved}")
        chosen_template = str(resolved)
    else:
        tpl_info = resolve_metric_templates(app)
        chosen = (tpl_info.get("templates") or {}).get("assembly")
        if not chosen:
            raise FileNotFoundError(
                f"Metric 'assembly' template (Standard (mm).iam / Standard.iam) could not be resolved. "
                f"Missing: {tpl_info.get('missing')}."
            )
        chosen_template = str(chosen)

    with silent_operation(app):
        doc = app.Documents.Add(
            int(DocumentTypeEnum.kAssemblyDocumentObject),
            chosen_template,
            bool(create_visible),
        )

    units = ensure_mmgs_units(doc)
    meta = {
        "ok": True,
        "document_type": "Assembly",
        "display_name": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "template_path": chosen_template,
        "units": units,
    }
    return doc, meta


def open_document(
    app: Any,
    path: str | Path,
    *,
    open_visible: bool = True,
    expect_assembly: bool = False,
) -> tuple[Any, dict[str, Any]]:
    """Open an existing Autodesk Inventor document (.ipt/.iam/.idw/.dwg) via Documents.Open."""
    resolved = Path(os.path.expandvars(str(path))).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Inventor document not found: {resolved}")

    with silent_operation(app):
        doc = app.Documents.Open(str(resolved), bool(open_visible))

    if doc is None:
        raise RuntimeError(f"Documents.Open returned None for '{resolved}'.")

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if expect_assembly and doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        raise RuntimeError(
            f"Expected an AssemblyDocument (.iam) at '{resolved}', got {document_type_name(doc_type)} ({doc_type})."
        )

    return doc, {
        "ok": True,
        "document_type": document_type_name(doc_type),
        "document_type_code": doc_type,
        "display_name": str(getattr(doc, "DisplayName", "") or resolved.name),
        "full_file_name": str(getattr(doc, "FullFileName", "") or str(resolved)),
        "open_visible": bool(open_visible),
    }


def open_assembly(
    app: Any,
    path: str | Path,
    *,
    open_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Open an existing Autodesk Inventor AssemblyDocument (.iam)."""
    return open_document(app, path, open_visible=open_visible, expect_assembly=True)


def update_and_verify_assembly(
    asm_doc: Any,
    *,
    accept_errors_and_continue: bool = True,
) -> dict[str, Any]:
    """Run ``asm_doc.Update2(True)`` and summarize occurrence & constraint health."""
    doc, comp_def = get_active_assembly_document(None, doc=asm_doc)

    update_ok = False
    update_error: str | None = None
    update2 = getattr(doc, "Update2", None)
    update1 = getattr(doc, "Update", None)
    try:
        if callable(update2):
            res = update2(bool(accept_errors_and_continue))
            update_ok = True if res is None else bool(res)
        elif callable(update1):
            update1()
            update_ok = True
        else:
            update_ok = True
    except Exception as exc:
        update_ok = False
        update_error = str(exc)

    occ_col = getattr(comp_def, "Occurrences", None)
    occ_count = int(getattr(occ_col, "Count", 0) or 0) if occ_col is not None else 0
    grounded_count = 0
    suppressed_occ_count = 0
    if occ_col is not None:
        for _idx, occ in iter_com_collection(occ_col):
            if bool(getattr(occ, "Grounded", False)):
                grounded_count += 1
            if bool(getattr(occ, "Suppressed", False)):
                suppressed_occ_count += 1

    constraints_col = getattr(comp_def, "Constraints", None)
    constraint_count = 0
    unhealthy_constraints: list[str] = []
    if constraints_col is not None:
        for _idx, con in iter_com_collection(constraints_col):
            constraint_count += 1
            code, label = _safe_health(con)
            if code in _UNHEALTHY_HEALTH_CODES:
                unhealthy_constraints.append(f"{getattr(con, 'Name', 'Constraint')} ({label})")

    bbox = _box_cm_to_mm(getattr(comp_def, "RangeBox", None))
    ok = update_ok and len(unhealthy_constraints) == 0
    return {
        "ok": ok,
        "status": "pass" if ok else ("fail" if not update_ok else "warn"),
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "update_ok": update_ok,
        "update_error": update_error,
        "occurrence_count": occ_count,
        "grounded_count": grounded_count,
        "suppressed_occurrence_count": suppressed_occ_count,
        "constraint_count": constraint_count,
        "unhealthy_constraints": unhealthy_constraints,
        "bounding_box_mm": bbox,
    }


# ---------------------------------------------------------------------------
# 2. 4x4 Transform Matrix Builder (MMGS mm/deg -> Inventor COM cm/rad)
# ---------------------------------------------------------------------------


def _euler_xyz_rotation_matrix(rx_deg: float, ry_deg: float, rz_deg: float) -> list[list[float]]:
    """Build 3x3 rotation matrix R = Rz(rz) * Ry(ry) * Rx(rx) from degrees -> radians."""
    # Convert external MMGS degrees -> internal radians (math.radians)
    ax = deg_to_rad(_require_finite("rx_deg", rx_deg))
    ay = deg_to_rad(_require_finite("ry_deg", ry_deg))
    az = deg_to_rad(_require_finite("rz_deg", rz_deg))

    cx, sx = math.cos(ax), math.sin(ax)
    cy, sy = math.cos(ay), math.sin(ay)
    cz, sz = math.cos(az), math.sin(az)

    return [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy, cy * sx, cy * cx],
    ]


def build_matrix(
    app: Any,
    *,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    rx_deg: float = 0.0,
    ry_deg: float = 0.0,
    rz_deg: float = 0.0,
    matrix_data: Sequence[float] | None = None,
    translation_in_mm: bool = True,
) -> Any:
    """Create a 4x4 Inventor COM ``Matrix`` converting external ``mm``/``deg`` to ``cm``/``rad``.

    Inventor ``Matrix`` stores lengths in centimeters (``cm = mm / 10.0``) in column 4:
    ``[r11, r12, r13, tx_cm, r21, r22, r23, ty_cm, r31, r32, r33, tz_cm, 0, 0, 0, 1]``.
    """
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application does not expose TransientGeometry.")

    matrix = tg.CreateMatrix()
    set_id = getattr(matrix, "SetToIdentity", None)
    if callable(set_id):
        set_id()

    if matrix_data is not None:
        vals = [float(_require_finite(f"matrix_data[{i}]", v)) for i, v in enumerate(matrix_data)]
        if len(vals) != 16:
            raise ValueError(f"matrix_data must contain exactly 16 finite floats; got {len(vals)}.")
        if translation_in_mm:
            # Convert translation column entries (indices 3, 7, 11) from mm -> cm (mm / 10.0)
            vals[3] = mm_to_cm(vals[3])
            vals[7] = mm_to_cm(vals[7])
            vals[11] = mm_to_cm(vals[11])
        put_fn = getattr(matrix, "PutMatrixData", None)
        if callable(put_fn):
            put_fn(vals)
            return matrix
        # Fallback: SetCoordinateSystem / Cell assignment
        set_cs = getattr(matrix, "SetCoordinateSystem", None)
        if callable(set_cs):
            origin = tg.CreatePoint(vals[3], vals[7], vals[11])
            x_vec = tg.CreateVector(vals[0], vals[4], vals[8])
            y_vec = tg.CreateVector(vals[1], vals[5], vals[9])
            z_vec = tg.CreateVector(vals[2], vals[6], vals[10])
            set_cs(origin, x_vec, y_vec, z_vec)
            return matrix
        for row in range(1, 5):
            for col in range(1, 5):
                matrix.Cell[row, col] = vals[(row - 1) * 4 + (col - 1)]
        return matrix

    # Convert external MMGS translation coordinates mm -> internal Inventor cm (mm / 10.0)
    tx_cm = mm_to_cm(_require_finite("x_mm", x_mm))
    ty_cm = mm_to_cm(_require_finite("y_mm", y_mm))
    tz_cm = mm_to_cm(_require_finite("z_mm", z_mm))

    rx = _require_finite("rx_deg", rx_deg)
    ry = _require_finite("ry_deg", ry_deg)
    rz = _require_finite("rz_deg", rz_deg)

    if abs(rx) <= 1e-12 and abs(ry) <= 1e-12 and abs(rz) <= 1e-12:
        set_trans = getattr(matrix, "SetTranslation", None)
        create_vec = getattr(tg, "CreateVector", None)
        if callable(set_trans) and callable(create_vec):
            set_trans(create_vec(tx_cm, ty_cm, tz_cm), False)
            return matrix
        vals = [
            1.0, 0.0, 0.0, tx_cm,
            0.0, 1.0, 0.0, ty_cm,
            0.0, 0.0, 1.0, tz_cm,
            0.0, 0.0, 0.0, 1.0,
        ]
        put_fn = getattr(matrix, "PutMatrixData", None)
        if callable(put_fn):
            put_fn(vals)
            return matrix
        return matrix

    rot = _euler_xyz_rotation_matrix(rx, ry, rz)
    set_cs = getattr(matrix, "SetCoordinateSystem", None)
    create_pt = getattr(tg, "CreatePoint", None)
    create_vec = getattr(tg, "CreateVector", None)
    if callable(set_cs) and callable(create_pt) and callable(create_vec):
        origin = create_pt(tx_cm, ty_cm, tz_cm)
        x_axis = create_vec(rot[0][0], rot[1][0], rot[2][0])
        y_axis = create_vec(rot[0][1], rot[1][1], rot[2][1])
        z_axis = create_vec(rot[0][2], rot[1][2], rot[2][2])
        set_cs(origin, x_axis, y_axis, z_axis)
        return matrix

    vals = [
        rot[0][0], rot[0][1], rot[0][2], tx_cm,
        rot[1][0], rot[1][1], rot[1][2], ty_cm,
        rot[2][0], rot[2][1], rot[2][2], tz_cm,
        0.0, 0.0, 0.0, 1.0,
    ]
    put_fn = getattr(matrix, "PutMatrixData", None)
    if callable(put_fn):
        put_fn(vals)
    return matrix


def read_occurrence_transform_mm(occurrence: Any) -> dict[str, Any]:
    """Read an occurrence's 4x4 transformation converting internal ``cm`` translation to ``mm``."""
    mat = getattr(occurrence, "Transformation", None)
    if mat is None:
        return {"translation_mm": None, "matrix_4x4_mm": None}

    translation_mm: list[float] | None = None
    trans_vec = getattr(mat, "Translation", None)
    if trans_vec is not None:
        translation_mm = _point_cm_to_mm(trans_vec)

    matrix_rows: list[list[float]] | None = None
    get_data = getattr(mat, "GetMatrixData", None)
    raw_cells: list[float] | None = None
    if callable(get_data):
        try:
            res = get_data()
            if isinstance(res, (list, tuple)) and len(res) == 16:
                raw_cells = [float(v) for v in res]
        except TypeError:
            pass
        except Exception:
            pass

    if raw_cells is None:
        cell_fn = getattr(mat, "Cell", None)
        if callable(cell_fn):
            try:
                raw_cells = [
                    float(cell_fn(r, c))
                    for r in range(1, 5)
                    for c in range(1, 5)
                ]
            except Exception:
                raw_cells = None

    if raw_cells is not None and len(raw_cells) == 16:
        # Convert column-4 translations (indices 3, 7, 11) from internal cm -> mm
        tx_mm = _round(cm_to_mm(raw_cells[3]), 6) or 0.0
        ty_mm = _round(cm_to_mm(raw_cells[7]), 6) or 0.0
        tz_mm = _round(cm_to_mm(raw_cells[11]), 6) or 0.0
        if translation_mm is None:
            translation_mm = [tx_mm, ty_mm, tz_mm]
        cells_mm = list(raw_cells)
        cells_mm[3], cells_mm[7], cells_mm[11] = tx_mm, ty_mm, tz_mm
        matrix_rows = [
            [_round(cells_mm[r * 4 + c], 6) or 0.0 for c in range(4)]
            for r in range(4)
        ]

    return {
        "translation_mm": translation_mm,
        "matrix_4x4_mm": matrix_rows,
    }


# ---------------------------------------------------------------------------
# 3. Component Insertion, Lookup, Inspection & Lifecycle Management
# ---------------------------------------------------------------------------


def _occurrence_referenced_doc(occurrence: Any) -> Any | None:
    desc = getattr(occurrence, "ReferencedDocumentDescriptor", None)
    if desc is not None:
        ref_doc = getattr(desc, "ReferencedDocument", None)
        if ref_doc is not None:
            return ref_doc
    defn = getattr(occurrence, "Definition", None)
    if defn is not None:
        doc = getattr(defn, "Document", None)
        if doc is not None:
            return doc
    return None


def _occurrence_path(occurrence: Any) -> str:
    desc = getattr(occurrence, "ReferencedDocumentDescriptor", None)
    if desc is not None:
        full_name = getattr(desc, "FullDocumentName", None)
        if full_name:
            return str(full_name)
    ref_doc = _occurrence_referenced_doc(occurrence)
    if ref_doc is not None:
        full_name = getattr(ref_doc, "FullFileName", None)
        if full_name:
            return str(full_name)
    file_desc = getattr(occurrence, "ReferencedFileDescriptor", None)
    if file_desc is not None:
        full_name = getattr(file_desc, "FullFileName", None)
        if full_name:
            return str(full_name)
    return ""


def summarize_occurrence(occurrence: Any, *, depth: int = 0) -> dict[str, Any]:
    """Serialize an Inventor ``ComponentOccurrence`` into an audit-ready MMGS dict."""
    doc_type_code = getattr(occurrence, "DefinitionDocumentType", None)
    if doc_type_code is None:
        ref_doc = _occurrence_referenced_doc(occurrence)
        doc_type_code = getattr(ref_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)) if ref_doc is not None else int(DocumentTypeEnum.kUnknownDocumentObject)
    try:
        doc_type_int = int(doc_type_code)
    except (TypeError, ValueError):
        doc_type_int = int(DocumentTypeEnum.kUnknownDocumentObject)

    bom_code = getattr(occurrence, "BOMStructure", None)
    bom_label = bom_structure_name(int(bom_code)) if bom_code is not None else None

    cons = getattr(occurrence, "Constraints", None)
    con_count = int(getattr(cons, "Count", 0) or 0) if cons is not None else 0

    sub_occs = getattr(occurrence, "SubOccurrences", None)
    sub_count = int(getattr(sub_occs, "Count", 0) or 0) if sub_occs is not None else 0

    transform = read_occurrence_transform_mm(occurrence)
    bbox = _box_cm_to_mm(getattr(occurrence, "RangeBox", None))
    health_code, health_label = _safe_health(occurrence)

    return {
        "name": str(getattr(occurrence, "Name", "") or ""),
        "path": _occurrence_path(occurrence),
        "document_type": document_type_name(doc_type_int),
        "grounded": bool(getattr(occurrence, "Grounded", False)),
        "suppressed": bool(getattr(occurrence, "Suppressed", False)),
        "visible": bool(getattr(occurrence, "Visible", True)),
        "bom_structure": bom_label,
        "translation_mm": transform["translation_mm"],
        "bounding_box_mm": bbox,
        "constraint_count": con_count,
        "sub_occurrence_count": sub_count,
        "depth": int(depth),
        "health_status_code": health_code,
        "health_status": health_label,
    }


def _iter_occurrences(
    occurrences_col: Any,
    *,
    top_level_only: bool = True,
    depth: int = 0,
) -> list[tuple[Any, int]]:
    items: list[tuple[Any, int]] = []
    if occurrences_col is None:
        return items
    for _idx, occ in iter_com_collection(occurrences_col):
        items.append((occ, depth))
        if not top_level_only:
            sub = getattr(occ, "SubOccurrences", None)
            if sub is not None and int(getattr(sub, "Count", 0) or 0) > 0:
                items.extend(_iter_occurrences(sub, top_level_only=False, depth=depth + 1))
    return items


def get_components(
    asm_doc: Any,
    *,
    top_level_only: bool = True,
    include_suppressed: bool = True,
) -> list[dict[str, Any]]:
    """List component occurrences in an AssemblyDocument (1:1 parity with ``sw_assembly.get_components``)."""
    _doc, comp_def = get_active_assembly_document(None, doc=asm_doc)
    occ_col = getattr(comp_def, "Occurrences", None)
    rows: list[dict[str, Any]] = []
    for occ, depth in _iter_occurrences(occ_col, top_level_only=top_level_only, depth=0):
        if not include_suppressed and bool(getattr(occ, "Suppressed", False)):
            continue
        rows.append(summarize_occurrence(occ, depth=depth))
    return rows


list_occurrences = get_components


def find_component_by_name(
    asm_doc: Any,
    keyword: str,
    *,
    top_level_only: bool = True,
    case_sensitive: bool = False,
) -> Any:
    """Locate a ``ComponentOccurrence`` by exact name or substring keyword (1:1 parity with ``sw_assembly``)."""
    needle_raw = str(keyword or "").strip()
    if not needle_raw:
        raise ValueError("component keyword cannot be empty.")

    _doc, comp_def = get_active_assembly_document(None, doc=asm_doc)
    occ_col = getattr(comp_def, "Occurrences", None)
    all_occs = _iter_occurrences(occ_col, top_level_only=top_level_only, depth=0)

    needle = needle_raw if case_sensitive else needle_raw.lower()
    available: list[str] = []
    partial_match = None

    for occ, _depth in all_occs:
        name = str(getattr(occ, "Name", "") or "")
        available.append(name)
        haystack = name if case_sensitive else name.lower()
        if haystack == needle:
            return occ
        if partial_match is None and needle in haystack:
            partial_match = occ

    if partial_match is not None:
        return partial_match

    raise LookupError(
        f"Component occurrence not found matching '{needle_raw}'. Available occurrences: {available}"
    )


def add_component(
    app: Any,
    asm_doc: Any,
    part_path: str | Path,
    *,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    rx_deg: float = 0.0,
    ry_deg: float = 0.0,
    rz_deg: float = 0.0,
    matrix_data: Sequence[float] | None = None,
    grounded: bool | None = None,
    name: str | None = None,
    fit_view: bool = False,
) -> tuple[Any, dict[str, Any]]:
    """Insert a part (.ipt) or subassembly (.iam) into the assembly at a 4x4 transform (mm/deg -> cm/rad)."""
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    resolved = Path(os.path.expandvars(str(part_path))).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Component file not found: {resolved}")

    matrix = build_matrix(
        app,
        x_mm=x_mm,
        y_mm=y_mm,
        z_mm=z_mm,
        rx_deg=rx_deg,
        ry_deg=ry_deg,
        rz_deg=rz_deg,
        matrix_data=matrix_data,
        translation_in_mm=True,
    )

    with silent_operation(app), inventor_transaction(app, doc, f"Add Component: {resolved.name}"):
        occ = comp_def.Occurrences.Add(str(resolved), matrix)
        if occ is None:
            raise RuntimeError(f"ComponentOccurrences.Add returned None for '{resolved}'.")
        if grounded is not None:
            occ.Grounded = bool(grounded)
        if name and str(name).strip():
            _set_name_safe(occ, name)

    verification = update_and_verify_assembly(doc)
    if fit_view:
        fit_active_view(app)

    summary = summarize_occurrence(occ)
    return occ, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "action": "add_component",
        "component": summary,
        "requested_position_mm": [_round(x_mm), _round(y_mm), _round(z_mm)],
        "requested_rotation_deg": [_round(rx_deg), _round(ry_deg), _round(rz_deg)],
        "occurrence_count": verification["occurrence_count"],
        "verification": verification,
    }


def set_component_grounded(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
    *,
    grounded: bool = True,
) -> dict[str, Any]:
    """Ground (fix) or unground (float) a component occurrence (1:1 parity with ``solidworks_set_component_fixed``)."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)

    with inventor_transaction(app, doc, f"{'Ground' if grounded else 'Unground'} Component"):
        occ.Grounded = bool(grounded)

    verification = update_and_verify_assembly(doc)
    actual = bool(getattr(occ, "Grounded", False))
    verified = actual == bool(grounded)
    return {
        "ok": verified and verification["ok"],
        "status": "pass" if (verified and verification["ok"]) else "fail",
        "action": "ground" if grounded else "unground",
        "grounded": actual,
        "requested_grounded": bool(grounded),
        "readback_verified": verified,
        "component": summarize_occurrence(occ),
        "verification": verification,
    }


def suppress_component(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
    *,
    skip_document_save: bool = True,
) -> dict[str, Any]:
    """Suppress a component occurrence in the assembly (1:1 parity with ``sw_assembly.suppress_component``)."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)

    with silent_operation(app), inventor_transaction(app, doc, f"Suppress Component: {component_keyword}"):
        try:
            occ.Suppress(bool(skip_document_save))
        except TypeError:
            occ.Suppress()

    verification = update_and_verify_assembly(doc)
    actual = bool(getattr(occ, "Suppressed", False))
    return {
        "ok": actual and verification["ok"],
        "status": "pass" if (actual and verification["ok"]) else "fail",
        "action": "suppress",
        "suppressed": actual,
        "component": summarize_occurrence(occ),
        "verification": verification,
    }


def unsuppress_component(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
) -> dict[str, Any]:
    """Unsuppress a component occurrence in the assembly (1:1 parity with ``sw_assembly.unsuppress_component``)."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)

    with silent_operation(app), inventor_transaction(app, doc, f"Unsuppress Component: {component_keyword}"):
        occ.Unsuppress()

    verification = update_and_verify_assembly(doc)
    actual = bool(getattr(occ, "Suppressed", False))
    return {
        "ok": (not actual) and verification["ok"],
        "status": "pass" if ((not actual) and verification["ok"]) else "fail",
        "action": "unsuppress",
        "suppressed": actual,
        "component": summarize_occurrence(occ),
        "verification": verification,
    }


def replace_component(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
    new_part_path: str | Path,
    *,
    replace_all: bool = False,
) -> dict[str, Any]:
    """Replace an assembly occurrence with another part/subassembly file (1:1 parity with ``sw_assembly``)."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)
    resolved = Path(os.path.expandvars(str(new_part_path))).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Replacement component file not found: {resolved}")

    old_name = str(getattr(occ, "Name", "") or "")
    old_path = _occurrence_path(occ)

    with silent_operation(app), inventor_transaction(app, doc, f"Replace Component: {old_name}"):
        occ.Replace(str(resolved), bool(replace_all))

    verification = update_and_verify_assembly(doc)
    return {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "action": "replace",
        "old_name": old_name,
        "old_path": old_path,
        "new_path": str(resolved),
        "replace_all": bool(replace_all),
        "component": summarize_occurrence(occ),
        "verification": verification,
    }


def delete_component(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
) -> dict[str, Any]:
    """Delete a component occurrence from the active assembly inside a transaction."""
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)
    deleted_name = str(getattr(occ, "Name", "") or "")
    before_count = int(getattr(comp_def.Occurrences, "Count", 0) or 0)

    with inventor_transaction(app, doc, f"Delete Component: {deleted_name}"):
        occ.Delete()

    verification = update_and_verify_assembly(doc)
    after_count = int(getattr(comp_def.Occurrences, "Count", 0) or 0)
    return {
        "ok": verification["ok"] and after_count < before_count,
        "status": "pass" if (verification["ok"] and after_count < before_count) else "warn",
        "action": "delete",
        "deleted_component": deleted_name,
        "occurrence_count_before": before_count,
        "occurrence_count_after": after_count,
        "verification": verification,
    }


def set_component_transform(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
    *,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    rx_deg: float = 0.0,
    ry_deg: float = 0.0,
    rz_deg: float = 0.0,
    matrix_data: Sequence[float] | None = None,
    ignore_constraints: bool = False,
) -> dict[str, Any]:
    """Update an occurrence's 4x4 transformation (mm/deg -> cm/rad) and verify readback."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ = find_component_by_name(doc, component_keyword)
    matrix = build_matrix(
        app,
        x_mm=x_mm,
        y_mm=y_mm,
        z_mm=z_mm,
        rx_deg=rx_deg,
        ry_deg=ry_deg,
        rz_deg=rz_deg,
        matrix_data=matrix_data,
        translation_in_mm=True,
    )

    with inventor_transaction(app, doc, f"Transform Component: {getattr(occ, 'Name', component_keyword)}"):
        set_without = getattr(occ, "SetTransformWithoutConstraints", None)
        if ignore_constraints and callable(set_without):
            set_without(matrix)
        else:
            occ.Transformation = matrix

    verification = update_and_verify_assembly(doc)
    return {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "action": "transform",
        "requested_position_mm": [_round(x_mm), _round(y_mm), _round(z_mm)],
        "requested_rotation_deg": [_round(rx_deg), _round(ry_deg), _round(rz_deg)],
        "component": summarize_occurrence(occ),
        "verification": verification,
    }


# ---------------------------------------------------------------------------
# 4. Deterministic Geometry Proxy & Entity Resolution (CreateGeometryProxy)
# ---------------------------------------------------------------------------


def create_geometry_proxy(occurrence: Any, native_entity: Any) -> Any:
    """Map a part-level native entity into assembly context via ``CreateGeometryProxy``.

    1-to-1 Inventor equivalent of SolidWorks ``IComponent2.GetCorresponding(entity)``.
    Handles Inventor's COM ``CreateGeometryProxy(Geometry[in], Result[out])`` signature
    transparently across pywin32 (single-arg return or BYREF VARIANT) and mocked tests.
    """
    if occurrence is None:
        return native_entity
    if native_entity is None:
        raise ValueError("native_entity cannot be None when creating a geometry proxy.")

    create_fn = getattr(occurrence, "CreateGeometryProxy", None)
    if not callable(create_fn):
        raise RuntimeError(
            f"Occurrence '{getattr(occurrence, 'Name', '')}' does not expose CreateGeometryProxy."
        )

    proxy = None
    # Pattern 1: pywin32 late-binding turns single [out] arg into return value
    try:
        res = create_fn(native_entity)
        if isinstance(res, tuple):
            proxy = res[-1] if res else None
        else:
            proxy = res
    except TypeError:
        proxy = None

    # Pattern 2: explicit pythoncom VT_BYREF | VT_DISPATCH VARIANT
    if proxy is None:
        try:
            import pythoncom  # type: ignore[import-untyped]
            import win32com.client as win32  # type: ignore[import-untyped]

            out_var = win32.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_DISPATCH, None)
            res = create_fn(native_entity, out_var)
            if out_var.value is not None:
                proxy = out_var.value
            elif isinstance(res, tuple) and res:
                proxy = res[-1]
            elif res is not None:
                proxy = res
        except Exception:
            pass

    if proxy is None:
        occ_name = str(getattr(occurrence, "Name", "") or "")
        raise RuntimeError(
            f"CreateGeometryProxy returned None for occurrence '{occ_name}'."
        )
    return proxy


def find_largest_cylinder_face(
    occurrence: Any,
    *,
    min_radius_mm: float = 0.0,
    max_radius_mm: float | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Locate the largest-area cylindrical B-Rep face on an occurrence within [min, max] mm.

    1-to-1 parity with ``sw_assembly.find_largest_cylinder_face`` (using MMGS ``mm``).
    Returns ``(face_proxy, descriptor_dict)``.
    """
    min_r = _require_finite("min_radius_mm", min_radius_mm)
    if min_r < 0.0:
        raise ValueError(f"min_radius_mm must be >= 0; got {min_r}")
    max_r = float("inf") if max_radius_mm is None else _require_finite("max_radius_mm", max_radius_mm)
    if max_r < min_r:
        raise ValueError(f"max_radius_mm ({max_r}) must be >= min_radius_mm ({min_r}).")

    comp_def = getattr(occurrence, "Definition", None)
    if comp_def is None:
        raise RuntimeError(
            f"Occurrence '{getattr(occurrence, 'Name', '')}' has no accessible Definition."
        )
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        raise RuntimeError(
            f"Occurrence '{getattr(occurrence, 'Name', '')}' Definition has no SurfaceBodies."
        )

    best_face = None
    best_desc: dict[str, Any] | None = None
    best_area = -1.0

    for b_idx, body in iter_com_collection(bodies_col):
        faces_col = getattr(body, "Faces", None)
        if faces_col is None:
            continue
        for f_idx, face in iter_com_collection(faces_col):
            raw_st = getattr(face, "SurfaceType", int(SurfaceTypeEnum.kUnknownSurface))
            try:
                if int(raw_st) != int(SurfaceTypeEnum.kCylinderSurface):
                    continue
            except (TypeError, ValueError):
                continue

            desc = describe_face(face, body_index=b_idx, face_index=f_idx)
            radius_mm = desc.get("radius_mm")
            if radius_mm is None:
                continue
            if float(radius_mm) < min_r - 1e-6 or float(radius_mm) > max_r + 1e-6:
                continue
            area_mm2 = float(desc.get("area_mm2") or 0.0)
            if area_mm2 > best_area:
                best_area = area_mm2
                best_face = face
                best_desc = desc

    if best_face is None or best_desc is None:
        occ_name = str(getattr(occurrence, "Name", "") or "")
        raise LookupError(
            f"No cylindrical face found on occurrence '{occ_name}' with radius_mm in [{min_r}, {max_r}]."
        )

    proxy = create_geometry_proxy(occurrence, best_face)
    meta = {k: v for k, v in best_desc.items() if k not in {"face", "body"}}
    meta["occurrence"] = str(getattr(occurrence, "Name", "") or "")
    return proxy, meta


def _resolve_work_point(comp_def: Any, point_ref: str | int = 1) -> Any:
    work_points = getattr(comp_def, "WorkPoints", None)
    if work_points is None:
        raise RuntimeError("ComponentDefinition does not expose WorkPoints.")
    if isinstance(point_ref, int) and not isinstance(point_ref, bool):
        return get_com_item(work_points, point_ref)
    target = str(point_ref or "").strip().lower()
    if target in {"origin", "center point", "centerpoint"}:
        return get_com_item(work_points, 1)
    for _idx, wp in iter_com_collection(work_points):
        if str(getattr(wp, "Name", "") or "").strip().lower() == target:
            return wp
    raise LookupError(f"WorkPoint '{point_ref}' not found.")


def resolve_occurrence_entity(
    asm_doc: Any,
    component_keyword: str | None,
    entity_ref: Any,
) -> tuple[Any, Any | None, dict[str, Any]]:
    """Resolve an assembly-context geometry proxy from an occurrence (or assembly root).

    Supported ``entity_ref`` forms:
    - String plane/axis name: ``"XY"``, ``"XZ"``, ``"YZ"``, ``"Front Plane"``, ``"Top Plane"``,
      ``"Right Plane"``, ``"X"``, ``"Y"``, ``"Z"``, or any named ``WorkPlane`` / ``WorkAxis``.
    - Dict specification with ``kind`` in:
      * ``"work_plane"`` / ``"plane"``: ``{"kind": "plane", "name": "XY"}``
      * ``"work_axis"`` / ``"axis"``: ``{"kind": "axis", "name": "Z"}``
      * ``"work_point"`` / ``"point"``: ``{"kind": "point", "name": "Center Point"}``
      * ``"face"``: ``{"kind": "face", "face_spec": {...}}`` or ``{"kind": "face", "face_index": 1}``
        or ``{"kind": "face", "semantic_ref": {...}}`` (with optional ``"pick_largest": True``)
      * ``"cylinder"``: ``{"kind": "cylinder", "min_radius_mm": 0, "max_radius_mm": 25}``
      * ``"edge"``: ``{"kind": "edge", "edge_spec": {...}}`` or ``{"kind": "edge", "edge_index": 1}``
    - Direct COM proxy / entity object passthrough.

    Returns ``(assembly_entity_proxy, occurrence_or_None, metadata_dict)``.
    """
    doc, asm_comp_def = get_active_assembly_document(None, doc=asm_doc)

    occurrence: Any | None = None
    if component_keyword is not None and str(component_keyword).strip():
        kw = str(component_keyword).strip()
        if kw.lower() not in {"assembly", "root", "__assembly__"}:
            occurrence = find_component_by_name(doc, kw)

    target_comp_def = getattr(occurrence, "Definition", None) if occurrence is not None else asm_comp_def
    if target_comp_def is None:
        raise RuntimeError(
            f"Occurrence '{getattr(occurrence, 'Name', '')}' has no accessible ComponentDefinition."
        )
    target_doc = _occurrence_referenced_doc(occurrence) if occurrence is not None else doc
    occ_label = str(getattr(occurrence, "Name", "") or "AssemblyRoot") if occurrence is not None else "AssemblyRoot"

    # Direct COM object passthrough
    if entity_ref is not None and not isinstance(entity_ref, (str, int, Mapping)):
        proxy = create_geometry_proxy(occurrence, entity_ref) if occurrence is not None else entity_ref
        return proxy, occurrence, {"occurrence": occ_label, "kind": "direct_entity"}

    # String shorthand: auto-detect WorkPlane vs WorkAxis
    if isinstance(entity_ref, str):
        token = entity_ref.strip()
        low = token.lower()
        if low in ORIGIN_WORK_AXIS_INDEX or low.endswith(" axis"):
            native = resolve_work_axis(target_comp_def, token)
            proxy = create_geometry_proxy(occurrence, native)
            return proxy, occurrence, {
                "occurrence": occ_label,
                "kind": "work_axis",
                "name": str(getattr(native, "Name", token) or token),
            }
        try:
            native = resolve_work_plane(target_comp_def, token)
            proxy = create_geometry_proxy(occurrence, native)
            return proxy, occurrence, {
                "occurrence": occ_label,
                "kind": "work_plane",
                "name": str(getattr(native, "Name", token) or token),
            }
        except ValueError:
            native = resolve_work_axis(target_comp_def, token)
            proxy = create_geometry_proxy(occurrence, native)
            return proxy, occurrence, {
                "occurrence": occ_label,
                "kind": "work_axis",
                "name": str(getattr(native, "Name", token) or token),
            }

    if not isinstance(entity_ref, Mapping):
        raise ValueError(f"Unsupported entity_ref format: {entity_ref!r}")

    kind = str(entity_ref.get("kind", "") or "").strip().lower()
    if not kind:
        if "face_spec" in entity_ref or "face_index" in entity_ref:
            kind = "face"
        elif "edge_spec" in entity_ref or "edge_index" in entity_ref:
            kind = "edge"
        elif "min_radius_mm" in entity_ref or "max_radius_mm" in entity_ref:
            kind = "cylinder"
        elif "plane" in entity_ref:
            kind = "work_plane"
        elif "axis" in entity_ref:
            kind = "work_axis"
        else:
            raise ValueError(f"entity_ref mapping must specify 'kind': {dict(entity_ref)!r}")

    if kind in {"work_plane", "plane"}:
        plane_name = entity_ref.get("name", entity_ref.get("plane", "XY"))
        native = resolve_work_plane(target_comp_def, plane_name)
        proxy = create_geometry_proxy(occurrence, native)
        return proxy, occurrence, {
            "occurrence": occ_label,
            "kind": "work_plane",
            "name": str(getattr(native, "Name", plane_name) or plane_name),
        }

    if kind in {"work_axis", "axis"}:
        axis_name = entity_ref.get("name", entity_ref.get("axis", "Z"))
        native = resolve_work_axis(target_comp_def, axis_name)
        proxy = create_geometry_proxy(occurrence, native)
        return proxy, occurrence, {
            "occurrence": occ_label,
            "kind": "work_axis",
            "name": str(getattr(native, "Name", axis_name) or axis_name),
        }

    if kind in {"work_point", "point"}:
        point_name = entity_ref.get("name", entity_ref.get("point", 1))
        native = _resolve_work_point(target_comp_def, point_name)
        proxy = create_geometry_proxy(occurrence, native)
        return proxy, occurrence, {
            "occurrence": occ_label,
            "kind": "work_point",
            "name": str(getattr(native, "Name", point_name) or str(point_name)),
        }

    if kind == "cylinder":
        if occurrence is None:
            raise ValueError("Cylinder face resolution requires a target component_keyword.")
        proxy, meta = find_largest_cylinder_face(
            occurrence,
            min_radius_mm=float(entity_ref.get("min_radius_mm", 0.0)),
            max_radius_mm=entity_ref.get("max_radius_mm"),
        )
        return proxy, occurrence, {"occurrence": occ_label, "kind": "cylinder", **meta}

    if kind == "face":
        if target_doc is None:
            raise RuntimeError(f"Cannot inspect B-Rep faces on '{occ_label}': referenced document is unavailable.")
        descriptors, _errs = iter_model_faces(target_doc, body_index=entity_ref.get("body_index"))
        if "semantic_ref" in entity_ref:
            ref_dict = entity_ref["semantic_ref"]
            sref = (
                ref_dict
                if isinstance(ref_dict, SemanticEntityReference)
                else SemanticEntityReference(
                    entity_type=str(ref_dict.get("entity_type", "face")),
                    feature_name=ref_dict.get("feature_name"),
                    geometry_signature=ref_dict.get("geometry_signature"),
                )
            )
            res = resolve_semantic_reference(sref, descriptors)
            if res["status"] != "resolved":
                raise LookupError(f"Semantic face reference did not uniquely resolve on '{occ_label}': {res}")
            matched_desc = next(
                d for d in descriptors if d.get("entity_id") == res["entity"].get("entity_id")
            )
            native = matched_desc["face"]
        elif "face_index" in entity_ref:
            target_idx = int(entity_ref["face_index"])
            matches = [d for d in descriptors if int(d.get("face_index", 0)) == target_idx]
            if not matches:
                raise LookupError(f"Face index {target_idx} not found on '{occ_label}'.")
            matched_desc = matches[0]
            native = matched_desc["face"]
        else:
            spec = dict(entity_ref.get("face_spec") or {})
            matched, rejected = filter_faces(descriptors, **spec)
            if not matched:
                raise LookupError(
                    f"No face matched face_spec={spec!r} on '{occ_label}'. Rejected sample: {rejected[:5]}"
                )
            if len(matched) > 1:
                if bool(entity_ref.get("pick_largest", False)):
                    matched.sort(key=lambda d: float(d.get("area_mm2") or 0.0), reverse=True)
                else:
                    raise ValueError(
                        f"Ambiguous face_spec={spec!r} on '{occ_label}': matched {len(matched)} faces. "
                        "Narrow filters or pass pick_largest=True."
                    )
            matched_desc = matched[0]
            native = matched_desc["face"]

        proxy = create_geometry_proxy(occurrence, native)
        meta = {k: v for k, v in matched_desc.items() if k not in {"face", "body"}}
        return proxy, occurrence, {"occurrence": occ_label, "kind": "face", **meta}

    if kind == "edge":
        if target_doc is None:
            raise RuntimeError(f"Cannot inspect B-Rep edges on '{occ_label}': referenced document is unavailable.")
        descriptors, _errs = iter_model_edges(target_doc, body_index=entity_ref.get("body_index"))
        if "edge_index" in entity_ref:
            target_idx = int(entity_ref["edge_index"])
            matches = [d for d in descriptors if int(d.get("edge_index", 0)) == target_idx]
            if not matches:
                raise LookupError(f"Edge index {target_idx} not found on '{occ_label}'.")
            matched_desc = matches[0]
            native = matched_desc["edge"]
        else:
            spec = dict(entity_ref.get("edge_spec") or {})
            matched, rejected = filter_edges(descriptors, **spec)
            if not matched:
                raise LookupError(
                    f"No edge matched edge_spec={spec!r} on '{occ_label}'. Rejected sample: {rejected[:5]}"
                )
            if len(matched) > 1:
                if bool(entity_ref.get("pick_largest", False)):
                    matched.sort(key=lambda d: float(d.get("length_mm") or 0.0), reverse=True)
                else:
                    raise ValueError(
                        f"Ambiguous edge_spec={spec!r} on '{occ_label}': matched {len(matched)} edges. "
                        "Narrow filters or pass pick_largest=True."
                    )
            matched_desc = matched[0]
            native = matched_desc["edge"]

        proxy = create_geometry_proxy(occurrence, native)
        meta = {k: v for k, v in matched_desc.items() if k not in {"edge", "body"}}
        return proxy, occurrence, {"occurrence": occ_label, "kind": "edge", **meta}

    raise ValueError(
        f"Unsupported entity_ref kind '{kind}'. Expected: work_plane, work_axis, work_point, face, cylinder, or edge."
    )


# ---------------------------------------------------------------------------
# 5. Native Assembly Constraints (Mate, Flush, Insert, Angle, Tangent, Gear)
# ---------------------------------------------------------------------------


def _read_param_mm(param_or_val: Any) -> float | None:
    if param_or_val is None:
        return None
    raw = getattr(param_or_val, "Value", param_or_val)
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    # Internal Inventor length parameter Value is in cm -> mm
    return _round(cm_to_mm(num), 6)


def _read_param_deg(param_or_val: Any) -> float | None:
    if param_or_val is None:
        return None
    raw = getattr(param_or_val, "Value", param_or_val)
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    # Internal Inventor angle parameter Value is in rad -> deg
    return _round(rad_to_deg(num), 6)


def _summarize_constraint(con: Any) -> dict[str, Any]:
    raw_type = getattr(con, "Type", None)
    type_code = int(raw_type) if raw_type is not None else None
    type_label = constraint_object_type_name(type_code) if type_code is not None else "constraint"
    health_code, health_label = _safe_health(con)
    occ1 = getattr(con, "OccurrenceOne", None)
    occ2 = getattr(con, "OccurrenceTwo", None)

    row: dict[str, Any] = {
        "name": str(getattr(con, "Name", "") or ""),
        "constraint_type": type_label,
        "object_type_code": type_code,
        "suppressed": bool(getattr(con, "Suppressed", False)),
        "health_status_code": health_code,
        "health_status": health_label,
        "occurrence_one": str(getattr(occ1, "Name", "") or "") if occ1 is not None else None,
        "occurrence_two": str(getattr(occ2, "Name", "") or "") if occ2 is not None else None,
    }
    if hasattr(con, "Offset"):
        row["offset_mm"] = _read_param_mm(getattr(con, "Offset", None))
    if hasattr(con, "Distance"):
        row["distance_mm"] = _read_param_mm(getattr(con, "Distance", None))
    if hasattr(con, "Angle"):
        row["angle_deg"] = _read_param_deg(getattr(con, "Angle", None))
    if hasattr(con, "AxesOpposed"):
        row["axes_opposed"] = bool(getattr(con, "AxesOpposed", False))
    if hasattr(con, "LockRotation"):
        row["lock_rotation"] = bool(getattr(con, "LockRotation", False))
    if hasattr(con, "InsideTangency"):
        row["inside_tangency"] = bool(getattr(con, "InsideTangency", False))
    if hasattr(con, "Ratio"):
        raw_ratio = getattr(con, "Ratio", None)
        row["ratio"] = _round(getattr(raw_ratio, "Value", raw_ratio), 6)
    return row


def _resolve_inferred(inferred: str | int) -> int:
    if isinstance(inferred, int) and not isinstance(inferred, bool):
        return inferred
    key = str(inferred or "none").strip().lower()
    if key not in _INFERRED_TYPE_MAP:
        raise ValueError(
            f"Unsupported inferred type '{inferred}'. Expected one of: {sorted(_INFERRED_TYPE_MAP)}"
        )
    return _INFERRED_TYPE_MAP[key]


def add_mate_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str | None,
    entity_a: Any,
    component_b: str | None,
    entity_b: Any,
    *,
    offset_mm: float = 0.0,
    inferred_a: str | int = "none",
    inferred_b: str | int = "none",
    solution_type: str | int | None = None,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``MateConstraint`` (coincident, offset distance, or axis-to-axis concentric).

    Converts external ``offset_mm`` (mm) to Inventor internal ``cm`` (``mm / 10.0``).
    """
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    # Convert external MMGS mm -> internal Inventor cm (mm / 10.0)
    offset_cm = mm_to_cm(_require_finite("offset_mm", offset_mm))
    inf_a = _resolve_inferred(inferred_a)
    inf_b = _resolve_inferred(inferred_b)

    sol_code: int | None = None
    if solution_type is not None:
        if isinstance(solution_type, int) and not isinstance(solution_type, bool):
            sol_code = solution_type
        else:
            skey = str(solution_type).strip().lower()
            if skey not in _MATE_SOLUTION_MAP:
                raise ValueError(
                    f"Unsupported mate solution_type '{solution_type}'. Expected: opposed, aligned, undirected."
                )
            sol_code = _MATE_SOLUTION_MAP[skey]

    with inventor_transaction(app, doc, name or "Add Mate Constraint"):
        add_mate2 = getattr(comp_def.Constraints, "AddMateConstraint2", None)
        if sol_code is not None and callable(add_mate2):
            con = add_mate2(proxy_a, proxy_b, offset_cm, inf_a, inf_b, sol_code)
        else:
            con = comp_def.Constraints.AddMateConstraint(proxy_a, proxy_b, offset_cm, inf_a, inf_b)
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddMateConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "mate",
        "constraint_name": actual_name,
        "offset_mm": _round(offset_mm, 6),
        "entity_a": meta_a,
        "entity_b": meta_b,
        "constraint": con_summary,
        "verification": verification,
    }


def add_flush_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str | None,
    entity_a: Any,
    component_b: str | None,
    entity_b: Any,
    *,
    offset_mm: float = 0.0,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``FlushConstraint`` aligning planar normals in the same direction (mm -> cm)."""
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    # Convert external MMGS mm -> internal Inventor cm (mm / 10.0)
    offset_cm = mm_to_cm(_require_finite("offset_mm", offset_mm))

    with inventor_transaction(app, doc, name or "Add Flush Constraint"):
        con = comp_def.Constraints.AddFlushConstraint(proxy_a, proxy_b, offset_cm)
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddFlushConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "flush",
        "constraint_name": actual_name,
        "offset_mm": _round(offset_mm, 6),
        "entity_a": meta_a,
        "entity_b": meta_b,
        "constraint": con_summary,
        "verification": verification,
    }


def add_insert_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str | None,
    entity_a: Any,
    component_b: str | None,
    entity_b: Any,
    *,
    distance_mm: float = 0.0,
    axes_opposed: bool = True,
    lock_rotation: bool = False,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``InsertConstraint`` (concentric circular edges + axial offset + optional LockRotation).

    Uses TypeLib-verified ``AddInsertConstraint2(EntityOne, EntityTwo, AxesOpposed, Distance, LockRotation)``
    with fallback to ``AddInsertConstraint`` when ``lock_rotation=False``.
    Converts external ``distance_mm`` (mm) to Inventor internal ``cm`` (``mm / 10.0``).
    """
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    # Convert external MMGS mm -> internal Inventor cm (mm / 10.0)
    distance_cm = mm_to_cm(_require_finite("distance_mm", distance_mm))

    with inventor_transaction(app, doc, name or "Add Insert Constraint"):
        add_insert2 = getattr(comp_def.Constraints, "AddInsertConstraint2", None)
        if callable(add_insert2):
            con = add_insert2(proxy_a, proxy_b, bool(axes_opposed), distance_cm, bool(lock_rotation))
        else:
            con = comp_def.Constraints.AddInsertConstraint(proxy_a, proxy_b, bool(axes_opposed), distance_cm)
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddInsertConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "insert",
        "constraint_name": actual_name,
        "distance_mm": _round(distance_mm, 6),
        "axes_opposed": bool(axes_opposed),
        "lock_rotation": bool(lock_rotation),
        "entity_a": meta_a,
        "entity_b": meta_b,
        "constraint": con_summary,
        "verification": verification,
    }


def add_concentric_mate_by_cylinders(
    app: Any,
    asm_doc: Any,
    component_a: str,
    component_b: str,
    *,
    radius_a_min_mm: float = 0.0,
    radius_a_max_mm: float | None = None,
    radius_b_min_mm: float = 0.0,
    radius_b_max_mm: float | None = None,
    offset_mm: float = 0.0,
    solution_type: str = "undirected",
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a concentric axis-to-axis mate between the largest matching cylindrical faces (mm).

    1-to-1 parity with ``sw_assembly.add_concentric_mate_by_cylinders``. Uses Inventor's
    native ``AddMateConstraint`` with ``InferredTypeEnum.kInferredLine`` (24834) on both
    cylindrical face proxies.
    """
    entity_a = {
        "kind": "cylinder",
        "min_radius_mm": radius_a_min_mm,
        "max_radius_mm": radius_a_max_mm,
    }
    entity_b = {
        "kind": "cylinder",
        "min_radius_mm": radius_b_min_mm,
        "max_radius_mm": radius_b_max_mm,
    }
    con, result = add_mate_constraint(
        app,
        asm_doc,
        component_a,
        entity_a,
        component_b,
        entity_b,
        offset_mm=offset_mm,
        inferred_a="line",
        inferred_b="line",
        solution_type=solution_type,
        name=name,
    )
    result["concentric_by_cylinders"] = True
    return con, result


def add_angle_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str | None,
    entity_a: Any,
    component_b: str | None,
    entity_b: Any,
    *,
    angle_deg: float = 0.0,
    solution_type: str | int = "directed",
    reference_vector_component: str | None = None,
    reference_vector_entity: Any = None,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``AngleConstraint`` converting external ``angle_deg`` (deg) to ``rad``."""
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    # Convert external MMGS degrees -> internal Inventor radians (math.radians)
    angle_rad = deg_to_rad(_require_finite("angle_deg", angle_deg))

    if isinstance(solution_type, int) and not isinstance(solution_type, bool):
        sol_code = solution_type
    else:
        skey = str(solution_type or "directed").strip().lower()
        if skey not in _ANGLE_SOLUTION_MAP:
            raise ValueError(
                f"Unsupported angle solution_type '{solution_type}'. Expected: directed, undirected, reference_vector."
            )
        sol_code = _ANGLE_SOLUTION_MAP[skey]

    ref_proxy = None
    ref_meta = None
    if reference_vector_entity is not None:
        ref_proxy, _ref_occ, ref_meta = resolve_occurrence_entity(
            doc, reference_vector_component, reference_vector_entity
        )
        if sol_code != int(AngleConstraintSolutionTypeEnum.kReferenceVectorSolution):
            sol_code = int(AngleConstraintSolutionTypeEnum.kReferenceVectorSolution)

    with inventor_transaction(app, doc, name or "Add Angle Constraint"):
        if ref_proxy is not None:
            con = comp_def.Constraints.AddAngleConstraint(proxy_a, proxy_b, angle_rad, sol_code, ref_proxy)
        else:
            con = comp_def.Constraints.AddAngleConstraint(proxy_a, proxy_b, angle_rad, sol_code)
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddAngleConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "angle",
        "constraint_name": actual_name,
        "angle_deg": _round(angle_deg, 6),
        "solution_type": sol_code,
        "entity_a": meta_a,
        "entity_b": meta_b,
        "reference_vector": ref_meta,
        "constraint": con_summary,
        "verification": verification,
    }


def add_tangent_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str | None,
    entity_a: Any,
    component_b: str | None,
    entity_b: Any,
    *,
    inside_tangency: bool = False,
    offset_mm: float = 0.0,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``TangentConstraint`` converting external ``offset_mm`` (mm) to ``cm``."""
    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    # Convert external MMGS mm -> internal Inventor cm (mm / 10.0)
    offset_cm = mm_to_cm(_require_finite("offset_mm", offset_mm))

    with inventor_transaction(app, doc, name or "Add Tangent Constraint"):
        con = comp_def.Constraints.AddTangentConstraint(
            proxy_a, proxy_b, bool(inside_tangency), offset_cm
        )
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddTangentConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "tangent",
        "constraint_name": actual_name,
        "inside_tangency": bool(inside_tangency),
        "offset_mm": _round(offset_mm, 6),
        "entity_a": meta_a,
        "entity_b": meta_b,
        "constraint": con_summary,
        "verification": verification,
    }


def add_gear_constraint(
    app: Any,
    asm_doc: Any,
    component_a: str,
    entity_a: Any,
    component_b: str,
    entity_b: Any,
    *,
    ratio: float = 1.0,
    forward_direction: bool = True,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ``RotateRotateConstraint`` (gear ratio parity with ``sw_assembly.add_gear_mate_by_cylinders``)."""
    ratio_val = _require_finite("ratio", ratio)
    if abs(ratio_val) <= 1e-12:
        raise ValueError("Gear constraint ratio must be non-zero.")

    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    proxy_a, _occ_a, meta_a = resolve_occurrence_entity(doc, component_a, entity_a)
    proxy_b, _occ_b, meta_b = resolve_occurrence_entity(doc, component_b, entity_b)

    with inventor_transaction(app, doc, name or "Add Gear (RotateRotate) Constraint"):
        con = comp_def.Constraints.AddRotateRotateConstraint(
            proxy_a, proxy_b, ratio_val, bool(forward_direction)
        )
        if con is None:
            raise RuntimeError("AssemblyConstraints.AddRotateRotateConstraint returned None.")
        actual_name = _set_name_safe(con, name)

    verification = update_and_verify_assembly(doc)
    con_summary = _summarize_constraint(con)
    return con, {
        "ok": bool(verification["ok"]) and con_summary["health_status_code"] not in _UNHEALTHY_HEALTH_CODES,
        "status": verification["status"],
        "constraint_created": True,
        "constraint_type": "rotate_rotate",
        "constraint_name": actual_name,
        "ratio": _round(ratio_val, 6),
        "forward_direction": bool(forward_direction),
        "entity_a": meta_a,
        "entity_b": meta_b,
        "constraint": con_summary,
        "verification": verification,
    }


def inspect_constraints(asm_doc: Any) -> dict[str, Any]:
    """Inspect all native ``AssemblyConstraints`` with health, occurrences, and MMGS values.

    1-to-1 parity with ``sw_assembly.inspect_native_mates`` and ``collect_mate_feature_summary``.
    """
    doc, comp_def = get_active_assembly_document(None, doc=asm_doc)
    constraints_col = getattr(comp_def, "Constraints", None)
    rows: list[dict[str, Any]] = []
    healthy = 0
    unhealthy = 0
    suppressed = 0

    if constraints_col is not None:
        for _idx, con in iter_com_collection(constraints_col):
            row = _summarize_constraint(con)
            rows.append(row)
            if row["suppressed"]:
                suppressed += 1
            elif row["health_status_code"] in _UNHEALTHY_HEALTH_CODES:
                unhealthy += 1
            else:
                healthy += 1

    return {
        "ok": unhealthy == 0,
        "status": "pass" if unhealthy == 0 else "warn",
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "constraint_count": len(rows),
        "healthy_count": healthy,
        "unhealthy_count": unhealthy,
        "suppressed_count": suppressed,
        "constraints": rows,
    }


def delete_constraint(
    app: Any,
    asm_doc: Any,
    constraint_name: str,
) -> dict[str, Any]:
    """Delete a named ``AssemblyConstraint`` from the active assembly inside a transaction."""
    target_name = str(constraint_name or "").strip()
    if not target_name:
        raise ValueError("constraint_name cannot be empty.")

    doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    constraints_col = getattr(comp_def, "Constraints", None)
    if constraints_col is None:
        raise RuntimeError("AssemblyComponentDefinition does not expose Constraints.")

    found = None
    available: list[str] = []
    for _idx, con in iter_com_collection(constraints_col):
        cname = str(getattr(con, "Name", "") or "")
        available.append(cname)
        if cname == target_name or cname.lower() == target_name.lower():
            found = con
            break

    if found is None:
        raise LookupError(f"AssemblyConstraint '{target_name}' not found. Available: {available}")

    actual_name = str(getattr(found, "Name", target_name) or target_name)
    with inventor_transaction(app, doc, f"Delete Constraint: {actual_name}"):
        found.Delete()

    verification = update_and_verify_assembly(doc)
    return {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "deleted_constraint": actual_name,
        "verification": verification,
    }


# ---------------------------------------------------------------------------
# 6. Interference & Clearance Analysis (AnalyzeInterference + Bounding Boxes)
# ---------------------------------------------------------------------------


def check_interference(
    app: Any,
    asm_doc: Any,
    *,
    occurrence_names: Sequence[str] | None = None,
    include_volume: bool = True,
    include_bounding_boxes: bool = True,
) -> dict[str, Any]:
    """Run ``AssemblyComponentDefinition.AnalyzeInterference`` with volumes (mm^3) & bounding boxes (mm).

    Always sets ``manual_review_required=True`` matching ``sw_measure`` / ``sw_assembly`` governance.
    """
    result: dict[str, Any] = {
        "ok": False,
        "status": "blocked",
        "interference_count": None,
        "items": [],
        "severity": None,
        "max_volume_mm3": None,
        "manual_review_required": True,
        "errors": [],
    }

    try:
        doc, comp_def = get_active_assembly_document(app, doc=asm_doc)
    except Exception as exc:
        result["errors"].append(str(exc))
        return result

    resolved_app = app or getattr(doc, "Parent", None) or getattr(comp_def, "Application", None)
    transient_objects = getattr(resolved_app, "TransientObjects", None) if resolved_app is not None else None
    if transient_objects is None:
        result["errors"].append("Application.TransientObjects is required to build occurrence ObjectCollection.")
        return result

    occ_col_src = getattr(comp_def, "Occurrences", None)
    if occ_col_src is None:
        result["errors"].append("AssemblyComponentDefinition does not expose Occurrences.")
        return result

    try:
        filter_set = {str(n).strip().lower() for n in (occurrence_names or []) if str(n).strip()}
        occ_col = transient_objects.CreateObjectCollection()
        included_occs: list[Any] = []
        for _idx, occ in iter_com_collection(occ_col_src):
            if bool(getattr(occ, "Suppressed", False)):
                continue
            occ_name = str(getattr(occ, "Name", "") or "")
            if filter_set and occ_name.lower() not in filter_set:
                continue
            occ_col.Add(occ)
            included_occs.append(occ)

        if len(included_occs) < 2:
            result["ok"] = True
            result["status"] = "pass"
            result["interference_count"] = 0
            result["severity"] = "none"
            result["checked_occurrence_count"] = len(included_occs)
            return result

        raw_results = comp_def.AnalyzeInterference(occ_col)
        items: list[dict[str, Any]] = []
        volumes: list[float] = []

        if raw_results is not None:
            for idx, item in iter_com_collection(raw_results):
                entry: dict[str, Any] = {"index": idx}
                if include_volume:
                    raw_vol_cm3 = float(getattr(item, "Volume", 0.0))
                    if not math.isfinite(raw_vol_cm3) or raw_vol_cm3 < 0.0:
                        raise RuntimeError(f"Invalid interference volume: {raw_vol_cm3}")
                    # Convert internal Inventor cm^3 -> external mm^3 (* 1000.0)
                    vol_mm3 = _round(raw_vol_cm3 * _CM3_TO_MM3, 6) or 0.0
                    entry["volume_mm3"] = vol_mm3
                    entry["volume_cm3"] = _round(raw_vol_cm3, 6)
                    volumes.append(vol_mm3)

                entry["centroid_mm"] = _point_cm_to_mm(getattr(item, "Centroid", None))
                occ1 = getattr(item, "OccurrenceOne", None)
                occ2 = getattr(item, "OccurrenceTwo", None)
                occ1_name = str(getattr(occ1, "Name", "") or "") if occ1 is not None else ""
                occ2_name = str(getattr(occ2, "Name", "") or "") if occ2 is not None else ""
                entry["components"] = [{"name": occ1_name}, {"name": occ2_name}]
                entry["occurrence_one"] = occ1_name
                entry["occurrence_two"] = occ2_name

                if include_bounding_boxes:
                    int_body = getattr(item, "InterferenceBody", None)
                    entry["bounding_box_mm"] = _box_cm_to_mm(getattr(int_body, "RangeBox", None)) if int_body is not None else None
                    entry["occurrence_one_bbox_mm"] = _box_cm_to_mm(getattr(occ1, "RangeBox", None)) if occ1 is not None else None
                    entry["occurrence_two_bbox_mm"] = _box_cm_to_mm(getattr(occ2, "RangeBox", None)) if occ2 is not None else None

                items.append(entry)

        count = len(items)
        if count == 0:
            severity = "none"
        elif volumes and max(volumes) < 1.0:
            severity = "negligible"
        elif volumes and max(volumes) < 100.0:
            severity = "minor"
        else:
            severity = "major"

        result["ok"] = True
        result["status"] = "pass" if count == 0 else "warn"
        result["interference_count"] = count
        result["checked_occurrence_count"] = len(included_occs)
        result["items"] = items
        result["severity"] = severity
        result["max_volume_mm3"] = _round(max(volumes), 6) if volumes else None
        return result
    except Exception as exc:
        result["errors"].append(f"Failed to compute or read assembly interferences: {exc}")
        return result


def check_clearance(
    app: Any,
    asm_doc: Any,
    component_a: str,
    component_b: str,
) -> dict[str, Any]:
    """Measure minimum clearance distance (mm) between two occurrences via MeasureTools."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    occ_a = find_component_by_name(doc, component_a)
    occ_b = find_component_by_name(doc, component_b)

    res = measure_distance(app=app, doc=doc, entity_one=occ_a, entity_two=occ_b)
    return {
        "ok": bool(res.get("ok")),
        "units": "mm",
        "component_a": str(getattr(occ_a, "Name", "") or ""),
        "component_b": str(getattr(occ_b, "Name", "") or ""),
        "minimum_clearance_mm": res.get("distance_mm"),
        "measurement_source": res.get("measurement_source"),
    }


# ---------------------------------------------------------------------------
# 7. Assembly BOM Extraction (BOM.BOMViews) & Mass Properties / Bounding Box
# ---------------------------------------------------------------------------


def _read_doc_prop_text(doc: Any, prop_name: str, prop_set: str) -> str:
    if doc is None:
        return ""
    try:
        info = read_property(doc, prop_name, property_set=prop_set)
        val = info.get("value")
        return "" if val is None else str(val).strip()
    except Exception:
        return ""


def _read_comp_def_mass_kg(comp_def: Any) -> float | None:
    if comp_def is None:
        return None
    mp = getattr(comp_def, "MassProperties", None)
    if mp is None:
        return None
    try:
        raw = float(getattr(mp, "Mass", None))
        if math.isfinite(raw) and raw >= 0.0:
            return _round(raw, 6)
    except Exception:
        pass
    return None


def _extract_bom_rows_recursive(
    bom_rows_col: Any,
    *,
    include_mass: bool = True,
    depth: int = 0,
    parent_item: str | None = None,
) -> list[dict[str, Any]]:
    rows_out: list[dict[str, Any]] = []
    if bom_rows_col is None:
        return rows_out

    for _idx, row in iter_com_collection(bom_rows_col):
        item_num = str(getattr(row, "ItemNumber", "") or "")
        qty_raw = getattr(row, "ItemQuantity", None)
        tot_qty_raw = getattr(row, "TotalQuantity", qty_raw)
        try:
            item_qty = int(qty_raw) if qty_raw is not None else 0
        except (TypeError, ValueError):
            item_qty = 0
        try:
            total_qty = int(tot_qty_raw) if tot_qty_raw is not None else item_qty
        except (TypeError, ValueError):
            total_qty = item_qty

        bom_struct_code = getattr(row, "BOMStructure", None)
        bom_struct_label = bom_structure_name(int(bom_struct_code)) if bom_struct_code is not None else None

        comp_defs = getattr(row, "ComponentDefinitions", None)
        primary_def = None
        if comp_defs is not None and int(getattr(comp_defs, "Count", 0) or 0) >= 1:
            primary_def = get_com_item(comp_defs, 1)
        primary_doc = getattr(primary_def, "Document", None) if primary_def is not None else None

        part_number = _read_doc_prop_text(primary_doc, "Part Number", PROPERTY_SET_DESIGN_TRACKING_NAME)
        stock_number = _read_doc_prop_text(primary_doc, "Stock Number", PROPERTY_SET_DESIGN_TRACKING_NAME)
        subject = _read_doc_prop_text(primary_doc, "Subject", PROPERTY_SET_SUMMARY_NAME)
        description = _read_doc_prop_text(primary_doc, "Description", PROPERTY_SET_DESIGN_TRACKING_NAME)
        material = _read_doc_prop_text(primary_doc, "Material", PROPERTY_SET_DESIGN_TRACKING_NAME)
        file_path = str(getattr(primary_doc, "FullFileName", "") or "") if primary_doc is not None else ""
        display_name = str(getattr(primary_doc, "DisplayName", "") or "") if primary_doc is not None else ""

        if not part_number:
            part_number = Path(file_path).stem if file_path else display_name

        unit_mass_kg = _read_comp_def_mass_kg(primary_def) if include_mass else None
        total_mass_kg = (
            _round(unit_mass_kg * total_qty, 6)
            if (unit_mass_kg is not None and total_qty > 0)
            else None
        )

        entry = {
            "item_number": item_num,
            "part_number": part_number,
            "stock_number": stock_number,
            "subject": subject,
            "description": description,
            "material": material,
            "quantity": item_qty,
            "total_quantity": total_qty,
            "bom_structure": bom_struct_label,
            "unit_mass_kg": unit_mass_kg,
            "unit_mass_g": _round(unit_mass_kg * 1000.0, 4) if unit_mass_kg is not None else None,
            "total_mass_kg": total_mass_kg,
            "file_path": file_path,
            "display_name": display_name,
            "depth": int(depth),
            "parent_item": parent_item,
        }
        rows_out.append(entry)

        child_rows = getattr(row, "ChildRows", None)
        if child_rows is not None and int(getattr(child_rows, "Count", 0) or 0) > 0:
            rows_out.extend(
                _extract_bom_rows_recursive(
                    child_rows,
                    include_mass=include_mass,
                    depth=depth + 1,
                    parent_item=item_num,
                )
            )

    return rows_out


def extract_assembly_bom(
    asm_doc: Any,
    *,
    view_type: str = "structured",
    first_level_only: bool = False,
    include_mass: bool = True,
    csv_output_path: str | Path | None = None,
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Extract Structured or Parts-Only BOM from ``AssemblyComponentDefinition.BOM.BOMViews``.

    Exposes item number, part number, stock number, subject, description, material,
    quantity, total quantity, and mass (kg/g). Optionally writes UTF-8-SIG CSV strictly
    inside ``CAD-Workspace\\Inventor``.
    """
    doc, comp_def = get_active_assembly_document(None, doc=asm_doc)

    vkey = str(view_type or "structured").strip().lower()
    if vkey not in _BOM_VIEW_TYPE_MAP:
        raise ValueError(
            f"Unsupported BOM view_type '{view_type}'. Expected: 'structured', 'parts_only', or 'model_data'."
        )
    target_view_code = _BOM_VIEW_TYPE_MAP[vkey]

    bom = getattr(comp_def, "BOM", None)
    if bom is None:
        raise RuntimeError("AssemblyComponentDefinition does not expose BOM.")

    if target_view_code == int(BOMViewTypeEnum.kStructuredBOMViewType):
        try:
            bom.StructuredViewEnabled = True
            bom.StructuredViewFirstLevelOnly = bool(first_level_only)
        except Exception:
            pass
    elif target_view_code == int(BOMViewTypeEnum.kPartsOnlyBOMViewType):
        try:
            bom.PartsOnlyViewEnabled = True
        except Exception:
            pass

    bom_views = getattr(bom, "BOMViews", None)
    if bom_views is None:
        raise RuntimeError("BOM does not expose BOMViews.")

    target_view = None
    available_views: list[str] = []
    for _idx, bview in iter_com_collection(bom_views):
        vname = str(getattr(bview, "Name", "") or "")
        available_views.append(vname)
        vcode = getattr(bview, "ViewType", None)
        if vcode is not None and int(vcode) == target_view_code:
            target_view = bview
            break
        if vkey == "structured" and vname.lower() == "structured":
            target_view = bview
            break
        if vkey in {"parts_only", "parts-only", "partsonly"} and vname.lower() in {"parts only", "parts_only"}:
            target_view = bview
            break
        if vkey in {"model_data", "model-data"} and vname.lower() in {"model data", "model_data"}:
            target_view = bview
            break

    if target_view is None:
        raise LookupError(
            f"BOMView '{view_type}' (code {target_view_code}) not found. Available views: {available_views}"
        )

    rows = _extract_bom_rows_recursive(
        getattr(target_view, "BOMRows", None),
        include_mass=include_mass,
        depth=0,
    )

    known_masses = [float(r["total_mass_kg"]) for r in rows if r.get("total_mass_kg") is not None and r.get("depth", 0) == 0]
    total_mass_kg = _round(sum(known_masses), 6) if known_masses else None
    total_qty = sum(int(r.get("quantity") or 0) for r in rows if r.get("depth", 0) == 0)

    csv_info: dict[str, Any] | None = None
    if csv_output_path is not None and str(csv_output_path).strip():
        ws_root = (
            Path(workspace_root).expanduser().resolve()
            if workspace_root is not None
            else get_cad_workspace_root()
        )
        resolved_csv = ensure_inside_cad_workspace(
            Path(os.path.expandvars(str(csv_output_path))).expanduser(),
            workspace_root=ws_root,
        )
        if resolved_csv.exists() and not overwrite:
            raise FileExistsError(
                f"BOM CSV file already exists and overwrite=False: {resolved_csv}"
            )
        resolved_csv.parent.mkdir(parents=True, exist_ok=True)
        headers = [
            "item_number",
            "part_number",
            "stock_number",
            "subject",
            "description",
            "material",
            "quantity",
            "total_quantity",
            "bom_structure",
            "unit_mass_kg",
            "total_mass_kg",
            "file_path",
            "depth",
        ]
        with resolved_csv.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        csv_info = {
            "path": str(resolved_csv),
            "size_bytes": resolved_csv.stat().st_size,
            "sha256": _sha256_file(resolved_csv),
            "produced_this_run": True,
        }

    return {
        "ok": True,
        "status": "pass",
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "view_type": bom_view_type_name(target_view_code),
        "view_name": str(getattr(target_view, "Name", "") or ""),
        "first_level_only": bool(first_level_only),
        "row_count": len(rows),
        "quantity_total": total_qty,
        "total_mass_kg": total_mass_kg,
        "rows": rows,
        "csv": csv_info,
        "manual_review_required": True,
    }


def get_assembly_mass_and_bbox(
    asm_doc: Any,
    *,
    density_kg_m3: float | None = None,
    accuracy: str = "high",
) -> dict[str, Any]:
    """Read assembly-level mass properties (kg/g/mm^3/mm) and bounding box (mm)."""
    doc, _comp_def = get_active_assembly_document(None, doc=asm_doc)
    mass_props = collect_mass_properties(
        doc,
        density_kg_m3=density_kg_m3,
        accuracy=accuracy,
    )
    bbox = collect_bounding_box(doc, include_bodies=False)
    ok = (not mass_props.get("errors")) and (not bbox.get("errors"))
    return {
        "ok": ok,
        "status": "pass" if ok else "warn",
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "mass_properties": mass_props,
        "bounding_box": bbox,
    }


def sync_assembly_browser_names(
    app: Any,
    asm_doc: Any,
    *,
    mode: str = "stock_part",
    rebuild: bool = True,
) -> dict[str, Any]:
    """Synchronize assembly browser DisplayNames via ``inv_document_data.sync_browser_display_names``."""
    doc, _comp_def = get_active_assembly_document(app, doc=asm_doc)
    return sync_browser_display_names(app, doc, mode=mode, rebuild=rebuild)


__all__ = [
    "add_angle_constraint",
    "add_component",
    "add_concentric_mate_by_cylinders",
    "add_flush_constraint",
    "add_gear_constraint",
    "add_insert_constraint",
    "add_mate_constraint",
    "add_tangent_constraint",
    "build_matrix",
    "check_clearance",
    "check_interference",
    "create_geometry_proxy",
    "delete_component",
    "delete_constraint",
    "extract_assembly_bom",
    "find_component_by_name",
    "find_largest_cylinder_face",
    "get_active_assembly_document",
    "get_assembly_mass_and_bbox",
    "get_components",
    "inspect_constraints",
    "list_occurrences",
    "new_metric_assembly",
    "open_assembly",
    "open_document",
    "read_occurrence_transform_mm",
    "replace_component",
    "resolve_occurrence_entity",
    "set_component_grounded",
    "set_component_transform",
    "summarize_occurrence",
    "suppress_component",
    "sync_assembly_browser_names",
    "unsuppress_component",
    "update_and_verify_assembly",
]
