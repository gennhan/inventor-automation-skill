"""Autodesk Inventor 3D Part Modeling, Work Geometry, and 2D Sketch Engine.

1-to-1 enterprise port of ``sw_part.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- External inputs and returned measurements are strictly MMGS (``mm``, ``deg``);
  all internal Inventor COM calls convert to ``cm`` / ``rad`` via
  ``mm_to_cm`` / ``cm_to_mm`` / ``deg_to_rad`` / ``rad_to_deg``.
- All COM collections are traversed via strict 1-based ``iter_com_collection`` /
  ``get_com_item``.
- Reuses ``inv_session`` (active part, Origin WorkPlane/WorkAxis resolvers,
  ``silent_operation``, ``inventor_transaction``), ``inv_edge_select``
  (deterministic B-Rep edge/face selection and ``EdgeCollection``/``FaceCollection``
  builders), ``inv_entity_reference`` (MMGS bounding boxes), and
  ``inv_sketch_quality`` (post-sketch constraint & contour audit).
- Every solid feature mutation runs inside ``inventor_transaction(app, doc, name)``,
  invokes ``doc.Update2(True)``, and returns structured health, solid-body-count,
  and bounding-box verification evidence aligned with ``scripts/core/verification.py``.
"""

from __future__ import annotations

import math
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        resolve_material_part_template,
        resolve_metric_templates,
        silent_operation,
    )
    from inv_edge_select import (
        build_edge_collection,
        build_face_collection,
        build_object_collection,
        select_edges,
        select_faces,
    )
    from inv_enums import (
        DimensionOrientationEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        ShellDirectionEnum,
        SplineFitMethodEnum,
        UnitsTypeEnum,
        feature_object_type_name,
        health_status_name,
        shell_direction_name,
        units_type_name,
    )
    from inv_session import (
        fit_active_view,
        get_active_part_document,
        resolve_work_axis,
        resolve_work_plane,
    )
    from inv_sketch_quality import inspect_sketch
    from core.verification import aggregate_checks
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        resolve_material_part_template,
        resolve_metric_templates,
        silent_operation,
    )
    from .inv_edge_select import (  # type: ignore[no-redef]
        build_edge_collection,
        build_face_collection,
        build_object_collection,
        select_edges,
        select_faces,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DimensionOrientationEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        ShellDirectionEnum,
        SplineFitMethodEnum,
        UnitsTypeEnum,
        feature_object_type_name,
        health_status_name,
        shell_direction_name,
        units_type_name,
    )
    from .inv_session import (  # type: ignore[no-redef]
        fit_active_view,
        get_active_part_document,
        resolve_work_axis,
        resolve_work_plane,
    )
    from .inv_sketch_quality import inspect_sketch  # type: ignore[no-redef]
    from .core.verification import aggregate_checks  # type: ignore[no-redef]


_OPERATION_MAP: dict[str, int] = {
    "join": int(PartFeatureOperationEnum.kJoinOperation),
    "boss": int(PartFeatureOperationEnum.kJoinOperation),
    "cut": int(PartFeatureOperationEnum.kCutOperation),
    "intersect": int(PartFeatureOperationEnum.kIntersectOperation),
    "new_body": int(PartFeatureOperationEnum.kNewBodyOperation),
    "new_solid": int(PartFeatureOperationEnum.kNewBodyOperation),
    "surface": int(PartFeatureOperationEnum.kSurfaceOperation),
}

_DIRECTION_MAP: dict[str, int] = {
    "positive": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "normal": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "+": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "negative": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "reverse": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "flipped": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "-": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "symmetric": int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
    "midplane": int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
    "both": int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
}

_SHELL_DIRECTION_MAP: dict[str, int] = {
    "inside": int(ShellDirectionEnum.kInsideShellDirection),
    "outside": int(ShellDirectionEnum.kOutsideShellDirection),
    "both": int(ShellDirectionEnum.kBothSidesShellDirection),
    "both_sides": int(ShellDirectionEnum.kBothSidesShellDirection),
}

_DIM_ORIENTATION_MAP: dict[str, int] = {
    "horizontal": int(DimensionOrientationEnum.kHorizontalDim),
    "vertical": int(DimensionOrientationEnum.kVerticalDim),
    "aligned": int(DimensionOrientationEnum.kAlignedDim),
}

_UNHEALTHY_FEATURE_STATUSES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kDriverLostHealth),
        int(HealthStatusEnum.kInErrorHealth),
        int(HealthStatusEnum.kCannotComputeHealth),
        int(HealthStatusEnum.kInconsistentHealth),
        int(HealthStatusEnum.kInvalidLimitsHealth),
    }
)

_WARN_FEATURE_STATUSES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kOutOfDateHealth),
        int(HealthStatusEnum.kRedundantHealth),
        int(HealthStatusEnum.kSuppressedHealth),
    }
)


# ---------------------------------------------------------------------------
# Validation & Conversion Helpers
# ---------------------------------------------------------------------------


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number; got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return num


def _require_positive(name: str, value: Any) -> float:
    num = _require_finite(name, value)
    if num <= 0.0:
        raise ValueError(f"{name} must be positive (> 0); got {num}")
    return num


def _resolve_operation(operation: str | int) -> tuple[str, int]:
    if isinstance(operation, int) and not isinstance(operation, bool):
        for label, code in _OPERATION_MAP.items():
            if code == operation:
                return label, code
        raise ValueError(f"Unsupported PartFeatureOperationEnum value: {operation}")
    key = str(operation or "").strip().lower()
    if key not in _OPERATION_MAP:
        raise ValueError(
            f"Unsupported operation '{operation}'. Expected one of: join, cut, intersect, new_body, surface."
        )
    canonical = "join" if key == "boss" else ("new_body" if key == "new_solid" else key)
    return canonical, _OPERATION_MAP[key]


def _resolve_direction(direction: str | int) -> tuple[str, int]:
    if isinstance(direction, int) and not isinstance(direction, bool):
        for label, code in (
            ("positive", int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection)),
            ("negative", int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection)),
            ("symmetric", int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection)),
        ):
            if code == direction:
                return label, code
        raise ValueError(f"Unsupported PartFeatureExtentDirectionEnum value: {direction}")
    key = str(direction or "").strip().lower()
    if key not in _DIRECTION_MAP:
        raise ValueError(
            f"Unsupported extent direction '{direction}'. Expected one of: positive, negative, symmetric."
        )
    code = _DIRECTION_MAP[key]
    canonical = (
        "positive"
        if code == int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection)
        else (
            "negative"
            if code == int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection)
            else "symmetric"
        )
    )
    return canonical, code


def _set_feature_name(feature: Any, name: str | None) -> str:
    """Optionally rename an Inventor PartFeature/WorkFeature and read back its actual Name."""
    if feature is None:
        return ""
    if name and str(name).strip():
        try:
            feature.Name = str(name).strip()
        except Exception:
            pass
    try:
        return str(getattr(feature, "Name", "") or "")
    except Exception:
        return str(name or "")


def _pt2d(app: Any, x_mm: float, y_mm: float) -> Any:
    """Create an Inventor TransientGeometry Point2d from MMGS millimeter coordinates."""
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application does not expose TransientGeometry.")
    return tg.CreatePoint2d(mm_to_cm(_require_finite("x_mm", x_mm)), mm_to_cm(_require_finite("y_mm", y_mm)))


def _pt3d(app: Any, x_mm: float, y_mm: float, z_mm: float) -> Any:
    """Create an Inventor TransientGeometry Point from MMGS millimeter coordinates."""
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application does not expose TransientGeometry.")
    return tg.CreatePoint(
        mm_to_cm(_require_finite("x_mm", x_mm)),
        mm_to_cm(_require_finite("y_mm", y_mm)),
        mm_to_cm(_require_finite("z_mm", z_mm)),
    )


def _compute_part_bounding_box_mm(comp_def: Any) -> dict[str, list[float]] | None:
    """Compute union bounding box across all solid SurfaceBodies in mm."""
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        return None
    min_vals: list[float] | None = None
    max_vals: list[float] | None = None
    try:
        for _idx, body in iter_com_collection(bodies_col):
            rbox = getattr(body, "RangeBox", None)
            if rbox is None:
                continue
            lo = getattr(rbox, "MinPoint", None)
            hi = getattr(rbox, "MaxPoint", None)
            if lo is None or hi is None:
                continue
            lo_mm = [cm_to_mm(float(lo.X)), cm_to_mm(float(lo.Y)), cm_to_mm(float(lo.Z))]
            hi_mm = [cm_to_mm(float(hi.X)), cm_to_mm(float(hi.Y)), cm_to_mm(float(hi.Z))]
            if not all(math.isfinite(v) for v in lo_mm + hi_mm):
                continue
            if min_vals is None:
                min_vals = lo_mm
                max_vals = hi_mm
            else:
                assert max_vals is not None
                min_vals = [min(min_vals[i], lo_mm[i]) for i in range(3)]
                max_vals = [max(max_vals[i], hi_mm[i]) for i in range(3)]
    except Exception:
        return None
    if min_vals is None or max_vals is None:
        return None
    return {
        "min_mm": [round(v, 6) for v in min_vals],
        "max_mm": [round(v, 6) for v in max_vals],
        "size_mm": [round(max_vals[i] - min_vals[i], 6) for i in range(3)],
    }


def _count_solid_bodies(comp_def: Any) -> int:
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        return 0
    count = 0
    try:
        for _idx, body in iter_com_collection(bodies_col):
            if bool(getattr(body, "IsSolid", True)):
                count += 1
    except Exception:
        try:
            return int(bodies_col.Count)
        except Exception:
            return 0
    return count


def update_and_verify_part(
    doc: Any,
    feature: Any = None,
    *,
    sketch_obj: Any = None,
    accept_errors_and_continue: bool = True,
) -> dict[str, Any]:
    """Run mandatory ``doc.Update2(True)`` and read back feature health, body count, and bbox.

    Returns a verification dictionary aligned with ``scripts/core/verification.py``
    (``status`` in ``pass`` / ``warn`` / ``fail`` / ``blocked``).
    """
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    checks: list[dict[str, Any]] = []

    update_ok = False
    update_error: str | None = None
    update2 = getattr(part_doc, "Update2", None)
    update1 = getattr(part_doc, "Update", None)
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

    checks.append(
        {
            "id": "PART-UPD-001",
            "status": "pass" if update_ok else "fail",
            "message": (
                "Part document updated cleanly via Update2(True)."
                if update_ok
                else f"Part document update failed: {update_error or 'Update2 returned False'}."
            ),
        }
    )

    feature_name: str | None = None
    health_code: int | None = None
    health_label: str = "unknown"
    suppressed: bool | None = None

    if feature is not None:
        feature_name = str(getattr(feature, "Name", "") or "")
        suppressed = bool(getattr(feature, "Suppressed", False))
        raw_health = getattr(feature, "HealthStatus", None)
        if raw_health is not None:
            try:
                health_code = int(raw_health)
                health_label = health_status_name(health_code)
            except (TypeError, ValueError):
                health_code = None
                health_label = "unknown"
        else:
            health_code = int(HealthStatusEnum.kUpToDateHealth)
            health_label = health_status_name(health_code)

        if health_code in _UNHEALTHY_FEATURE_STATUSES:
            checks.append(
                {
                    "id": "PART-HLT-001",
                    "status": "fail",
                    "message": f"Feature '{feature_name}' is unhealthy: {health_label} ({health_code}).",
                }
            )
        elif health_code in _WARN_FEATURE_STATUSES:
            checks.append(
                {
                    "id": "PART-HLT-001",
                    "status": "warn",
                    "message": f"Feature '{feature_name}' health requires review: {health_label} ({health_code}).",
                }
            )
        else:
            checks.append(
                {
                    "id": "PART-HLT-001",
                    "status": "pass",
                    "message": f"Feature '{feature_name}' health is {health_label}.",
                }
            )

    solid_body_count = _count_solid_bodies(comp_def)
    checks.append(
        {
            "id": "PART-BODY-001",
            "status": "pass" if solid_body_count >= 1 else "warn",
            "message": f"Part contains {solid_body_count} solid body(ies).",
        }
    )

    bbox_mm = _compute_part_bounding_box_mm(comp_def)

    sketch_quality: dict[str, Any] | None = None
    if sketch_obj is not None:
        sketch_quality = inspect_sketch(sketch_obj)

    overall_status = aggregate_checks(checks).value.lower()
    return {
        "ok": overall_status in {"pass", "warn"} and update_ok,
        "status": overall_status,
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "update_ok": update_ok,
        "update_error": update_error,
        "feature_name": feature_name,
        "health_status_code": health_code,
        "health_status": health_label,
        "suppressed": suppressed,
        "solid_body_count": solid_body_count,
        "bounding_box_mm": bbox_mm,
        "sketch_quality": sketch_quality,
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Metric Part Document Creation & Units Verification
# ---------------------------------------------------------------------------


def ensure_mmgs_units(doc: Any) -> dict[str, Any]:
    """Confirm or configure MMGS display units (mm, deg, g/kg) on an Inventor document."""
    uom = getattr(doc, "UnitsOfMeasure", None)
    if uom is None:
        return {
            "confirmed": False,
            "length": None,
            "angle": None,
            "mass": None,
            "adjusted": False,
            "note": "Document does not expose UnitsOfMeasure.",
        }

    adjusted = False
    try:
        if int(getattr(uom, "LengthUnits", 0)) != int(UnitsTypeEnum.kMillimeterLengthUnits):
            uom.LengthUnits = int(UnitsTypeEnum.kMillimeterLengthUnits)
            adjusted = True
    except Exception:
        pass
    try:
        if int(getattr(uom, "AngleUnits", 0)) != int(UnitsTypeEnum.kDegreeAngleUnits):
            uom.AngleUnits = int(UnitsTypeEnum.kDegreeAngleUnits)
            adjusted = True
    except Exception:
        pass

    length_code = getattr(uom, "LengthUnits", None)
    angle_code = getattr(uom, "AngleUnits", None)
    mass_code = getattr(uom, "MassUnits", None)
    length_name = units_type_name(int(length_code)) if length_code is not None else None
    angle_name = units_type_name(int(angle_code)) if angle_code is not None else None
    mass_name = units_type_name(int(mass_code)) if mass_code is not None else None

    return {
        "confirmed": length_name == "mm" and angle_name in {"deg", None},
        "length": length_name,
        "angle": angle_name,
        "mass": mass_name,
        "adjusted": adjusted,
    }


def new_metric_part(
    app: Any,
    *,
    template_path: str | Path | None = None,
    sheet_metal: bool = False,
    material_preset: str | None = None,
    create_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a new Metric Autodesk Inventor PartDocument (.ipt) confirming MMGS units."""
    effective_sheet_metal = bool(sheet_metal)
    preset_info: dict[str, Any] | None = None

    if template_path is not None:
        resolved = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Requested part template does not exist: {resolved}")
        chosen_template = str(resolved)
    elif material_preset is not None and str(material_preset).strip():
        preset_info = resolve_material_part_template(material_preset, app=app)
        if preset_info.get("preset") == "sheet_metal":
            effective_sheet_metal = True
        chosen = preset_info.get("template_path")
        if not chosen:
            raise FileNotFoundError(
                preset_info.get("warning")
                or f"Material preset template '{material_preset}' could not be resolved."
            )
        chosen_template = str(chosen)
    else:
        tpl_info = resolve_metric_templates(app)
        key = "sheet_metal" if effective_sheet_metal else "part"
        chosen = (tpl_info.get("templates") or {}).get(key)
        if not chosen:
            raise FileNotFoundError(
                f"Metric '{key}' template could not be resolved. Missing: {tpl_info.get('missing')}."
            )
        chosen_template = str(chosen)

    with silent_operation(app):
        doc = app.Documents.Add(
            int(DocumentTypeEnum.kPartDocumentObject),
            chosen_template,
            bool(create_visible),
        )

    units = ensure_mmgs_units(doc)
    meta: dict[str, Any] = {
        "ok": True,
        "document_type": "Part",
        "display_name": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "template_path": chosen_template,
        "sheet_metal": effective_sheet_metal,
        "material_preset": preset_info["preset"] if preset_info is not None else None,
        "units": units,
    }
    if preset_info is not None:
        meta["material_template"] = preset_info
        meta["fallback_used"] = bool(preset_info.get("fallback_used", False))
        if preset_info.get("warning"):
            meta["warning"] = preset_info["warning"]
    return doc, meta


# ---------------------------------------------------------------------------
# WorkPlane & WorkAxis Helpers
# ---------------------------------------------------------------------------


def resolve_sketch_plane(
    comp_def: Any,
    plane: Any = "XY",
    *,
    face_spec: Mapping[str, Any] | None = None,
    doc: Any = None,
    app: Any = None,
) -> tuple[Any, str]:
    """Resolve a planar entity for sketching: Origin WorkPlane, named WorkPlane, Face, or face_spec."""
    if face_spec is not None:
        if doc is None:
            raise ValueError("doc is required when resolving a planar sketch face via face_spec.")
        spec = dict(face_spec)
        spec.setdefault("surface_type", "plane")
        sel = select_faces(doc, spec, app=app)
        if sel["selected_count"] == 0:
            raise ValueError(
                f"No planar B-Rep face matched face_spec={spec}. "
                f"Rejected sample: {sel.get('rejected_sample', [])[:5]}"
            )
        if sel["selected_count"] > 1:
            raise ValueError(
                f"Ambiguous face_spec={spec}: matched {sel['selected_count']} faces. "
                "Narrow normal/target_x/y/z_mm/area filters to select exactly one planar face."
            )
        face_desc = sel["selected"][0]
        face_col = sel.get("face_collection")
        if face_col is None or int(getattr(face_col, "Count", 0)) < 1:
            raise RuntimeError("select_faces returned no FaceCollection; pass app to resolve_sketch_plane.")
        return get_com_item(face_col, 1), f"Face({face_desc.get('entity_id', 'F1')})"

    # Live COM WorkPlane or Face object
    if plane is not None and not isinstance(plane, (str, int)):
        label = str(getattr(plane, "Name", "") or "PlanarEntity")
        return plane, label

    wp = resolve_work_plane(comp_def, plane)
    return wp, str(getattr(wp, "Name", str(plane)) or str(plane))


def create_offset_work_plane(
    app: Any,
    doc: Any,
    *,
    base_plane: Any = "XY",
    offset_mm: float = 10.0,
    face_spec: Mapping[str, Any] | None = None,
    name: str | None = None,
    construction: bool = False,
) -> tuple[Any, dict[str, Any]]:
    """Create a WorkPlane offset by ``offset_mm`` from a standard/named WorkPlane or planar face."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    offset_val = _require_finite("offset_mm", offset_mm)
    base_entity, base_label = resolve_sketch_plane(
        comp_def, base_plane, face_spec=face_spec, doc=part_doc, app=app
    )
    with inventor_transaction(app, part_doc, f"Create Offset WorkPlane ({offset_val} mm)"):
        wp = comp_def.WorkPlanes.AddByPlaneAndOffset(
            base_entity, mm_to_cm(offset_val), bool(construction)
        )
        wp_name = _set_feature_name(wp, name)
    part_doc.Update2(True)
    return wp, {
        "ok": True,
        "work_plane_name": wp_name,
        "base_plane": base_label,
        "offset_mm": offset_val,
        "construction": bool(construction),
    }


def create_angled_work_plane(
    app: Any,
    doc: Any,
    *,
    axis: Any = "X",
    base_plane: Any = "XY",
    angle_deg: float = 45.0,
    face_spec: Mapping[str, Any] | None = None,
    name: str | None = None,
    construction: bool = False,
) -> tuple[Any, dict[str, Any]]:
    """Create a WorkPlane rotated by ``angle_deg`` about a WorkAxis/line from a base plane."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    angle_val = _require_finite("angle_deg", angle_deg)
    axis_entity = (
        resolve_work_axis(comp_def, axis) if isinstance(axis, (str, int)) else axis
    )
    plane_entity, plane_label = resolve_sketch_plane(
        comp_def, base_plane, face_spec=face_spec, doc=part_doc, app=app
    )
    with inventor_transaction(app, part_doc, f"Create Angled WorkPlane ({angle_val} deg)"):
        wp = comp_def.WorkPlanes.AddByLinePlaneAndAngle(
            axis_entity, plane_entity, deg_to_rad(angle_val), bool(construction)
        )
        wp_name = _set_feature_name(wp, name)
    part_doc.Update2(True)
    return wp, {
        "ok": True,
        "work_plane_name": wp_name,
        "axis": str(getattr(axis_entity, "Name", axis) or axis),
        "base_plane": plane_label,
        "angle_deg": angle_val,
        "construction": bool(construction),
    }


def create_work_axis_by_two_planes(
    app: Any,
    doc: Any,
    plane1: Any = "XZ",
    plane2: Any = "YZ",
    *,
    name: str | None = None,
    construction: bool = False,
) -> tuple[Any, dict[str, Any]]:
    """Create a WorkAxis at the intersection of two WorkPlanes or planar faces."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    p1_ent, p1_lbl = resolve_sketch_plane(comp_def, plane1, doc=part_doc, app=app)
    p2_ent, p2_lbl = resolve_sketch_plane(comp_def, plane2, doc=part_doc, app=app)
    with inventor_transaction(app, part_doc, "Create WorkAxis By Two Planes"):
        wa = comp_def.WorkAxes.AddByTwoPlanes(p1_ent, p2_ent, bool(construction))
        wa_name = _set_feature_name(wa, name)
    part_doc.Update2(True)
    return wa, {
        "ok": True,
        "work_axis_name": wa_name,
        "plane1": p1_lbl,
        "plane2": p2_lbl,
        "construction": bool(construction),
    }


# ---------------------------------------------------------------------------
# 2D Sketch Reference & Context Manager
# ---------------------------------------------------------------------------


@dataclass
class SketchSelectionRef:
    """Stable reference to an Inventor PlanarSketch, its plane, entities, and quality audit."""

    name: str
    sketch: Any
    plane_label: str = ""
    entities: list[Any] = field(default_factory=list)
    quality: dict[str, Any] | None = None

    def __str__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        if isinstance(other, SketchSelectionRef):
            return self.name == other.name
        if isinstance(other, str):
            return self.name == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.name)


def find_sketch_by_name(comp_def: Any, sketch_name: str) -> Any:
    """Find a PlanarSketch by exact or case-insensitive name using 1-based iteration."""
    sketches_col = getattr(comp_def, "Sketches", None)
    if sketches_col is None:
        raise RuntimeError("PartComponentDefinition does not expose Sketches.")
    raw = str(sketch_name or "").strip()
    if not raw:
        raise ValueError("sketch_name must be a non-empty string.")
    lowered = raw.lower()
    ci_match = None
    available: list[str] = []
    for _idx, sk in iter_com_collection(sketches_col):
        sk_name = str(getattr(sk, "Name", "") or "")
        available.append(sk_name)
        if sk_name == raw:
            return sk
        if ci_match is None and sk_name.lower() == lowered:
            ci_match = sk
    if ci_match is not None:
        return ci_match
    raise ValueError(f"PlanarSketch '{raw}' not found. Available sketches: {available}")


def _resolve_sketch_object(comp_def: Any, sketch_or_name: Any) -> Any:
    if isinstance(sketch_or_name, SketchSelectionRef):
        return sketch_or_name.sketch
    if isinstance(sketch_or_name, str):
        return find_sketch_by_name(comp_def, sketch_or_name)
    if sketch_or_name is None:
        raise ValueError("sketch cannot be None.")
    return sketch_or_name


def start_sketch(
    app: Any,
    doc: Any,
    plane: Any = "XY",
    *,
    face_spec: Mapping[str, Any] | None = None,
    use_face_edges: bool = False,
    name: str | None = None,
) -> SketchSelectionRef:
    """Create a new PlanarSketch on a standard plane, named WorkPlane, or planar B-Rep face."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    planar_entity, plane_label = resolve_sketch_plane(
        comp_def, plane, face_spec=face_spec, doc=part_doc, app=app
    )
    sk = comp_def.Sketches.Add(planar_entity, bool(use_face_edges))
    sk_name = _set_feature_name(sk, name)
    return SketchSelectionRef(name=sk_name, sketch=sk, plane_label=plane_label)


def end_sketch(sketch_ref: Any, *, solve: bool = True, audit: bool = True) -> SketchSelectionRef:
    """Solve and exit edit mode (if active) on a PlanarSketch, optionally running quality audit."""
    sk = sketch_ref.sketch if isinstance(sketch_ref, SketchSelectionRef) else sketch_ref
    if solve:
        solve_fn = getattr(sk, "Solve", None)
        if callable(solve_fn):
            try:
                solve_fn()
            except Exception:
                pass
    exit_fn = getattr(sk, "ExitEdit", None)
    if callable(exit_fn):
        try:
            exit_fn()
        except Exception:
            pass

    quality = inspect_sketch(sk) if audit else None
    if isinstance(sketch_ref, SketchSelectionRef):
        sketch_ref.quality = quality
        return sketch_ref
    return SketchSelectionRef(
        name=str(getattr(sk, "Name", "") or ""),
        sketch=sk,
        quality=quality,
    )


@contextmanager
def sketch(
    app: Any,
    doc: Any,
    plane: Any = "XY",
    *,
    face_spec: Mapping[str, Any] | None = None,
    use_face_edges: bool = False,
    name: str | None = None,
    audit: bool = True,
) -> Iterator[SketchSelectionRef]:
    """Context manager creating a PlanarSketch, solving on exit, and capturing quality audit."""
    ref = start_sketch(
        app,
        doc,
        plane=plane,
        face_spec=face_spec,
        use_face_edges=use_face_edges,
        name=name,
    )
    try:
        yield ref
    finally:
        end_sketch(ref, solve=True, audit=audit)


# ---------------------------------------------------------------------------
# 2D Sketch Primitives (All Inputs in MMGS mm / deg -> Internal cm / rad)
# ---------------------------------------------------------------------------


def sketch_line(
    app: Any,
    sk_or_ref: Any,
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
    *,
    construction: bool = False,
    centerline: bool = False,
) -> Any:
    """Draw a 2D SketchLine between ``(x1_mm, y1_mm)`` and ``(x2_mm, y2_mm)``."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    p1 = _pt2d(app, x1_mm, y1_mm)
    p2 = _pt2d(app, x2_mm, y2_mm)
    if math.hypot(float(x2_mm) - float(x1_mm), float(y2_mm) - float(y1_mm)) <= 1e-9:
        raise ValueError("sketch_line endpoints cannot coincide.")
    line = sk.SketchLines.AddByTwoPoints(p1, p2)
    if construction or centerline:
        try:
            line.Construction = True
        except Exception:
            pass
    if centerline:
        try:
            line.Centerline = True
        except Exception:
            pass
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(line)
    return line


def sketch_centerline(
    app: Any,
    sk_or_ref: Any,
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
) -> Any:
    """Draw a construction centerline SketchLine (suitable for Revolve or Symmetry axes)."""
    return sketch_line(
        app,
        sk_or_ref,
        x1_mm,
        y1_mm,
        x2_mm,
        y2_mm,
        construction=True,
        centerline=True,
    )


def _sketch_point_xy_cm(sp: Any) -> tuple[float, float] | None:
    """Read (x_cm, y_cm) from an Inventor SketchPoint or Point2d safely."""
    geom = getattr(sp, "Geometry", sp)
    if geom is None:
        return None
    try:
        x = float(geom.X)
        y = float(geom.Y)
        if math.isfinite(x) and math.isfinite(y):
            return x, y
    except Exception:
        pass
    return None


def _safe_add_gc(gc: Any, method_name: str, *args: Any) -> bool:
    """Safely invoke a GeometricConstraints.Add* method without aborting on over-constraint."""
    if gc is None:
        return False
    fn = getattr(gc, method_name, None)
    if not callable(fn):
        return False
    try:
        fn(*args)
        return True
    except Exception:
        return False


def _safe_add_two_point_dim(
    app: Any,
    dc: Any,
    p1: Any,
    p2: Any,
    orientation_code: int,
    text_x_mm: float,
    text_y_mm: float,
    *,
    driven: bool = False,
) -> bool:
    """Safely add a driving TwoPointDistanceDimConstraint (mm -> cm) without aborting on over-constraint."""
    if dc is None or p1 is None or p2 is None:
        return False
    fn = getattr(dc, "AddTwoPointDistance", None)
    if not callable(fn):
        return False
    try:
        fn(p1, p2, int(orientation_code), _pt2d(app, text_x_mm, text_y_mm), bool(driven))
        return True
    except Exception:
        return False


def _safe_add_diameter_dim(
    app: Any,
    dc: Any,
    entity: Any,
    text_x_mm: float,
    text_y_mm: float,
    *,
    driven: bool = False,
) -> bool:
    """Safely add a driving DiameterDimConstraint (mm -> cm) without aborting on over-constraint."""
    if dc is None or entity is None:
        return False
    fn = getattr(dc, "AddDiameter", None)
    if not callable(fn):
        return False
    try:
        fn(entity, _pt2d(app, text_x_mm, text_y_mm), bool(driven))
        return True
    except Exception:
        return False


def _project_sketch_origin_point(sk: Any) -> Any | None:
    """Reuse or project the Origin center point (0, 0) onto a PlanarSketch."""
    pts_col = getattr(sk, "SketchPoints", None)
    if pts_col is not None:
        try:
            for _idx, sp in iter_com_collection(pts_col):
                is_ref = bool(getattr(sp, "Reference", False)) or (
                    getattr(sp, "ReferencedEntity", None) is not None
                )
                if not is_ref:
                    continue
                xy = _sketch_point_xy_cm(sp)
                if xy is not None and math.hypot(xy[0], xy[1]) <= 1e-5:
                    return sp
        except Exception:
            pass

    add_proj = getattr(sk, "AddByProjectingEntity", None)
    if not callable(add_proj):
        return None

    candidates: list[Any] = []
    comp_def = getattr(sk, "Parent", None)
    work_points = getattr(comp_def, "WorkPoints", None) if comp_def is not None else None
    if work_points is not None:
        try:
            if int(getattr(work_points, "Count", 0) or 0) >= 1:
                candidates.append(get_com_item(work_points, 1))
        except Exception:
            pass
    sk_origin = getattr(sk, "OriginPoint", None)
    if sk_origin is not None:
        candidates.append(sk_origin)

    for cand in candidates:
        try:
            projected = add_proj(cand)
            if projected is not None:
                return projected
        except Exception:
            continue
    return None


def _project_sketch_axis_lines(app: Any, sk: Any) -> tuple[Any | None, Any | None]:
    """Return projected (horizontal_axis_line, vertical_axis_line) along sketch Y=0 / X=0 if in-plane."""
    h_axis: Any | None = None
    v_axis: Any | None = None

    # 1. Reuse existing projected/reference axis lines along Y=0 or X=0
    lines_col = getattr(sk, "SketchLines", None)
    if lines_col is not None:
        try:
            for _idx, ln in iter_com_collection(lines_col):
                is_ref = bool(getattr(ln, "Reference", False)) or (
                    getattr(ln, "ReferencedEntity", None) is not None
                )
                if not is_ref:
                    continue
                xy1 = _sketch_point_xy_cm(getattr(ln, "StartSketchPoint", None))
                xy2 = _sketch_point_xy_cm(getattr(ln, "EndSketchPoint", None))
                if xy1 is None or xy2 is None:
                    continue
                if h_axis is None and abs(xy1[1]) <= 1e-4 and abs(xy2[1]) <= 1e-4 and abs(xy2[0] - xy1[0]) > 1e-4:
                    h_axis = ln
                elif v_axis is None and abs(xy1[0]) <= 1e-4 and abs(xy2[0]) <= 1e-4 and abs(xy2[1] - xy1[1]) > 1e-4:
                    v_axis = ln
        except Exception:
            pass

    if h_axis is not None and v_axis is not None:
        return h_axis, v_axis

    add_proj = getattr(sk, "AddByProjectingEntity", None)
    m2s = getattr(sk, "ModelToSketchSpace", None)
    comp_def = getattr(sk, "Parent", None)
    work_axes = getattr(comp_def, "WorkAxes", None) if comp_def is not None else None
    tg = getattr(app, "TransientGeometry", None) if app is not None else None
    if not (callable(add_proj) and callable(m2s) and work_axes is not None and tg is not None):
        return h_axis, v_axis

    try:
        origin_2d = m2s(tg.CreatePoint(0.0, 0.0, 0.0))
        ox, oy = float(origin_2d.X), float(origin_2d.Y)
        axis_vectors = ((1, (1.0, 0.0, 0.0)), (2, (0.0, 1.0, 0.0)), (3, (0.0, 0.0, 1.0)))
        wa_count = int(getattr(work_axes, "Count", 0) or 0)
        for wa_idx, vec in axis_vectors:
            if wa_idx > wa_count or (h_axis is not None and v_axis is not None):
                continue
            tip_2d = m2s(tg.CreatePoint(*vec))
            dx = float(tip_2d.X) - ox
            dy = float(tip_2d.Y) - oy
            if math.hypot(dx, dy) < 1e-3:
                continue
            if h_axis is None and abs(dy) <= 1e-4 and abs(oy) <= 1e-4:
                try:
                    h_axis = add_proj(get_com_item(work_axes, wa_idx))
                except Exception:
                    pass
            elif v_axis is None and abs(dx) <= 1e-4 and abs(ox) <= 1e-4:
                try:
                    v_axis = add_proj(get_com_item(work_axes, wa_idx))
                except Exception:
                    pass
    except Exception:
        pass
    return h_axis, v_axis


def _constrain_point_to_origin(
    app: Any,
    sk: Any,
    sp: Any,
    x_mm: float,
    y_mm: float,
    origin_sp: Any,
    *,
    dim_offset_mm: float = 8.0,
) -> tuple[int, int]:
    """Constrain a SketchPoint at (x_mm, y_mm) relative to origin_sp; returns (dims_added, gcs_added)."""
    if sp is None or origin_sp is None:
        return 0, 0
    gc = getattr(sk, "GeometricConstraints", None)
    dc = getattr(sk, "DimensionConstraints", None)
    dims_added = 0
    gcs_added = 0

    if abs(x_mm) <= 1e-6 and abs(y_mm) <= 1e-6:
        if _safe_add_gc(gc, "AddCoincident", sp, origin_sp):
            gcs_added += 1
        return dims_added, gcs_added

    if abs(x_mm) <= 1e-6:
        if _safe_add_gc(gc, "AddVerticalAlign", sp, origin_sp):
            gcs_added += 1
    else:
        if _safe_add_two_point_dim(
            app,
            dc,
            origin_sp,
            sp,
            int(DimensionOrientationEnum.kHorizontalDim),
            x_mm / 2.0,
            y_mm - dim_offset_mm,
        ):
            dims_added += 1

    if abs(y_mm) <= 1e-6:
        if _safe_add_gc(gc, "AddHorizontalAlign", sp, origin_sp):
            gcs_added += 1
    else:
        if _safe_add_two_point_dim(
            app,
            dc,
            origin_sp,
            sp,
            int(DimensionOrientationEnum.kVerticalDim),
            x_mm + dim_offset_mm,
            y_mm / 2.0,
        ):
            dims_added += 1

    return dims_added, gcs_added


def _constrain_rectangle_entities(
    app: Any,
    sk: Any,
    entities: Any,
    *,
    cx_mm: float,
    cy_mm: float,
    width_mm: float,
    height_mm: float,
    centered: bool,
) -> dict[str, int]:
    """Add driving width/height dimensions and origin/symmetry constraints to a rectangle sketch."""
    dc = getattr(sk, "DimensionConstraints", None)
    gc = getattr(sk, "GeometricConstraints", None)
    dims_added = 0
    gcs_added = 0

    if entities is None or (dc is None and gc is None):
        return {"dimensions_added": 0, "constraints_added": 0}

    h_lines: list[tuple[float, Any, Any, Any]] = []
    v_lines: list[tuple[float, Any, Any, Any]] = []
    corner_pts: list[tuple[float, float, Any]] = []
    seen_corner_keys: set[tuple[int, int]] = set()

    try:
        items = [ent for _idx, ent in iter_com_collection(entities)]
    except Exception:
        items = list(entities) if isinstance(entities, (list, tuple)) else []

    for ent in items:
        if bool(getattr(ent, "Construction", False)):
            continue
        p1 = getattr(ent, "StartSketchPoint", None)
        p2 = getattr(ent, "EndSketchPoint", None)
        if p1 is None or p2 is None:
            continue
        xy1 = _sketch_point_xy_cm(p1)
        xy2 = _sketch_point_xy_cm(p2)
        if xy1 is None or xy2 is None:
            continue
        dx = abs(xy2[0] - xy1[0])
        dy = abs(xy2[1] - xy1[1])
        if dy <= 1e-5 and dx > 1e-5:
            h_lines.append(((xy1[1] + xy2[1]) / 2.0, ent, p1, p2))
        elif dx <= 1e-5 and dy > 1e-5:
            v_lines.append(((xy1[0] + xy2[0]) / 2.0, ent, p1, p2))
        for sp, (px, py) in ((p1, xy1), (p2, xy2)):
            key = (round(px * 10000), round(py * 10000))
            if key not in seen_corner_keys:
                seen_corner_keys.add(key)
                corner_pts.append((px, py, sp))

    h_lines.sort(key=lambda item: item[0])
    v_lines.sort(key=lambda item: item[0])

    x_lo = cx_mm - width_mm / 2.0
    y_lo = cy_mm - height_mm / 2.0
    offset_w = max(8.0, height_mm * 0.12)
    offset_h = max(8.0, width_mm * 0.12)

    # 1. Driving Width & Height linear dimensions
    if h_lines:
        _y_bot, _h_bot_line, hp1, hp2 = h_lines[0]
        if _safe_add_two_point_dim(
            app,
            dc,
            hp1,
            hp2,
            int(DimensionOrientationEnum.kHorizontalDim),
            cx_mm,
            y_lo - offset_w,
        ):
            dims_added += 1
    if v_lines:
        _x_right, _v_right_line, vp1, vp2 = v_lines[-1]
        if _safe_add_two_point_dim(
            app,
            dc,
            vp1,
            vp2,
            int(DimensionOrientationEnum.kVerticalDim),
            cx_mm + width_mm / 2.0 + offset_h,
            cy_mm,
        ):
            dims_added += 1

    # 2. Origin / symmetry constraints so the rectangle sketch is fully constrained
    origin_sp = _project_sketch_origin_point(sk)
    bl_sp = min(corner_pts, key=lambda item: (item[0] + item[1], item[0], item[1]))[2] if corner_pts else None

    if centered:
        # Locate center SketchPoint created by AddAsTwoPointCenteredRectangle (if present)
        center_sp = None
        target_cx_cm = mm_to_cm(cx_mm)
        target_cy_cm = mm_to_cm(cy_mm)
        pts_col = getattr(sk, "SketchPoints", None)
        if pts_col is not None:
            try:
                for _idx, sp in iter_com_collection(pts_col):
                    if sp is origin_sp or bool(getattr(sp, "Reference", False)):
                        continue
                    xy = _sketch_point_xy_cm(sp)
                    if xy is None:
                        continue
                    if math.hypot(xy[0] - target_cx_cm, xy[1] - target_cy_cm) <= 1e-4:
                        if (round(xy[0] * 10000), round(xy[1] * 10000)) not in seen_corner_keys:
                            center_sp = sp
                            break
            except Exception:
                pass

        if center_sp is not None and origin_sp is not None:
            d_add, g_add = _constrain_point_to_origin(app, sk, center_sp, cx_mm, cy_mm, origin_sp)
            dims_added += d_add
            gcs_added += g_add
        elif abs(cx_mm) <= 1e-6 and abs(cy_mm) <= 1e-6:
            h_axis, v_axis = _project_sketch_axis_lines(app, sk)
            sym_x_ok = False
            sym_y_ok = False
            if v_axis is not None and len(v_lines) >= 2:
                sym_x_ok = _safe_add_gc(gc, "AddSymmetry", v_lines[0][1], v_lines[-1][1], v_axis)
                if sym_x_ok:
                    gcs_added += 1
            if h_axis is not None and len(h_lines) >= 2:
                sym_y_ok = _safe_add_gc(gc, "AddSymmetry", h_lines[0][1], h_lines[-1][1], h_axis)
                if sym_y_ok:
                    gcs_added += 1
            if not sym_x_ok and origin_sp is not None and bl_sp is not None:
                if _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    bl_sp,
                    int(DimensionOrientationEnum.kHorizontalDim),
                    x_lo / 2.0,
                    y_lo - offset_w * 1.6,
                ):
                    dims_added += 1
            if not sym_y_ok and origin_sp is not None and bl_sp is not None:
                if _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    bl_sp,
                    int(DimensionOrientationEnum.kVerticalDim),
                    x_lo - offset_h,
                    y_lo / 2.0,
                ):
                    dims_added += 1
        elif origin_sp is not None and bl_sp is not None:
            d_add, g_add = _constrain_point_to_origin(app, sk, bl_sp, x_lo, y_lo, origin_sp)
            dims_added += d_add
            gcs_added += g_add
    else:
        if origin_sp is not None and bl_sp is not None:
            d_add, g_add = _constrain_point_to_origin(app, sk, bl_sp, x_lo, y_lo, origin_sp)
            dims_added += d_add
            gcs_added += g_add

    return {"dimensions_added": dims_added, "constraints_added": gcs_added}


def _constrain_circle_entity(
    app: Any,
    sk: Any,
    circle: Any,
    *,
    cx_mm: float,
    cy_mm: float,
    radius_mm: float,
) -> dict[str, int]:
    """Add a driving diameter dimension and origin constraints to a SketchCircle."""
    dc = getattr(sk, "DimensionConstraints", None)
    dims_added = 0
    gcs_added = 0

    if _safe_add_diameter_dim(
        app,
        dc,
        circle,
        cx_mm + radius_mm * 0.8 + 5.0,
        cy_mm + radius_mm * 0.8 + 5.0,
    ):
        dims_added += 1

    center_sp = getattr(circle, "CenterSketchPoint", None)
    origin_sp = _project_sketch_origin_point(sk)
    if center_sp is not None and origin_sp is not None:
        d_add, g_add = _constrain_point_to_origin(
            app,
            sk,
            center_sp,
            cx_mm,
            cy_mm,
            origin_sp,
            dim_offset_mm=max(8.0, radius_mm + 5.0),
        )
        dims_added += d_add
        gcs_added += g_add

    return {"dimensions_added": dims_added, "constraints_added": gcs_added}


def constrain_hole_center_points(
    app: Any,
    sk_or_ref: Any,
    sketch_points: Sequence[Any],
    centers_mm: Sequence[Sequence[float]],
) -> dict[str, Any]:
    """Add driving pitch-to-pitch and origin/symmetry constraints to hole-center SketchPoints.

    Recognizes single holes, rectangular bolt grids (such as symmetric 2x2 patterns emitting
    clean X x Y pitch dimensions like 90 x 50 mm), linear rows/columns, and general multi-hole
    layouts. Every COM constraint/dimension call is guarded so over-constraining never aborts.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    pts = list(sketch_points)
    coords = [(float(c[0]), float(c[1])) for c in centers_mm]
    if not pts or len(pts) != len(coords):
        return {"dimensions_added": 0, "constraints_added": 0, "pattern_kind": "empty"}

    gc = getattr(sk, "GeometricConstraints", None)
    dc = getattr(sk, "DimensionConstraints", None)
    origin_sp = _project_sketch_origin_point(sk)
    dims_added = 0
    gcs_added = 0

    # 1. Single hole center
    if len(pts) == 1:
        d_add, g_add = _constrain_point_to_origin(app, sk, pts[0], coords[0][0], coords[0][1], origin_sp)
        return {
            "dimensions_added": d_add,
            "constraints_added": g_add,
            "pattern_kind": "single",
        }

    # Group distinct X and Y values within 1e-3 mm tolerance to detect grids / rows / columns
    def _cluster_vals(values: list[float], tol: float = 1e-3) -> list[float]:
        clusters: list[float] = []
        for v in sorted(values):
            if not clusters or abs(v - clusters[-1]) > tol:
                clusters.append(v)
        return clusters

    xs = _cluster_vals([c[0] for c in coords])
    ys = _cluster_vals([c[1] for c in coords])

    def _nearest_index(val: float, grid: list[float]) -> int:
        return min(range(len(grid)), key=lambda i: abs(grid[i] - val))

    # 2. Rectangular grid pattern (e.g. 2x2 symmetric 4-hole bolt pattern -> 90 x 50 pitch)
    if len(xs) >= 2 and len(ys) >= 2 and len(xs) * len(ys) == len(pts):
        grid: dict[tuple[int, int], tuple[Any, float, float]] = {}
        valid_grid = True
        for sp, (x_mm, y_mm) in zip(pts, coords):
            ix = _nearest_index(x_mm, xs)
            iy = _nearest_index(y_mm, ys)
            if abs(x_mm - xs[ix]) > 1e-3 or abs(y_mm - ys[iy]) > 1e-3 or (ix, iy) in grid:
                valid_grid = False
                break
            grid[(ix, iy)] = (sp, x_mm, y_mm)

        if valid_grid:
            nx, ny = len(xs), len(ys)
            # Align each row horizontally and each column vertically
            for iy in range(ny):
                ref_sp = grid[(0, iy)][0]
                for ix in range(1, nx):
                    if _safe_add_gc(gc, "AddHorizontalAlign", ref_sp, grid[(ix, iy)][0]):
                        gcs_added += 1
            for ix in range(nx):
                ref_sp = grid[(ix, 0)][0]
                for iy in range(1, ny):
                    if _safe_add_gc(gc, "AddVerticalAlign", ref_sp, grid[(ix, iy)][0]):
                        gcs_added += 1

            # Driving pitch-to-pitch X dimensions along bottom row
            for ix in range(nx - 1):
                sp_a, xa, ya = grid[(ix, 0)]
                sp_b, xb, _yb = grid[(ix + 1, 0)]
                if _safe_add_two_point_dim(
                    app,
                    dc,
                    sp_a,
                    sp_b,
                    int(DimensionOrientationEnum.kHorizontalDim),
                    (xa + xb) / 2.0,
                    ya - 10.0,
                ):
                    dims_added += 1

            # Driving pitch-to-pitch Y dimensions along right column
            for iy in range(ny - 1):
                sp_a, xa, ya = grid[(nx - 1, iy)]
                sp_b, _xb, yb = grid[(nx - 1, iy + 1)]
                if _safe_add_two_point_dim(
                    app,
                    dc,
                    sp_a,
                    sp_b,
                    int(DimensionOrientationEnum.kVerticalDim),
                    xa + 10.0,
                    (ya + yb) / 2.0,
                ):
                    dims_added += 1

            # Anchor pattern relative to origin (prefer symmetry when centered about X/Y axes)
            bl_sp, x_lo, y_lo = grid[(0, 0)]
            br_sp, x_hi, _ = grid[(nx - 1, 0)]
            tl_sp, _, y_hi = grid[(0, ny - 1)]
            h_axis, v_axis = _project_sketch_axis_lines(app, sk)

            if abs(x_lo + x_hi) <= 1e-3:
                if v_axis is not None and _safe_add_gc(gc, "AddSymmetry", bl_sp, br_sp, v_axis):
                    gcs_added += 1
                elif origin_sp is not None and _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    br_sp,
                    int(DimensionOrientationEnum.kHorizontalDim),
                    x_hi / 2.0,
                    y_lo - 16.0,
                ):
                    dims_added += 1
            elif origin_sp is not None:
                if abs(x_lo) <= 1e-6:
                    if _safe_add_gc(gc, "AddVerticalAlign", bl_sp, origin_sp):
                        gcs_added += 1
                elif _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    bl_sp,
                    int(DimensionOrientationEnum.kHorizontalDim),
                    x_lo / 2.0,
                    y_lo - 16.0,
                ):
                    dims_added += 1

            if abs(y_lo + y_hi) <= 1e-3:
                if h_axis is not None and _safe_add_gc(gc, "AddSymmetry", bl_sp, tl_sp, h_axis):
                    gcs_added += 1
                elif origin_sp is not None and _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    tl_sp,
                    int(DimensionOrientationEnum.kVerticalDim),
                    x_lo - 14.0,
                    y_hi / 2.0,
                ):
                    dims_added += 1
            elif origin_sp is not None:
                if abs(y_lo) <= 1e-6:
                    if _safe_add_gc(gc, "AddHorizontalAlign", bl_sp, origin_sp):
                        gcs_added += 1
                elif _safe_add_two_point_dim(
                    app,
                    dc,
                    origin_sp,
                    bl_sp,
                    int(DimensionOrientationEnum.kVerticalDim),
                    x_lo - 14.0,
                    y_lo / 2.0,
                ):
                    dims_added += 1

            return {
                "dimensions_added": dims_added,
                "constraints_added": gcs_added,
                "pattern_kind": f"rectangular_grid_{nx}x{ny}",
            }

    # 3. Linear horizontal row (all holes share same Y)
    if len(ys) == 1 and len(xs) == len(pts):
        ordered = sorted(zip(pts, coords), key=lambda item: item[1][0])
        first_sp, (x0, y0) = ordered[0]
        last_sp, (x_last, _y_last) = ordered[-1]
        for idx in range(1, len(ordered)):
            prev_sp, (px, py) = ordered[idx - 1]
            cur_sp, (cx_i, _cy_i) = ordered[idx]
            if _safe_add_gc(gc, "AddHorizontalAlign", first_sp, cur_sp):
                gcs_added += 1
            if _safe_add_two_point_dim(
                app,
                dc,
                prev_sp,
                cur_sp,
                int(DimensionOrientationEnum.kHorizontalDim),
                (px + cx_i) / 2.0,
                py - 10.0,
            ):
                dims_added += 1
        if abs(x0 + x_last) <= 1e-3:
            _h_ax, v_ax = _project_sketch_axis_lines(app, sk)
            if v_ax is not None and _safe_add_gc(gc, "AddSymmetry", first_sp, last_sp, v_ax):
                gcs_added += 1
            elif origin_sp is not None and _safe_add_two_point_dim(
                app, dc, origin_sp, last_sp, int(DimensionOrientationEnum.kHorizontalDim), x_last / 2.0, y0 - 16.0
            ):
                dims_added += 1
            if origin_sp is not None:
                if abs(y0) <= 1e-6:
                    if _safe_add_gc(gc, "AddHorizontalAlign", first_sp, origin_sp):
                        gcs_added += 1
                elif _safe_add_two_point_dim(
                    app, dc, origin_sp, first_sp, int(DimensionOrientationEnum.kVerticalDim), x0 - 12.0, y0 / 2.0
                ):
                    dims_added += 1
        else:
            d_add, g_add = _constrain_point_to_origin(app, sk, first_sp, x0, y0, origin_sp)
            dims_added += d_add
            gcs_added += g_add
        return {
            "dimensions_added": dims_added,
            "constraints_added": gcs_added,
            "pattern_kind": "linear_row",
        }

    # 4. Linear vertical column (all holes share same X)
    if len(xs) == 1 and len(ys) == len(pts):
        ordered = sorted(zip(pts, coords), key=lambda item: item[1][1])
        first_sp, (x0, y0) = ordered[0]
        last_sp, (_x_last, y_last) = ordered[-1]
        for idx in range(1, len(ordered)):
            prev_sp, (px, py) = ordered[idx - 1]
            cur_sp, (_cx_i, cy_i) = ordered[idx]
            if _safe_add_gc(gc, "AddVerticalAlign", first_sp, cur_sp):
                gcs_added += 1
            if _safe_add_two_point_dim(
                app,
                dc,
                prev_sp,
                cur_sp,
                int(DimensionOrientationEnum.kVerticalDim),
                px + 10.0,
                (py + cy_i) / 2.0,
            ):
                dims_added += 1
        if abs(y0 + y_last) <= 1e-3:
            h_ax, _v_ax = _project_sketch_axis_lines(app, sk)
            if h_ax is not None and _safe_add_gc(gc, "AddSymmetry", first_sp, last_sp, h_ax):
                gcs_added += 1
            elif origin_sp is not None and _safe_add_two_point_dim(
                app, dc, origin_sp, last_sp, int(DimensionOrientationEnum.kVerticalDim), x0 + 16.0, y_last / 2.0
            ):
                dims_added += 1
            if origin_sp is not None:
                if abs(x0) <= 1e-6:
                    if _safe_add_gc(gc, "AddVerticalAlign", first_sp, origin_sp):
                        gcs_added += 1
                elif _safe_add_two_point_dim(
                    app, dc, origin_sp, first_sp, int(DimensionOrientationEnum.kHorizontalDim), x0 / 2.0, y0 - 12.0
                ):
                    dims_added += 1
        else:
            d_add, g_add = _constrain_point_to_origin(app, sk, first_sp, x0, y0, origin_sp)
            dims_added += d_add
            gcs_added += g_add
        return {
            "dimensions_added": dims_added,
            "constraints_added": gcs_added,
            "pattern_kind": "linear_column",
        }

    # 5. General multi-hole layout (constrain each point to origin, or relative to pts[0] if no origin_sp)
    if origin_sp is not None:
        for sp, (x_mm, y_mm) in zip(pts, coords):
            d_add, g_add = _constrain_point_to_origin(app, sk, sp, x_mm, y_mm, origin_sp)
            dims_added += d_add
            gcs_added += g_add
    else:
        ref_sp = pts[0]
        rx, ry = coords[0]
        for sp, (x_mm, y_mm) in zip(pts[1:], coords[1:]):
            if abs(x_mm - rx) > 1e-6:
                if _safe_add_two_point_dim(
                    app, dc, ref_sp, sp, int(DimensionOrientationEnum.kHorizontalDim), (rx + x_mm) / 2.0, y_mm - 8.0
                ):
                    dims_added += 1
            elif _safe_add_gc(gc, "AddVerticalAlign", ref_sp, sp):
                gcs_added += 1
            if abs(y_mm - ry) > 1e-6:
                if _safe_add_two_point_dim(
                    app, dc, ref_sp, sp, int(DimensionOrientationEnum.kVerticalDim), x_mm + 8.0, (ry + y_mm) / 2.0
                ):
                    dims_added += 1
            elif _safe_add_gc(gc, "AddHorizontalAlign", ref_sp, sp):
                gcs_added += 1

    return {
        "dimensions_added": dims_added,
        "constraints_added": gcs_added,
        "pattern_kind": "general_multi_point",
    }


def sketch_rectangle(
    app: Any,
    sk_or_ref: Any,
    cx_mm: float,
    cy_mm: float,
    width_mm: float,
    height_mm: float,
    *,
    add_dimensions: bool = True,
) -> Any:
    """Draw a center-referenced rectangle (width_mm x height_mm) around ``(cx_mm, cy_mm)``.

    Automatically adds driving width/height linear dimensions and origin/symmetry constraints
    when ``add_dimensions=True`` so sketches remain fully constrained and 2D Retrieve pulls
    overall part dimensions.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    cx = _require_finite("cx_mm", cx_mm)
    cy = _require_finite("cy_mm", cy_mm)
    w = _require_positive("width_mm", width_mm)
    h = _require_positive("height_mm", height_mm)

    lines_col = sk.SketchLines
    add_centered = getattr(lines_col, "AddAsTwoPointCenteredRectangle", None)
    if callable(add_centered):
        entities = add_centered(_pt2d(app, cx, cy), _pt2d(app, cx + w / 2.0, cy + h / 2.0))
    else:
        entities = lines_col.AddAsTwoPointRectangle(
            _pt2d(app, cx - w / 2.0, cy - h / 2.0),
            _pt2d(app, cx + w / 2.0, cy + h / 2.0),
        )
    if add_dimensions:
        _constrain_rectangle_entities(
            app,
            sk,
            entities,
            cx_mm=cx,
            cy_mm=cy,
            width_mm=w,
            height_mm=h,
            centered=True,
        )
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(entities)
    return entities


def sketch_corner_rectangle(
    app: Any,
    sk_or_ref: Any,
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
    *,
    add_dimensions: bool = True,
) -> Any:
    """Draw a two-point corner rectangle from ``(x1_mm, y1_mm)`` to ``(x2_mm, y2_mm)``.

    Automatically adds driving width/height linear dimensions and origin constraints when
    ``add_dimensions=True``.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    x1 = _require_finite("x1_mm", x1_mm)
    y1 = _require_finite("y1_mm", y1_mm)
    x2 = _require_finite("x2_mm", x2_mm)
    y2 = _require_finite("y2_mm", y2_mm)
    if abs(x2 - x1) <= 1e-9 or abs(y2 - y1) <= 1e-9:
        raise ValueError("sketch_corner_rectangle requires non-zero width and height.")
    entities = sk.SketchLines.AddAsTwoPointRectangle(_pt2d(app, x1, y1), _pt2d(app, x2, y2))
    if add_dimensions:
        _constrain_rectangle_entities(
            app,
            sk,
            entities,
            cx_mm=(x1 + x2) / 2.0,
            cy_mm=(y1 + y2) / 2.0,
            width_mm=abs(x2 - x1),
            height_mm=abs(y2 - y1),
            centered=False,
        )
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(entities)
    return entities


def sketch_circle(
    app: Any,
    sk_or_ref: Any,
    cx_mm: float,
    cy_mm: float,
    radius_mm: float,
    *,
    construction: bool = False,
    add_dimensions: bool = True,
) -> Any:
    """Draw a 2D SketchCircle centered at ``(cx_mm, cy_mm)`` with ``radius_mm``.

    Automatically adds a driving diameter dimension and center-to-origin constraint for
    non-construction circles when ``add_dimensions=True``.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    cx = _require_finite("cx_mm", cx_mm)
    cy = _require_finite("cy_mm", cy_mm)
    r = _require_positive("radius_mm", radius_mm)
    circle = sk.SketchCircles.AddByCenterRadius(_pt2d(app, cx, cy), mm_to_cm(r))
    if construction:
        try:
            circle.Construction = True
        except Exception:
            pass
    elif add_dimensions:
        _constrain_circle_entity(app, sk, circle, cx_mm=cx, cy_mm=cy, radius_mm=r)
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(circle)
    return circle


def sketch_arc(
    app: Any,
    sk_or_ref: Any,
    cx_mm: float,
    cy_mm: float,
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
    *,
    counterclockwise: bool = True,
) -> Any:
    """Draw a 2D SketchArc by center, start point, end point, and CCW flag."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    arc = sk.SketchArcs.AddByCenterStartEndPoint(
        _pt2d(app, cx_mm, cy_mm),
        _pt2d(app, x1_mm, y1_mm),
        _pt2d(app, x2_mm, y2_mm),
        bool(counterclockwise),
    )
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(arc)
    return arc


def sketch_arc_by_angles(
    app: Any,
    sk_or_ref: Any,
    cx_mm: float,
    cy_mm: float,
    radius_mm: float,
    start_angle_deg: float,
    sweep_angle_deg: float,
) -> Any:
    """Draw a 2D SketchArc by center, radius (mm), start angle (deg), and sweep angle (deg)."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    r = _require_positive("radius_mm", radius_mm)
    start_deg = _require_finite("start_angle_deg", start_angle_deg)
    sweep_deg = _require_finite("sweep_angle_deg", sweep_angle_deg)
    if abs(sweep_deg) <= 1e-9:
        raise ValueError("sweep_angle_deg must be non-zero.")
    arc = sk.SketchArcs.AddByCenterStartSweepAngle(
        _pt2d(app, cx_mm, cy_mm),
        mm_to_cm(r),
        deg_to_rad(start_deg),
        deg_to_rad(sweep_deg),
    )
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(arc)
    return arc


def sketch_polygon(
    app: Any,
    sk_or_ref: Any,
    cx_mm: float,
    cy_mm: float,
    radius_mm: float,
    sides: int = 6,
    *,
    inscribed: bool = True,
) -> Any:
    """Draw a regular closed polygon using ``SketchLines.AddAsPolygon``."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    n = int(sides)
    if n < 3 or n > 120:
        raise ValueError(f"Polygon sides must be between 3 and 120; got {sides}")
    cx = _require_finite("cx_mm", cx_mm)
    cy = _require_finite("cy_mm", cy_mm)
    r = _require_positive("radius_mm", radius_mm)
    poly = sk.SketchLines.AddAsPolygon(n, _pt2d(app, cx, cy), _pt2d(app, cx + r, cy), bool(inscribed))
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(poly)
    return poly


def compute_straight_slot_geometry(
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
    width_mm: float,
) -> dict[str, Any]:
    """Compute exact 2-line + 2-semicircle straight slot coordinates in mm (pure math).

    Guarantees C1 tangent continuity at all 4 line-arc junctions:
    - Arc 1 centered at ``(x1, y1)``, radius ``r = width / 2``, sweeping 180 deg around the start end.
    - Arc 2 centered at ``(x2, y2)``, radius ``r = width / 2``, sweeping 180 deg around the far end.
    - Side line 1 joins ``p1_left -> p2_left`` (parallel to axis, offset ``+r`` along left normal).
    - Side line 2 joins ``p2_right -> p1_right`` (parallel to axis, offset ``-r`` along left normal).
    """
    x1 = _require_finite("x1_mm", x1_mm)
    y1 = _require_finite("y1_mm", y1_mm)
    x2 = _require_finite("x2_mm", x2_mm)
    y2 = _require_finite("y2_mm", y2_mm)
    w = _require_positive("width_mm", width_mm)

    dx = x2 - x1
    dy = y2 - y1
    c2c = math.hypot(dx, dy)
    if c2c <= 1e-6:
        raise ValueError("Slot center-to-center start and end points cannot coincide.")

    r = w / 2.0
    ux, uy = dx / c2c, dy / c2c
    # Left unit normal (-uy, ux)
    nx, ny = -uy, ux

    p1_left = (x1 + nx * r, y1 + ny * r)
    p1_right = (x1 - nx * r, y1 - ny * r)
    p2_left = (x2 + nx * r, y2 + ny * r)
    p2_right = (x2 - nx * r, y2 - ny * r)

    return {
        "start_center_mm": [round(x1, 6), round(y1, 6)],
        "end_center_mm": [round(x2, 6), round(y2, 6)],
        "width_mm": round(w, 6),
        "radius_mm": round(r, 6),
        "center_to_center_mm": round(c2c, 6),
        "overall_length_mm": round(c2c + w, 6),
        "axis_unit": [round(ux, 6), round(uy, 6)],
        "normal_unit": [round(nx, 6), round(ny, 6)],
        "p1_left_mm": [round(p1_left[0], 6), round(p1_left[1], 6)],
        "p1_right_mm": [round(p1_right[0], 6), round(p1_right[1], 6)],
        "p2_left_mm": [round(p2_left[0], 6), round(p2_left[1], 6)],
        "p2_right_mm": [round(p2_right[0], 6), round(p2_right[1], 6)],
    }


def sketch_slot(
    app: Any,
    sk_or_ref: Any,
    x1_mm: float,
    y1_mm: float,
    x2_mm: float,
    y2_mm: float,
    width_mm: float,
) -> dict[str, Any]:
    """Draw a deterministic tangent straight slot (2 parallel lines + 2 tangent 180-deg arcs).

    Compatible with Autodesk Inventor 2021-2027 (Major 25-31) without requiring
    Inventor 2027's SlotFeature API. Shares exact arc endpoints with line endpoints
    and applies Tangent, Parallel, and EqualRadius constraints.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    geom = compute_straight_slot_geometry(x1_mm, y1_mm, x2_mm, y2_mm, width_mm)

    c1 = _pt2d(app, *geom["start_center_mm"])
    c2 = _pt2d(app, *geom["end_center_mm"])
    p1_l = _pt2d(app, *geom["p1_left_mm"])
    p1_r = _pt2d(app, *geom["p1_right_mm"])
    p2_l = _pt2d(app, *geom["p2_left_mm"])
    p2_r = _pt2d(app, *geom["p2_right_mm"])

    # Arc 1: CCW from p1_left to p1_right wraps around the outer start end (x1 - u*r)
    arc1 = sk.SketchArcs.AddByCenterStartEndPoint(c1, p1_l, p1_r, True)
    # Arc 2: CCW from p2_right to p2_left wraps around the outer far end (x2 + u*r)
    arc2 = sk.SketchArcs.AddByCenterStartEndPoint(c2, p2_r, p2_l, True)

    # Reuse exact SketchPoints from arcs when exposed so endpoints are topologically merged
    a1_start = getattr(arc1, "StartSketchPoint", None) or p1_l
    a1_end = getattr(arc1, "EndSketchPoint", None) or p1_r
    a2_start = getattr(arc2, "StartSketchPoint", None) or p2_r
    a2_end = getattr(arc2, "EndSketchPoint", None) or p2_l

    line_top = sk.SketchLines.AddByTwoPoints(a1_start, a2_end)
    line_bot = sk.SketchLines.AddByTwoPoints(a2_start, a1_end)

    # Apply geometric constraints (tangent + parallel + equal radius)
    gc = getattr(sk, "GeometricConstraints", None)
    constraints_added: list[str] = []
    if gc is not None:
        for label, fn_name, args in (
            ("tangent_top_arc1", "AddTangent", (line_top, arc1)),
            ("tangent_top_arc2", "AddTangent", (line_top, arc2)),
            ("tangent_bot_arc1", "AddTangent", (line_bot, arc1)),
            ("tangent_bot_arc2", "AddTangent", (line_bot, arc2)),
            ("parallel_sides", "AddParallel", (line_top, line_bot)),
            ("equal_radius", "AddEqualRadius", (arc1, arc2)),
        ):
            fn = getattr(gc, fn_name, None)
            if callable(fn):
                try:
                    fn(*args)
                    constraints_added.append(label)
                except Exception:
                    pass

    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.extend([arc1, arc2, line_top, line_bot])

    return {
        "lines": [line_top, line_bot],
        "arcs": [arc1, arc2],
        "constraints_added": constraints_added,
        **geom,
    }


def sketch_spline(
    app: Any,
    sk_or_ref: Any,
    points_mm: Sequence[Sequence[float]],
    *,
    closed: bool = False,
    fit_method: int = int(SplineFitMethodEnum.kSweetSplineFit),
) -> Any:
    """Draw a 2D SketchSpline through ``[(x1_mm, y1_mm), ...]`` using an ObjectCollection."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    pts = list(points_mm)
    if len(pts) < 2:
        raise ValueError("sketch_spline requires at least 2 fit points.")
    col = build_object_collection(
        app,
        [_pt2d(app, float(pt[0]), float(pt[1])) for pt in pts],
    )
    spline = sk.SketchSplines.Add(col, int(fit_method))
    if closed:
        try:
            spline.Closed = True
        except Exception:
            pass
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(spline)
    return spline


def sketch_point(
    app: Any,
    sk_or_ref: Any,
    x_mm: float,
    y_mm: float,
    *,
    hole_center: bool = True,
) -> Any:
    """Add a 2D SketchPoint at ``(x_mm, y_mm)`` (hole center by default)."""
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    pt = sk.SketchPoints.Add(_pt2d(app, x_mm, y_mm), bool(hole_center))
    if isinstance(sk_or_ref, SketchSelectionRef):
        sk_or_ref.entities.append(pt)
    return pt


# ---------------------------------------------------------------------------
# Sketch Geometric Constraints & Driving Dimensions
# ---------------------------------------------------------------------------


def add_geometric_constraint(
    sk_or_ref: Any,
    constraint_type: str,
    *entities: Any,
) -> Any:
    """Add a geometric constraint to a PlanarSketch via ``PlanarSketch.GeometricConstraints``.

    Supported ``constraint_type`` values:
    ``coincident``, ``horizontal``, ``vertical``, ``parallel``, ``perpendicular``,
    ``tangent``, ``concentric``, ``equal`` / ``equal_length``, ``equal_radius``,
    ``symmetric``, ``collinear``, ``midpoint``, ``ground`` / ``fix``,
    ``horizontal_align``, ``vertical_align``.
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    gc = getattr(sk, "GeometricConstraints", None)
    if gc is None:
        raise RuntimeError("PlanarSketch does not expose GeometricConstraints.")

    key = str(constraint_type or "").strip().lower()
    if key.startswith("sg"):
        key = key[2:]

    dispatch: dict[str, tuple[str, int]] = {
        "coincident": ("AddCoincident", 2),
        "horizontal": ("AddHorizontal", 1),
        "vertical": ("AddVertical", 1),
        "parallel": ("AddParallel", 2),
        "perpendicular": ("AddPerpendicular", 2),
        "tangent": ("AddTangent", 2),
        "concentric": ("AddConcentric", 2),
        "equal": ("AddEqualLength", 2),
        "equal_length": ("AddEqualLength", 2),
        "equal_radius": ("AddEqualRadius", 2),
        "symmetric": ("AddSymmetry", 3),
        "symmetry": ("AddSymmetry", 3),
        "collinear": ("AddCollinear", 2),
        "colinear": ("AddCollinear", 2),
        "midpoint": ("AddMidpoint", 2),
        "ground": ("AddGround", 1),
        "fix": ("AddGround", 1),
        "fixed": ("AddGround", 1),
        "horizontal_align": ("AddHorizontalAlign", 2),
        "vertical_align": ("AddVerticalAlign", 2),
    }

    if key not in dispatch:
        raise ValueError(
            f"Unsupported geometric constraint '{constraint_type}'. "
            f"Expected one of: {sorted(dispatch)}."
        )
    method_name, expected_args = dispatch[key]
    if len(entities) < expected_args:
        raise ValueError(
            f"Constraint '{key}' requires {expected_args} entity argument(s); got {len(entities)}."
        )
    if key == "equal":
        # Auto-select AddEqualRadius for circles/arcs
        et = getattr(entities[0], "Type", None)
        if et in (int(ObjectTypeEnum.kSketchCircleObject), int(ObjectTypeEnum.kSketchArcObject)):
            method_name = "AddEqualRadius"

    method = getattr(gc, method_name)
    return method(*entities[:expected_args])


def add_sketch_dimension(
    app: Any,
    sk_or_ref: Any,
    dim_type: str,
    *entities: Any,
    value_mm_or_deg: float | None = None,
    text_point_mm: Sequence[float] = (10.0, 10.0),
    orientation: str = "aligned",
    driven: bool = False,
) -> Any:
    """Add a driving (or driven) DimensionConstraint in mm/deg to a PlanarSketch.

    Supported ``dim_type`` values:
    ``distance`` (2 points), ``offset`` (line + entity), ``diameter`` (circle/arc),
    ``radius`` (circle/arc), ``angle`` (2 lines), ``three_point_angle`` (3 points),
    ``arc_length`` (arc).
    """
    sk = sk_or_ref.sketch if isinstance(sk_or_ref, SketchSelectionRef) else sk_or_ref
    dc = getattr(sk, "DimensionConstraints", None)
    if dc is None:
        raise RuntimeError("PlanarSketch does not expose DimensionConstraints.")

    key = str(dim_type or "").strip().lower()
    text_pt = _pt2d(app, float(text_point_mm[0]), float(text_point_mm[1]))
    is_angle = key in {"angle", "three_point_angle"}

    if key == "distance":
        if len(entities) < 2:
            raise ValueError("distance dimension requires 2 SketchPoint entities.")
        ori_code = _DIM_ORIENTATION_MAP.get(str(orientation).strip().lower())
        if ori_code is None:
            raise ValueError(f"Unsupported dimension orientation '{orientation}'.")
        dim = dc.AddTwoPointDistance(entities[0], entities[1], ori_code, text_pt, bool(driven))
    elif key == "offset":
        if len(entities) < 2:
            raise ValueError("offset dimension requires a SketchLine and target entity.")
        dim = dc.AddOffset(entities[0], entities[1], text_pt, False, bool(driven))
    elif key == "diameter":
        if len(entities) < 1:
            raise ValueError("diameter dimension requires a SketchCircle or SketchArc.")
        dim = dc.AddDiameter(entities[0], text_pt, bool(driven))
    elif key == "radius":
        if len(entities) < 1:
            raise ValueError("radius dimension requires a SketchCircle or SketchArc.")
        dim = dc.AddRadius(entities[0], text_pt, bool(driven))
    elif key == "angle":
        if len(entities) < 2:
            raise ValueError("angle dimension requires 2 SketchLine entities.")
        dim = dc.AddTwoLineAngle(entities[0], entities[1], text_pt, bool(driven))
    elif key == "three_point_angle":
        if len(entities) < 3:
            raise ValueError("three_point_angle dimension requires 3 SketchPoint entities.")
        dim = dc.AddThreePointAngle(entities[0], entities[1], entities[2], text_pt, bool(driven))
    elif key == "arc_length":
        if len(entities) < 1:
            raise ValueError("arc_length dimension requires a SketchArc entity.")
        dim = dc.AddArcLength(entities[0], text_pt, bool(driven))
    else:
        raise ValueError(
            f"Unsupported dim_type '{dim_type}'. Expected one of: distance, offset, diameter, "
            "radius, angle, three_point_angle, arc_length."
        )

    if value_mm_or_deg is not None and not driven:
        val = _require_finite("value_mm_or_deg", value_mm_or_deg)
        param = getattr(dim, "Parameter", None)
        if param is not None:
            param.Value = deg_to_rad(val) if is_angle else mm_to_cm(val)
    return dim


# ---------------------------------------------------------------------------
# Solid Feature Operations (Extrude, Revolve, Fillet, Chamfer, Shell, Rib)
# ---------------------------------------------------------------------------


def _build_solid_profile(sk: Any) -> Any:
    profiles = getattr(sk, "Profiles", None)
    if profiles is None:
        raise RuntimeError(f"PlanarSketch '{getattr(sk, 'Name', '')}' does not expose Profiles.")
    add_for_solid = getattr(profiles, "AddForSolid", None)
    if not callable(add_for_solid):
        raise RuntimeError("Profiles.AddForSolid is unavailable.")
    return add_for_solid()


def extrude_profile(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    *,
    operation: str = "join",
    extent_type: str = "distance",
    distance_mm: float | None = None,
    direction: str = "positive",
    taper_angle_deg: float = 0.0,
    to_face: Any = None,
    to_face_spec: Mapping[str, Any] | None = None,
    extend_to_face: bool = False,
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create an ExtrudeFeature from a PlanarSketch with full Inventor extent & operation support."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    sk = _resolve_sketch_object(comp_def, sketch_or_name)
    op_label, op_code = _resolve_operation(operation)
    dir_label, dir_code = _resolve_direction(direction)
    ext_key = str(extent_type or "distance").strip().lower()
    if ext_key not in {"distance", "through_all", "to_face"}:
        raise ValueError(
            f"Unsupported extent_type '{extent_type}'. Expected one of: distance, through_all, to_face."
        )
    taper_deg = _require_finite("taper_angle_deg", taper_angle_deg)
    if abs(taper_deg) >= 89.0:
        raise ValueError("taper_angle_deg must be strictly within (-89, 89) degrees.")

    dist_val: float | None = None
    if ext_key == "distance":
        dist_val = _require_positive("distance_mm", distance_mm)

    resolved_to_face = to_face
    if ext_key == "to_face" and resolved_to_face is None:
        if to_face_spec is None:
            raise ValueError("extent_type='to_face' requires either to_face or to_face_spec.")
        sel = select_faces(part_doc, to_face_spec, app=app)
        if sel["selected_count"] != 1 or sel.get("face_collection") is None:
            raise ValueError(
                f"to_face_spec must resolve to exactly 1 face; matched {sel['selected_count']}."
            )
        resolved_to_face = get_com_item(sel["face_collection"], 1)

    extrude_feats = comp_def.Features.ExtrudeFeatures
    txn_label = f"Extrude {op_label} ({feature_name or ext_key})"

    with inventor_transaction(app, part_doc, txn_label):
        profile = _build_solid_profile(sk)
        create_def = getattr(extrude_feats, "CreateExtrudeDefinition", None)
        if callable(create_def):
            ext_def = create_def(profile, op_code)
            if ext_key == "distance":
                assert dist_val is not None
                ext_def.SetDistanceExtent(mm_to_cm(dist_val), dir_code)
            elif ext_key == "through_all":
                ext_def.SetThroughAllExtent(dir_code)
            else:
                ext_def.SetToExtent(resolved_to_face, bool(extend_to_face))
            if abs(taper_deg) > 1e-9:
                ext_def.TaperAngle = deg_to_rad(taper_deg)
            feature = extrude_feats.Add(ext_def)
        else:
            # Direct fallback methods (also TypeLib-verified)
            if ext_key == "distance":
                assert dist_val is not None
                feature = extrude_feats.AddByDistanceExtent(
                    profile, mm_to_cm(dist_val), dir_code, op_code, deg_to_rad(taper_deg)
                )
            elif ext_key == "through_all":
                feature = extrude_feats.AddByThroughAllExtent(
                    profile, dir_code, op_code, deg_to_rad(taper_deg)
                )
            else:
                feature = extrude_feats.AddByToExtent(
                    profile, resolved_to_face, op_code, bool(extend_to_face), deg_to_rad(taper_deg)
                )
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(
        part_doc, feature, sketch_obj=sk if audit_sketch else None
    )
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "sketch_name": str(getattr(sk, "Name", "") or ""),
            "operation": op_label,
            "extent_type": ext_key,
            "direction": dir_label,
            "distance_mm": dist_val,
            "taper_angle_deg": taper_deg,
        }
    )
    return feature, verification


def extrude_boss(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    depth_mm: float,
    *,
    direction: str = "positive",
    merge: bool = True,
    taper_angle_deg: float = 0.0,
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Extrude a solid boss (``join`` when ``merge=True``, ``new_body`` when ``merge=False``)."""
    return extrude_profile(
        app,
        doc,
        sketch_or_name,
        operation="join" if merge else "new_body",
        extent_type="distance",
        distance_mm=depth_mm,
        direction=direction,
        taper_angle_deg=taper_angle_deg,
        feature_name=feature_name,
        audit_sketch=audit_sketch,
    )


def extrude_cut(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    depth_mm: float = 0.0,
    *,
    direction: str = "negative",
    taper_angle_deg: float = 0.0,
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Extrude a cut (``depth_mm == 0`` creates a ``through_all`` cut, matching ``sw_part.py``)."""
    depth_val = _require_finite("depth_mm", depth_mm)
    if depth_val < 0.0:
        raise ValueError("depth_mm cannot be negative; use 0 for through_all or positive for blind.")
    is_through = depth_val == 0.0
    return extrude_profile(
        app,
        doc,
        sketch_or_name,
        operation="cut",
        extent_type="through_all" if is_through else "distance",
        distance_mm=None if is_through else depth_val,
        direction=direction,
        taper_angle_deg=taper_angle_deg,
        feature_name=feature_name,
        audit_sketch=audit_sketch,
    )


def extrude_midplane(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    total_depth_mm: float,
    *,
    operation: str = "join",
    taper_angle_deg: float = 0.0,
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Symmetric midplane extrusion (total depth split equally across the sketch plane)."""
    return extrude_profile(
        app,
        doc,
        sketch_or_name,
        operation=operation,
        extent_type="distance",
        distance_mm=total_depth_mm,
        direction="symmetric",
        taper_angle_deg=taper_angle_deg,
        feature_name=feature_name,
        audit_sketch=audit_sketch,
    )


def _find_sketch_centerline(sk: Any) -> Any:
    """Locate the first centerline or construction SketchLine inside a PlanarSketch."""
    lines_col = getattr(sk, "SketchLines", None)
    if lines_col is None:
        return None
    fallback_construction = None
    for _idx, line in iter_com_collection(lines_col):
        if bool(getattr(line, "Centerline", False)):
            return line
        if fallback_construction is None and bool(getattr(line, "Construction", False)):
            fallback_construction = line
    return fallback_construction


def _resolve_revolve_axis(comp_def: Any, sk: Any, axis: Any) -> tuple[Any, str]:
    """Resolve revolve axis from Origin WorkAxis, named WorkAxis, sketch centerline, or live entity."""
    if axis is None or (isinstance(axis, str) and axis.strip().lower() in {"", "centerline", "sketch_centerline"}):
        cl = _find_sketch_centerline(sk)
        if cl is None:
            raise ValueError(
                "No centerline or construction line found in sketch for revolve axis. "
                "Provide axis='X'|'Y'|'Z', a named WorkAxis, or draw a sketch centerline."
            )
        return cl, "sketch_centerline"

    if not isinstance(axis, (str, int)):
        return axis, str(getattr(axis, "Name", "AxisEntity") or "AxisEntity")

    wa = resolve_work_axis(comp_def, axis)
    return wa, str(getattr(wa, "Name", str(axis)) or str(axis))


def revolve_profile(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    *,
    axis: Any = "Z",
    angle_deg: float = 360.0,
    operation: str = "join",
    direction: str = "positive",
    feature_name: str | None = None,
    audit_sketch: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Revolve a closed PlanarSketch profile around an axis (full 360 deg or angled)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    sk = _resolve_sketch_object(comp_def, sketch_or_name)
    op_label, op_code = _resolve_operation(operation)
    dir_label, dir_code = _resolve_direction(direction)
    angle_val = _require_positive("angle_deg", angle_deg)
    if angle_val > 360.0 + 1e-6:
        raise ValueError(f"angle_deg must be within (0, 360]; got {angle_val}")

    axis_entity, axis_label = _resolve_revolve_axis(comp_def, sk, axis)
    revolve_feats = comp_def.Features.RevolveFeatures
    is_full = angle_val >= 360.0 - 1e-6

    with inventor_transaction(app, part_doc, f"Revolve {op_label} ({angle_val} deg)"):
        profile = _build_solid_profile(sk)
        if is_full:
            feature = revolve_feats.AddFull(profile, axis_entity, op_code)
        else:
            feature = revolve_feats.AddByAngle(
                profile, axis_entity, deg_to_rad(angle_val), dir_code, op_code
            )
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(
        part_doc, feature, sketch_obj=sk if audit_sketch else None
    )
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "sketch_name": str(getattr(sk, "Name", "") or ""),
            "axis": axis_label,
            "operation": op_label,
            "direction": dir_label,
            "angle_deg": 360.0 if is_full else angle_val,
            "full_revolve": is_full,
        }
    )
    return feature, verification


def revolve_boss(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    angle_deg: float = 360.0,
    axis: Any = "Z",
    *,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Convenience wrapper matching ``sw_part.revolve_boss`` (angle in degrees)."""
    return revolve_profile(
        app,
        doc,
        sketch_or_name,
        axis=axis,
        angle_deg=angle_deg,
        operation="join",
        feature_name=feature_name,
    )


def add_fillet(
    app: Any,
    doc: Any,
    radius_mm: float,
    *,
    edge_spec: Mapping[str, Any] | list[Mapping[str, Any]] | None = None,
    edges: Sequence[Any] | None = None,
    body_index: int | None = None,
    compound_mode: str = "union",
    automatic_edge_chain: bool = False,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Apply a constant-radius FilletFeature using deterministic B-Rep edge selection.

    Fails loudly (never creates a feature on an empty selection) when 0 edges match.
    """
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    r_mm = _require_positive("radius_mm", radius_mm)

    selection_info: dict[str, Any]
    if edges is not None:
        edge_list = [e for e in edges if e is not None]
        if not edge_list:
            raise ValueError(
                "Fillet requires at least one edge; supplied edges sequence is empty."
            )
        edge_col = build_edge_collection(app, edge_list)
        selection_info = {
            "status": "ok",
            "selected_count": len(edge_list),
            "selected": [],
            "rejected_count": 0,
            "rejected_sample": [],
        }
    else:
        selection_info = select_edges(
            part_doc,
            edge_spec,
            app=app,
            body_index=body_index,
            compound_mode=compound_mode,
        )
        edge_col = selection_info.get("edge_collection")
        if selection_info["selected_count"] == 0 or edge_col is None:
            return None, {
                "ok": False,
                "status": "fail",
                "feature_created": False,
                "feature_name": None,
                "radius_mm": r_mm,
                "edge_spec": edge_spec,
                "selected_count": 0,
                "rejected_count": selection_info.get("rejected_count", 0),
                "rejected_sample": selection_info.get("rejected_sample", [])[:10],
                "errors": selection_info.get("errors", [])
                + [
                    "0 edges matched the fillet edge_spec. Call inv_select_edges_preview to inspect "
                    "available B-Rep edges and widen axis/length/convexity filters."
                ],
            }

    if dry_run:
        return None, {
            "ok": True,
            "status": "pass",
            "dry_run": True,
            "feature_created": False,
            "radius_mm": r_mm,
            "edge_spec": edge_spec,
            "selected_count": selection_info["selected_count"],
            "selected_edges": selection_info.get("selected", [])[:50],
            "rejected_count": selection_info.get("rejected_count", 0),
            "rejected_sample": selection_info.get("rejected_sample", [])[:10],
            "note": "Edges matched; no fillet created because dry_run=True.",
        }

    fillet_feats = comp_def.Features.FilletFeatures
    with inventor_transaction(app, part_doc, f"Fillet R{r_mm} mm"):
        feature = fillet_feats.AddSimple(
            edge_col,
            mm_to_cm(r_mm),
            False,
            False,
            bool(automatic_edge_chain),
        )
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "radius_mm": r_mm,
            "automatic_edge_chain": bool(automatic_edge_chain),
            "selected_count": selection_info["selected_count"],
            "selected_edges": selection_info.get("selected", [])[:50],
            "rejected_count": selection_info.get("rejected_count", 0),
        }
    )
    return feature, verification


def _resolve_chamfer_reference_face(
    part_doc: Any,
    app: Any,
    *,
    reference_face: Any,
    face_spec: Mapping[str, Any] | None,
    matched_edges: Sequence[Any],
    body_index: int | None,
) -> Any:
    if reference_face is not None:
        return reference_face
    if face_spec is not None:
        sel = select_faces(part_doc, face_spec, app=app, body_index=body_index)
        if sel["selected_count"] != 1 or sel.get("face_collection") is None:
            raise ValueError(
                f"Chamfer face_spec must match exactly 1 reference face; matched {sel['selected_count']}."
            )
        return get_com_item(sel["face_collection"], 1)
    # Auto-pick the first adjacent face of the first matched edge
    for edge in matched_edges:
        faces_col = getattr(edge, "Faces", None)
        if faces_col is not None and int(getattr(faces_col, "Count", 0)) >= 1:
            return get_com_item(faces_col, 1)
    raise ValueError(
        "Chamfer mode 'distance_angle' or 'two_distances' requires a reference Face "
        "(provide face_spec or ensure matched edges expose adjacent Faces)."
    )


def add_chamfer(
    app: Any,
    doc: Any,
    distance_mm: float,
    *,
    chamfer_type: str = "equal_distance",
    angle_deg: float = 45.0,
    distance_two_mm: float | None = None,
    edge_spec: Mapping[str, Any] | list[Mapping[str, Any]] | None = None,
    edges: Sequence[Any] | None = None,
    face_spec: Mapping[str, Any] | None = None,
    reference_face: Any = None,
    body_index: int | None = None,
    compound_mode: str = "union",
    automatic_edge_chain: bool = False,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Apply a ChamferFeature (equal_distance, distance_angle, or two_distances) on selected edges."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    d1_mm = _require_positive("distance_mm", distance_mm)
    mode = str(chamfer_type or "equal_distance").strip().lower()
    if mode not in {"equal_distance", "distance", "distance_angle", "two_distances"}:
        raise ValueError(
            f"Unsupported chamfer_type '{chamfer_type}'. Expected one of: "
            "equal_distance, distance_angle, two_distances."
        )
    if mode == "distance":
        mode = "equal_distance"

    ang_val = _require_positive("angle_deg", angle_deg)
    if ang_val >= 90.0:
        raise ValueError(f"angle_deg must be strictly within (0, 90) degrees; got {ang_val}")

    d2_mm: float | None = None
    if mode == "two_distances":
        d2_mm = _require_positive("distance_two_mm", distance_two_mm)

    if edges is not None:
        matched_edges = [e for e in edges if e is not None]
        if not matched_edges:
            raise ValueError("Chamfer requires at least one edge; supplied edges sequence is empty.")
        edge_col = build_edge_collection(app, matched_edges)
        selection_info: dict[str, Any] = {
            "status": "ok",
            "selected_count": len(matched_edges),
            "selected": [],
            "rejected_count": 0,
            "rejected_sample": [],
        }
    else:
        selection_info = select_edges(
            part_doc,
            edge_spec,
            app=app,
            body_index=body_index,
            compound_mode=compound_mode,
        )
        edge_col = selection_info.get("edge_collection")
        matched_edges = [e for _idx, e in iter_com_collection(edge_col)] if edge_col is not None else []
        if selection_info["selected_count"] == 0 or edge_col is None:
            return None, {
                "ok": False,
                "status": "fail",
                "feature_created": False,
                "feature_name": None,
                "chamfer_type": mode,
                "distance_mm": d1_mm,
                "edge_spec": edge_spec,
                "selected_count": 0,
                "rejected_count": selection_info.get("rejected_count", 0),
                "rejected_sample": selection_info.get("rejected_sample", [])[:10],
                "errors": selection_info.get("errors", [])
                + [
                    "0 edges matched the chamfer edge_spec. Call inv_select_edges_preview to inspect "
                    "available B-Rep edges."
                ],
            }

    if dry_run:
        return None, {
            "ok": True,
            "status": "pass",
            "dry_run": True,
            "feature_created": False,
            "chamfer_type": mode,
            "distance_mm": d1_mm,
            "angle_deg": ang_val if mode == "distance_angle" else None,
            "distance_two_mm": d2_mm,
            "edge_spec": edge_spec,
            "selected_count": selection_info["selected_count"],
            "selected_edges": selection_info.get("selected", [])[:50],
            "rejected_count": selection_info.get("rejected_count", 0),
            "note": "Edges matched; no chamfer created because dry_run=True.",
        }

    ref_face = None
    if mode in {"distance_angle", "two_distances"}:
        ref_face = _resolve_chamfer_reference_face(
            part_doc,
            app,
            reference_face=reference_face,
            face_spec=face_spec,
            matched_edges=matched_edges,
            body_index=body_index,
        )

    chamfer_feats = comp_def.Features.ChamferFeatures
    with inventor_transaction(app, part_doc, f"Chamfer {mode} ({d1_mm} mm)"):
        if mode == "equal_distance":
            feature = chamfer_feats.AddUsingDistance(
                edge_col, mm_to_cm(d1_mm), bool(automatic_edge_chain)
            )
        elif mode == "distance_angle":
            feature = chamfer_feats.AddUsingDistanceAndAngle(
                edge_col,
                ref_face,
                mm_to_cm(d1_mm),
                deg_to_rad(ang_val),
                bool(automatic_edge_chain),
            )
        else:
            assert d2_mm is not None
            feature = chamfer_feats.AddUsingTwoDistances(
                edge_col,
                ref_face,
                mm_to_cm(d1_mm),
                mm_to_cm(d2_mm),
                bool(automatic_edge_chain),
            )
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "chamfer_type": mode,
            "distance_mm": d1_mm,
            "angle_deg": ang_val if mode == "distance_angle" else (45.0 if mode == "equal_distance" else None),
            "distance_two_mm": d2_mm,
            "selected_count": selection_info["selected_count"],
            "selected_edges": selection_info.get("selected", [])[:50],
        }
    )
    return feature, verification


def add_shell(
    app: Any,
    doc: Any,
    thickness_mm: float,
    *,
    direction: str = "inside",
    face_spec: Mapping[str, Any] | None = None,
    faces: Sequence[Any] | None = None,
    body_index: int | None = None,
    dry_run: bool = False,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ShellFeature hollowing the solid with wall thickness in ``mm``."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    t_mm = _require_positive("thickness_mm", thickness_mm)
    dir_key = str(direction or "inside").strip().lower()
    if dir_key not in _SHELL_DIRECTION_MAP:
        raise ValueError(
            f"Unsupported shell direction '{direction}'. Expected one of: inside, outside, both."
        )
    dir_code = _SHELL_DIRECTION_MAP[dir_key]
    dir_label = shell_direction_name(dir_code)

    selected_faces_desc: list[dict[str, Any]] = []
    if faces is not None:
        face_list = [f for f in faces if f is not None]
        face_col = build_face_collection(app, face_list)
        removed_count = len(face_list)
    elif face_spec is not None:
        sel = select_faces(part_doc, face_spec, app=app, body_index=body_index)
        if sel["selected_count"] == 0:
            return None, {
                "ok": False,
                "status": "fail",
                "feature_created": False,
                "feature_name": None,
                "thickness_mm": t_mm,
                "direction": dir_label,
                "face_spec": dict(face_spec),
                "removed_face_count": 0,
                "rejected_sample": sel.get("rejected_sample", [])[:10],
                "errors": sel.get("errors", [])
                + [
                    "0 faces matched the shell face_spec. Call inv_select_faces_preview to inspect "
                    "available faces, or omit face_spec for a closed hollow shell."
                ],
            }
        face_col = sel["face_collection"]
        selected_faces_desc = sel.get("selected", [])[:50]
        removed_count = sel["selected_count"]
    else:
        face_col = build_face_collection(app, [])
        removed_count = 0

    if dry_run:
        return None, {
            "ok": True,
            "status": "pass",
            "dry_run": True,
            "feature_created": False,
            "thickness_mm": t_mm,
            "direction": dir_label,
            "removed_face_count": removed_count,
            "removed_faces": selected_faces_desc,
            "note": "Shell preview ready; no feature created because dry_run=True.",
        }

    shell_feats = comp_def.Features.ShellFeatures
    with inventor_transaction(app, part_doc, f"Shell {t_mm} mm ({dir_label})"):
        shell_def = shell_feats.CreateShellDefinition(face_col, mm_to_cm(t_mm), dir_code)
        feature = shell_feats.Add(shell_def)
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "thickness_mm": t_mm,
            "direction": dir_label,
            "removed_face_count": removed_count,
            "removed_faces": selected_faces_desc,
        }
    )
    return feature, verification


def add_rib(
    app: Any,
    doc: Any,
    sketch_or_name: Any,
    thickness_mm: float,
    *,
    is_rib: bool = True,
    direction_reversed: bool = False,
    finite_depth_mm: float | None = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a RibFeature from sketch curves (parity with ``sw_part.rib``)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    sk = _resolve_sketch_object(comp_def, sketch_or_name)
    t_mm = _require_positive("thickness_mm", thickness_mm)
    depth_val = _require_positive("finite_depth_mm", finite_depth_mm) if finite_depth_mm is not None else None

    curves = []
    lines_col = getattr(sk, "SketchLines", None)
    if lines_col is not None:
        for _idx, line in iter_com_collection(lines_col):
            if not bool(getattr(line, "Construction", False)):
                curves.append(line)
    if not curves:
        raise ValueError(f"Sketch '{getattr(sk, 'Name', '')}' has no non-construction curves for RibFeature.")

    curve_col = build_object_collection(app, curves)
    rib_feats = comp_def.Features.RibFeatures
    with inventor_transaction(app, part_doc, f"Rib {t_mm} mm"):
        rib_def = rib_feats.CreateDefinition(
            curve_col, bool(is_rib), bool(direction_reversed), mm_to_cm(t_mm)
        )
        if depth_val is not None:
            rib_def.SetFiniteExtent(mm_to_cm(depth_val))
        else:
            rib_def.SetToNextExtent()
        feature = rib_feats.Add(rib_def)
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": feature is not None,
            "feature_name": actual_name,
            "thickness_mm": t_mm,
            "is_rib": bool(is_rib),
            "finite_depth_mm": depth_val,
        }
    )
    return feature, verification


# ---------------------------------------------------------------------------
# High-Level One-Shot Sketch + Extrude & Basic Part Builders
# ---------------------------------------------------------------------------


def sketch_and_extrude(
    app: Any,
    doc: Any,
    *,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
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
    prefer_hole_feature: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a 2D sketch profile on a plane/face and immediately extrude it in one atomic flow.

    For standard cylindrical through/blind cuts (``shape='circle'``, ``operation='cut'``,
    zero taper, positive/negative direction), prefers native ``HoleFeatures`` when
    ``prefer_hole_feature=True`` so 2D ``HoleThreadNotes.Add`` emits automatic hole callouts.
    """
    shape_key = str(shape or "").strip().lower()
    if shape_key not in {"circle", "rectangle", "corner_rectangle", "slot", "polygon"}:
        raise ValueError(
            f"Unsupported shape '{shape}'. Expected one of: circle, rectangle, corner_rectangle, slot, polygon."
        )

    if shape_key == "circle" and radius_mm is None:
        raise ValueError("shape='circle' requires radius_mm.")
    if shape_key == "rectangle" and (width_mm is None or height_mm is None):
        raise ValueError("shape='rectangle' requires width_mm and height_mm.")
    if shape_key == "corner_rectangle" and (corner_x2_mm is None or corner_y2_mm is None):
        raise ValueError("shape='corner_rectangle' requires corner_x2_mm and corner_y2_mm.")
    if shape_key == "slot":
        if slot_end_x_mm is None or slot_end_y_mm is None:
            raise ValueError("shape='slot' requires slot_end_x_mm and slot_end_y_mm.")
        slot_w = width_mm if width_mm is not None else (radius_mm * 2.0 if radius_mm is not None else None)
        if slot_w is None:
            raise ValueError("shape='slot' requires width_mm (or radius_mm as half-width).")
    if shape_key == "polygon" and radius_mm is None:
        raise ValueError("shape='polygon' requires radius_mm.")

    op_key = str(operation or "join").strip().lower()
    ext_key = str(extent_type or "distance").strip().lower()
    dir_key = str(direction or "positive").strip().lower()
    taper_val = _require_finite("taper_angle_deg", taper_angle_deg)

    if (
        prefer_hole_feature
        and shape_key == "circle"
        and op_key == "cut"
        and ext_key in {"through_all", "distance"}
        and dir_key in {"positive", "negative"}
        and abs(taper_val) <= 1e-9
    ):
        assert radius_mm is not None
        r_val = _require_positive("radius_mm", radius_mm)
        part_doc, comp_def = get_active_part_document(app, doc=doc)
        hole_feats = getattr(getattr(comp_def, "Features", None), "HoleFeatures", None)
        if hole_feats is not None and callable(getattr(hole_feats, "CreateSketchPlacementDefinition", None)):
            try:
                from inv_hole_features import create_drilled_hole
            except ImportError:
                from .inv_hole_features import create_drilled_hole  # type: ignore[no-redef]

            is_through = ext_key == "through_all"
            depth_val = None if is_through else _require_positive("distance_mm", distance_mm)
            feature, result = create_drilled_hole(
                app,
                part_doc,
                (_require_finite("center_x_mm", center_x_mm), _require_finite("center_y_mm", center_y_mm)),
                2.0 * r_val,
                through=is_through,
                depth_mm=depth_val,
                plane=plane,
                face_spec=face_spec,
                direction=dir_key,
                flat_bottom=True,
                feature_name=feature_name,
                sketch_name=sketch_name,
            )
            ev = result.get("feature_evidence") or {}
            result.update(
                {
                    "shape": shape_key,
                    "operation": "cut",
                    "extent_type": ext_key,
                    "direction": ev.get("direction", dir_key),
                    "distance_mm": depth_val,
                    "diameter_mm": round(2.0 * r_val, 6),
                    "plane": ev.get("plane", str(plane)),
                    "sketch_name": ev.get("sketch_name", sketch_name or ""),
                    "native_hole_feature": True,
                }
            )
            return feature, result

    with sketch(
        app,
        doc,
        plane=plane,
        face_spec=face_spec,
        name=sketch_name,
        audit=False,
    ) as sk_ref:
        if shape_key == "circle":
            assert radius_mm is not None
            sketch_circle(app, sk_ref, center_x_mm, center_y_mm, radius_mm)
        elif shape_key == "rectangle":
            assert width_mm is not None and height_mm is not None
            sketch_rectangle(app, sk_ref, center_x_mm, center_y_mm, width_mm, height_mm)
        elif shape_key == "corner_rectangle":
            assert corner_x2_mm is not None and corner_y2_mm is not None
            sketch_corner_rectangle(app, sk_ref, center_x_mm, center_y_mm, corner_x2_mm, corner_y2_mm)
        elif shape_key == "slot":
            assert slot_end_x_mm is not None and slot_end_y_mm is not None
            slot_w = width_mm if width_mm is not None else float(radius_mm) * 2.0  # type: ignore[arg-type]
            sketch_slot(app, sk_ref, center_x_mm, center_y_mm, slot_end_x_mm, slot_end_y_mm, slot_w)
        elif shape_key == "polygon":
            assert radius_mm is not None
            sketch_polygon(app, sk_ref, center_x_mm, center_y_mm, radius_mm, sides=sides)

    feature, result = extrude_profile(
        app,
        doc,
        sk_ref,
        operation=operation,
        extent_type=extent_type,
        distance_mm=distance_mm,
        direction=direction,
        taper_angle_deg=taper_angle_deg,
        feature_name=feature_name,
        audit_sketch=audit_sketch,
    )
    result["shape"] = shape_key
    result["plane"] = sk_ref.plane_label
    return feature, result


def create_basic_part(
    app: Any,
    *,
    shape: str = "cylinder",
    plane: str = "XY",
    width_mm: float = 80.0,
    height_mm: float = 60.0,
    radius_mm: float = 25.0,
    depth_mm: float = 50.0,
    template_path: str | Path | None = None,
    output_path: str | Path | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a Metric box or cylinder .ipt part, verify health/bbox, and optionally save in workspace."""
    shape_key = str(shape or "cylinder").strip().lower()
    if shape_key not in {"cylinder", "box"}:
        raise ValueError(f"Unsupported basic part shape '{shape}'. Expected 'cylinder' or 'box'.")

    doc, doc_meta = new_metric_part(app, template_path=template_path)
    _feat, feat_info = sketch_and_extrude(
        app,
        doc,
        plane=plane,
        shape="circle" if shape_key == "cylinder" else "rectangle",
        center_x_mm=0.0,
        center_y_mm=0.0,
        radius_mm=radius_mm if shape_key == "cylinder" else None,
        width_mm=width_mm if shape_key == "box" else None,
        height_mm=height_mm if shape_key == "box" else None,
        operation="join",
        extent_type="distance",
        distance_mm=depth_mm,
        direction="positive",
        feature_name="Base_Boss",
    )

    saved_path: str | None = None
    if output_path is not None and str(output_path).strip():
        resolved = ensure_inside_cad_workspace(output_path)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        with silent_operation(app):
            doc.SaveAs(str(resolved), False)
        saved_path = str(resolved)

    fit_active_view(app)
    feat_info.update(
        {
            "basic_shape": shape_key,
            "template_path": doc_meta["template_path"],
            "units": doc_meta["units"],
            "saved": saved_path is not None,
            "output_path": saved_path,
        }
    )
    return doc, feat_info


# ---------------------------------------------------------------------------
# Feature Tree Management (Find, List, Suppress, Delete)
# ---------------------------------------------------------------------------


def find_feature_by_name(comp_def: Any, feature_name: str) -> Any:
    """Find a PartFeature in ``comp_def.Features`` by exact or case-insensitive name (1-based)."""
    features_col = getattr(comp_def, "Features", None)
    if features_col is None:
        raise RuntimeError("PartComponentDefinition does not expose Features.")
    raw = str(feature_name or "").strip()
    if not raw:
        raise ValueError("feature_name must be a non-empty string.")
    lowered = raw.lower()
    ci_match = None
    available: list[str] = []
    for _idx, feat in iter_com_collection(features_col):
        fname = str(getattr(feat, "Name", "") or "")
        available.append(fname)
        if fname == raw:
            return feat
        if ci_match is None and fname.lower() == lowered:
            ci_match = feat
    if ci_match is not None:
        return ci_match
    raise ValueError(f"PartFeature '{raw}' not found. Available features: {available}")


def list_features(doc: Any) -> dict[str, Any]:
    """List all PartFeatures on the active part with HealthStatus, suppression, and body summary."""
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    features_col = getattr(comp_def, "Features", None)
    items: list[dict[str, Any]] = []
    unhealthy_count = 0
    suppressed_count = 0

    if features_col is not None:
        for idx, feat in iter_com_collection(features_col):
            fname = str(getattr(feat, "Name", "") or f"Feature_{idx}")
            raw_type = getattr(feat, "Type", None)
            try:
                type_code = int(raw_type) if raw_type is not None else None
            except (TypeError, ValueError):
                type_code = None
            raw_health = getattr(feat, "HealthStatus", None)
            try:
                health_code = int(raw_health) if raw_health is not None else None
            except (TypeError, ValueError):
                health_code = None
            suppressed = bool(getattr(feat, "Suppressed", False))
            if suppressed:
                suppressed_count += 1
            if health_code in _UNHEALTHY_FEATURE_STATUSES:
                unhealthy_count += 1
            items.append(
                {
                    "index": idx,
                    "name": fname,
                    "type_code": type_code,
                    "feature_type": feature_object_type_name(type_code) if type_code is not None else "unknown",
                    "health_status_code": health_code,
                    "health_status": health_status_name(health_code) if health_code is not None else "unknown",
                    "suppressed": suppressed,
                }
            )

    return {
        "ok": unhealthy_count == 0,
        "status": "fail" if unhealthy_count > 0 else "pass",
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "feature_count": len(items),
        "unhealthy_count": unhealthy_count,
        "suppressed_count": suppressed_count,
        "solid_body_count": _count_solid_bodies(comp_def),
        "bounding_box_mm": _compute_part_bounding_box_mm(comp_def),
        "features": items,
    }


def set_feature_suppressed(
    app: Any,
    doc: Any,
    feature_name: str,
    *,
    suppressed: bool = True,
) -> dict[str, Any]:
    """Suppress or unsuppress a named PartFeature inside an Inventor transaction."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    feat = find_feature_by_name(comp_def, feature_name)
    action = "Suppress" if suppressed else "Unsuppress"
    with inventor_transaction(app, part_doc, f"{action} {feat.Name}"):
        feat.Suppressed = bool(suppressed)
    result = update_and_verify_part(part_doc, feat)
    result["action"] = action.lower()
    return result


def delete_feature(
    app: Any,
    doc: Any,
    feature_name: str,
    *,
    retain_consumed_sketches: bool = False,
    retain_dependent_features: bool = False,
    retain_dependent_work_features: bool = False,
) -> dict[str, Any]:
    """Delete a named PartFeature inside an Inventor transaction and update the part."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    feat = find_feature_by_name(comp_def, feature_name)
    target_name = str(getattr(feat, "Name", feature_name) or feature_name)
    with inventor_transaction(app, part_doc, f"Delete {target_name}"):
        feat.Delete(
            bool(retain_consumed_sketches),
            bool(retain_dependent_features),
            bool(retain_dependent_work_features),
        )
    result = update_and_verify_part(part_doc, None)
    result["deleted_feature"] = target_name
    return result


__all__ = [
    "SketchSelectionRef",
    "add_chamfer",
    "add_fillet",
    "add_geometric_constraint",
    "add_rib",
    "add_shell",
    "add_sketch_dimension",
    "compute_straight_slot_geometry",
    "constrain_hole_center_points",
    "create_angled_work_plane",
    "create_basic_part",
    "create_offset_work_plane",
    "create_work_axis_by_two_planes",
    "delete_feature",
    "end_sketch",
    "ensure_mmgs_units",
    "extrude_boss",
    "extrude_cut",
    "extrude_midplane",
    "extrude_profile",
    "find_feature_by_name",
    "find_sketch_by_name",
    "list_features",
    "new_metric_part",
    "resolve_sketch_plane",
    "revolve_boss",
    "revolve_profile",
    "set_feature_suppressed",
    "sketch",
    "sketch_and_extrude",
    "sketch_arc",
    "sketch_arc_by_angles",
    "sketch_centerline",
    "sketch_circle",
    "sketch_corner_rectangle",
    "sketch_line",
    "sketch_point",
    "sketch_polygon",
    "sketch_rectangle",
    "sketch_slot",
    "sketch_spline",
    "start_sketch",
    "update_and_verify_part",
]
