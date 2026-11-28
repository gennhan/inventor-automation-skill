"""Autodesk Inventor PlanarSketch constraint, dimension, and contour quality auditor.

1-to-1 port of ``sw_sketch_quality.py`` adapted to Autodesk Inventor's
``PlanarSketch`` API and aligned with ``scripts/core/verification.py``
(``pass`` / ``warn`` / ``fail`` / ``blocked``):
- Never trusts a modeling API return value as proof of sketch quality; reads back
  actual ``ConstraintStatus``, ``HealthStatus``, ``SketchEntities``,
  ``GeometricConstraints``, and ``DimensionConstraints`` via 1-based COM indexing.
- Converts read-back ``Parameter.Value`` strictly from Inventor internal units
  (``cm`` -> ``mm``, ``rad`` -> ``deg``) using ``cm_to_mm`` / ``rad_to_deg``.
- Detects over-constrained / unhealthy sketches, ground/fix constraints replacing
  parametric dimensions, open or degenerate contour loops, unreferenced
  construction geometry, and dangling unconsumed sketches.
"""

from __future__ import annotations

import math
from typing import Any

try:
    from inv_connect import cm_to_mm, iter_com_collection, rad_to_deg
    from inv_enums import (
        ANGULAR_DIMENSION_OBJECT_TYPES,
        DIMENSION_CONSTRAINT_OBJECT_NAMES,
        GEOMETRIC_CONSTRAINT_OBJECT_NAMES,
        ConstraintStatusEnum,
        HealthStatusEnum,
        ObjectTypeEnum,
        constraint_status_name,
        health_status_name,
    )
    from inv_session import get_active_part_document
    from core.verification import aggregate_checks, aggregate_statuses
except ImportError:
    from .inv_connect import cm_to_mm, iter_com_collection, rad_to_deg  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        ANGULAR_DIMENSION_OBJECT_TYPES,
        DIMENSION_CONSTRAINT_OBJECT_NAMES,
        GEOMETRIC_CONSTRAINT_OBJECT_NAMES,
        ConstraintStatusEnum,
        HealthStatusEnum,
        ObjectTypeEnum,
        constraint_status_name,
        health_status_name,
    )
    from .inv_session import get_active_part_document  # type: ignore[no-redef]
    from .core.verification import aggregate_checks, aggregate_statuses  # type: ignore[no-redef]


_UNHEALTHY_STATUSES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kDriverLostHealth),
        int(HealthStatusEnum.kInErrorHealth),
        int(HealthStatusEnum.kCannotComputeHealth),
        int(HealthStatusEnum.kInconsistentHealth),
        int(HealthStatusEnum.kInvalidLimitsHealth),
    }
)

_WARN_HEALTH_STATUSES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kOutOfDateHealth),
        int(HealthStatusEnum.kRedundantHealth),
    }
)

_SPLINE_OBJECT_TYPES: frozenset[int] = frozenset(
    {
        int(ObjectTypeEnum.kSketchSplineObject),
        int(ObjectTypeEnum.kSketchFixedSplineObject),
        int(ObjectTypeEnum.kSketchControlPointSplineObject),
        int(ObjectTypeEnum.kSketchOffsetSplineObject),
    }
)

_DEGENERATE_EPS_MM = 1e-4
_ENDPOINT_MERGE_TOL_MM = 1e-3


def _point2d_mm(point_obj: Any) -> tuple[float, float] | None:
    """Convert an Inventor SketchPoint / Point2d (cm) to (x_mm, y_mm)."""
    if point_obj is None:
        return None
    geom = getattr(point_obj, "Geometry", point_obj)
    try:
        x = cm_to_mm(float(geom.X))
        y = cm_to_mm(float(geom.Y))
        if math.isfinite(x) and math.isfinite(y):
            return (round(x, 6), round(y, 6))
    except Exception:
        pass
    return None


def _is_angular_dimension(dim: Any, obj_type: int | None, units_str: str) -> bool:
    if obj_type is not None and obj_type in ANGULAR_DIMENSION_OBJECT_TYPES:
        return True
    u = units_str.strip().lower()
    if u in {"deg", "rad", "degree", "degrees", "radian", "radians"}:
        return True
    return False


def _read_dimension_entry(dim: Any, index: int) -> dict[str, Any]:
    """Read a single Inventor DimensionConstraint and convert Parameter.Value to mm/deg."""
    raw_type = getattr(dim, "Type", None)
    obj_type: int | None = None
    try:
        obj_type = int(raw_type) if raw_type is not None else None
    except (TypeError, ValueError):
        obj_type = None

    dim_kind = (
        DIMENSION_CONSTRAINT_OBJECT_NAMES.get(obj_type, "dimension")
        if obj_type is not None
        else "dimension"
    )
    driven = bool(getattr(dim, "Driven", False))
    param = getattr(dim, "Parameter", None)

    name = str(getattr(param, "Name", "") or f"dim_{index}") if param is not None else f"dim_{index}"
    raw_units = str(getattr(param, "Units", "") or "") if param is not None else ""
    expression = str(getattr(param, "Expression", "") or "") if param is not None else ""

    is_angle = _is_angular_dimension(dim, obj_type, raw_units)
    value_mm_or_deg: float | None = None
    output_unit = "deg" if is_angle else "mm"

    if param is not None:
        raw_val = getattr(param, "Value", None)
        if raw_val is not None:
            try:
                num = float(raw_val)
                if math.isfinite(num):
                    converted = rad_to_deg(num) if is_angle else cm_to_mm(num)
                    value_mm_or_deg = round(converted, 6)
            except (TypeError, ValueError):
                pass

    return {
        "index": index,
        "name": name,
        "dimension_type": dim_kind,
        "driven": driven,
        "value": value_mm_or_deg,
        "units": output_unit,
        "raw_units": raw_units or None,
        "expression": expression or None,
    }


def _count_sketch_entities_and_audit_geometry(sketch: Any) -> dict[str, Any]:
    """Count sketch entities, detect degenerate segments, open loops, and unreferenced construction."""
    counts: dict[str, int] = {
        "total": 0,
        "lines": 0,
        "circles": 0,
        "arcs": 0,
        "splines": 0,
        "ellipses": 0,
        "points": 0,
        "construction": 0,
        "reference": 0,
        "other": 0,
    }
    degenerate_entities: list[str] = []
    unreferenced_construction: list[str] = []
    open_curve_endpoints: list[tuple[float, float]] = []
    has_closed_curve = False
    open_profile_paths = 0
    closed_profile_paths = 0

    entities_col = getattr(sketch, "SketchEntities", None)
    if entities_col is not None:
        for idx, entity in iter_com_collection(entities_col):
            counts["total"] += 1
            raw_type = getattr(entity, "Type", None)
            try:
                etype = int(raw_type) if raw_type is not None else None
            except (TypeError, ValueError):
                etype = None

            is_construction = bool(getattr(entity, "Construction", False))
            is_reference = bool(getattr(entity, "Reference", False))
            if is_construction:
                counts["construction"] += 1
            if is_reference:
                counts["reference"] += 1

            # Check unreferenced construction geometry (when Constraints collection is exposed)
            if is_construction and not is_reference:
                constraints_col = getattr(entity, "Constraints", None)
                if constraints_col is not None:
                    try:
                        if int(constraints_col.Count) == 0:
                            unreferenced_construction.append(f"entity_{idx}")
                    except Exception:
                        pass

            if etype == int(ObjectTypeEnum.kSketchLineObject):
                counts["lines"] += 1
                p1 = _point2d_mm(getattr(entity, "StartSketchPoint", None))
                p2 = _point2d_mm(getattr(entity, "EndSketchPoint", None))
                if p1 is not None and p2 is not None:
                    seg_len = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                    if seg_len <= _DEGENERATE_EPS_MM:
                        degenerate_entities.append(f"line_{idx}(length={seg_len:.6f}mm)")
                    elif not is_construction and not is_reference:
                        open_curve_endpoints.append(p1)
                        open_curve_endpoints.append(p2)
            elif etype == int(ObjectTypeEnum.kSketchCircleObject):
                counts["circles"] += 1
                raw_r = getattr(entity, "Radius", None)
                if raw_r is not None:
                    try:
                        r_mm = cm_to_mm(float(raw_r))
                        if r_mm <= _DEGENERATE_EPS_MM:
                            degenerate_entities.append(f"circle_{idx}(radius={r_mm:.6f}mm)")
                        elif not is_construction and not is_reference:
                            has_closed_curve = True
                    except (TypeError, ValueError):
                        pass
                elif not is_construction and not is_reference:
                    has_closed_curve = True
            elif etype == int(ObjectTypeEnum.kSketchArcObject):
                counts["arcs"] += 1
                p1 = _point2d_mm(getattr(entity, "StartSketchPoint", None))
                p2 = _point2d_mm(getattr(entity, "EndSketchPoint", None))
                raw_r = getattr(entity, "Radius", None)
                if raw_r is not None:
                    try:
                        if cm_to_mm(float(raw_r)) <= _DEGENERATE_EPS_MM:
                            degenerate_entities.append(f"arc_{idx}(radius<=0)")
                    except (TypeError, ValueError):
                        pass
                if p1 is not None and p2 is not None and not is_construction and not is_reference:
                    open_curve_endpoints.append(p1)
                    open_curve_endpoints.append(p2)
            elif etype in _SPLINE_OBJECT_TYPES:
                counts["splines"] += 1
            elif etype in (
                int(ObjectTypeEnum.kSketchEllipseObject),
                int(ObjectTypeEnum.kSketchEllipticalArcObject),
            ):
                counts["ellipses"] += 1
                if etype == int(ObjectTypeEnum.kSketchEllipseObject) and not is_construction and not is_reference:
                    has_closed_curve = True
            elif etype == int(ObjectTypeEnum.kSketchPointObject):
                counts["points"] += 1
            else:
                counts["other"] += 1
        if counts["points"] == 0:
            points_col = getattr(sketch, "SketchPoints", None)
            if points_col is not None:
                try:
                    pt_count = int(points_col.Count)
                    if pt_count > 0:
                        counts["points"] = pt_count
                        if counts["total"] == 0:
                            counts["total"] = pt_count
                except Exception:
                    pass
    else:
        # Fallback to individual typed collections if SketchEntities is omitted in a mock
        for col_attr, key in (
            ("SketchLines", "lines"),
            ("SketchCircles", "circles"),
            ("SketchArcs", "arcs"),
            ("SketchSplines", "splines"),
            ("SketchEllipses", "ellipses"),
            ("SketchPoints", "points"),
        ):
            col = getattr(sketch, col_attr, None)
            if col is not None:
                try:
                    c = int(col.Count)
                    counts[key] += c
                    counts["total"] += c
                except Exception:
                    pass

    # Inspect existing Profiles (if populated on the sketch) for explicit ProfilePath.Closed status
    profiles_col = getattr(sketch, "Profiles", None)
    if profiles_col is not None:
        try:
            for _p_idx, profile in iter_com_collection(profiles_col):
                for _path_idx, path in iter_com_collection(profile):
                    closed_flag = getattr(path, "Closed", None)
                    if closed_flag is True:
                        closed_profile_paths += 1
                    elif closed_flag is False:
                        open_profile_paths += 1
        except Exception:
            pass

    # Endpoint connectivity check for open loops when open curves (lines/arcs) exist
    open_endpoint_count = 0
    if open_curve_endpoints:
        # Cluster endpoints within _ENDPOINT_MERGE_TOL_MM
        clusters: list[list[tuple[float, float]]] = []
        for pt in open_curve_endpoints:
            placed = False
            for cluster in clusters:
                cx, cy = cluster[0]
                if math.hypot(pt[0] - cx, pt[1] - cy) <= _ENDPOINT_MERGE_TOL_MM:
                    cluster.append(pt)
                    placed = True
                    break
            if not placed:
                clusters.append([pt])
        open_endpoint_count = sum(1 for cluster in clusters if len(cluster) == 1)

    has_curves = (
        counts["lines"] > 0
        or counts["circles"] > 0
        or counts["arcs"] > 0
        or counts["splines"] > 0
        or counts["ellipses"] > 0
    )
    is_hole_center_points = (not has_curves) and counts["points"] > 0 and counts["other"] == 0
    has_open_loop = (not is_hole_center_points) and (
        open_profile_paths > 0 or open_endpoint_count > 0
    )

    return {
        "entity_counts": counts,
        "degenerate_entities": degenerate_entities,
        "unreferenced_construction": unreferenced_construction,
        "open_profile_paths": 0 if is_hole_center_points else open_profile_paths,
        "closed_profile_paths": closed_profile_paths,
        "open_endpoint_count": 0 if is_hole_center_points else open_endpoint_count,
        "has_closed_curve": has_closed_curve or closed_profile_paths > 0,
        "has_open_loop": has_open_loop,
        "is_hole_center_points": is_hole_center_points,
    }


def inspect_sketch(sketch: Any, *, check_profiles: bool = True) -> dict[str, Any]:
    """Audit an Inventor ``PlanarSketch`` for constraint health, dimensions, and contour integrity.

    Returns a structured verification-compatible dictionary with:
    - ``status``: ``'pass'`` | ``'warn'`` | ``'fail'`` | ``'blocked'``
    - ``constraint_status_code`` / ``constraint_status``
    - ``health_status_code`` / ``health_status``
    - ``entity_counts`` (lines, circles, arcs, splines, construction, reference, total)
    - ``geometric_constraint_count`` / ``relation_count``, ``geometric_constraint_breakdown``,
      ``ground_count`` / ``fix_count``
    - ``driving_dimension_count``, ``driven_dimension_count``, ``dimension_count``,
      ``dimension_names``, ``dimensions`` (values in ``mm`` / ``deg``)
    - ``open_loop_detected``, ``degenerate_entities``, ``unreferenced_construction``
    - ``checks`` (list of check dicts compatible with ``scripts/core/verification.py``)
    """
    record: dict[str, Any] = {
        "name": None,
        "status": "blocked",
        "sketch_role": "profile",
        "constraint_status_code": None,
        "constraint_status": "unknown",
        "health_status_code": None,
        "health_status": "unknown",
        "entity_counts": {},
        "geometric_constraint_count": None,
        "relation_count": None,
        "geometric_constraint_breakdown": {},
        "ground_count": None,
        "fix_count": None,
        "dimension_count": None,
        "driving_dimension_count": None,
        "driven_dimension_count": None,
        "dimension_names": [],
        "dimensions": [],
        "open_loop_detected": False,
        "open_endpoint_count": 0,
        "open_profile_paths": 0,
        "degenerate_entities": [],
        "unreferenced_construction": [],
        "checks": [],
        "errors": [],
    }

    if sketch is None:
        record["errors"].append("Sketch object is None.")
        return record

    try:
        record["name"] = str(getattr(sketch, "Name", "") or "")

        raw_cs = getattr(sketch, "ConstraintStatus", None)
        if raw_cs is None:
            raise ValueError("PlanarSketch.ConstraintStatus is unavailable.")
        cs_code = int(raw_cs)
        record["constraint_status_code"] = cs_code
        record["constraint_status"] = constraint_status_name(cs_code)

        raw_hs = getattr(sketch, "HealthStatus", None)
        if raw_hs is not None:
            hs_code = int(raw_hs)
            record["health_status_code"] = hs_code
            record["health_status"] = health_status_name(hs_code)
        else:
            hs_code = int(HealthStatusEnum.kUpToDateHealth)
            record["health_status_code"] = hs_code
            record["health_status"] = health_status_name(hs_code)

        # Geometric constraints (including Ground/Fix detection)
        geom_col = getattr(sketch, "GeometricConstraints", None)
        breakdown: dict[str, int] = {}
        geom_count = 0
        ground_count = 0
        if geom_col is not None:
            for _idx, gc in iter_com_collection(geom_col):
                geom_count += 1
                raw_gt = getattr(gc, "Type", None)
                try:
                    gt_code = int(raw_gt) if raw_gt is not None else None
                except (TypeError, ValueError):
                    gt_code = None
                label = (
                    GEOMETRIC_CONSTRAINT_OBJECT_NAMES.get(gt_code, "other")
                    if gt_code is not None
                    else "other"
                )
                breakdown[label] = breakdown.get(label, 0) + 1
                if gt_code == int(ObjectTypeEnum.kGroundConstraintObject):
                    ground_count += 1

        record["geometric_constraint_count"] = geom_count
        record["relation_count"] = geom_count
        record["geometric_constraint_breakdown"] = breakdown
        record["ground_count"] = ground_count
        record["fix_count"] = ground_count

        # Dimension constraints (driving vs driven, converted to mm / deg)
        dim_col = getattr(sketch, "DimensionConstraints", None)
        dimensions: list[dict[str, Any]] = []
        driving_names: list[str] = []
        driven_count = 0
        if dim_col is not None:
            for idx, dim in iter_com_collection(dim_col):
                entry = _read_dimension_entry(dim, idx)
                dimensions.append(entry)
                if entry["driven"]:
                    driven_count += 1
                else:
                    driving_names.append(entry["name"])

        record["dimensions"] = dimensions
        record["driving_dimension_count"] = len(driving_names)
        record["driven_dimension_count"] = driven_count
        record["dimension_count"] = len(driving_names)
        record["dimension_names"] = sorted(set(driving_names))

        # Entity counts & contour/geometry audit
        geo_audit = _count_sketch_entities_and_audit_geometry(sketch)
        is_hole_center_points = bool(geo_audit.get("is_hole_center_points"))
        record["sketch_role"] = "hole_center_points" if is_hole_center_points else "profile"
        record["entity_counts"] = geo_audit["entity_counts"]
        record["degenerate_entities"] = geo_audit["degenerate_entities"]
        record["unreferenced_construction"] = geo_audit["unreferenced_construction"]
        if check_profiles and not is_hole_center_points:
            record["open_loop_detected"] = bool(geo_audit["has_open_loop"])
            record["open_endpoint_count"] = geo_audit["open_endpoint_count"]
            record["open_profile_paths"] = geo_audit["open_profile_paths"]

        # Build structured verification checks aligned with scripts/core/verification.py
        checks: list[dict[str, Any]] = []

        # 1. Constraint status check
        if cs_code == int(ConstraintStatusEnum.kFullyConstrainedConstraintStatus):
            checks.append(
                {
                    "id": "SKETCH-CON-001",
                    "status": "pass",
                    "message": "Sketch is fully constrained.",
                }
            )
        elif cs_code == int(ConstraintStatusEnum.kOverConstrainedConstraintStatus):
            checks.append(
                {
                    "id": "SKETCH-CON-001",
                    "status": "fail",
                    "message": "Sketch is over-constrained; remove conflicting constraints or dimensions.",
                }
            )
        elif is_hole_center_points:
            checks.append(
                {
                    "id": "SKETCH-CON-001",
                    "status": "pass",
                    "message": "Point-only hole-center placement sketch.",
                }
            )
        elif cs_code == int(ConstraintStatusEnum.kUnderConstrainedConstraintStatus):
            checks.append(
                {
                    "id": "SKETCH-CON-001",
                    "status": "warn",
                    "message": "Sketch is under-constrained; add missing geometric constraints or dimensions.",
                }
            )
        else:
            checks.append(
                {
                    "id": "SKETCH-CON-001",
                    "status": "blocked",
                    "message": f"Sketch constraint status is unknown ({cs_code}).",
                }
            )

        # 2. Health status check
        if hs_code in _UNHEALTHY_STATUSES:
            checks.append(
                {
                    "id": "SKETCH-HLT-001",
                    "status": "fail",
                    "message": f"Sketch health status indicates error: {record['health_status']}.",
                }
            )
        elif hs_code in _WARN_HEALTH_STATUSES:
            checks.append(
                {
                    "id": "SKETCH-HLT-001",
                    "status": "warn",
                    "message": f"Sketch health requires review: {record['health_status']}.",
                }
            )
        else:
            checks.append(
                {
                    "id": "SKETCH-HLT-001",
                    "status": "pass",
                    "message": f"Sketch health is {record['health_status']}.",
                }
            )

        # 3. Ground/Fix constraint discipline (never substitute Ground for parametric dimensions)
        if ground_count > 0:
            checks.append(
                {
                    "id": "SKETCH-FIX-001",
                    "status": "warn",
                    "message": (
                        f"Sketch contains {ground_count} Ground (Fix) constraint(s); "
                        "replace with explicit origin/parametric constraints for editability."
                    ),
                }
            )
        else:
            checks.append(
                {
                    "id": "SKETCH-FIX-001",
                    "status": "pass",
                    "message": "Zero Ground (Fix) constraints.",
                }
            )

        # 4. Driving dimensions presence check
        if record["driving_dimension_count"] == 0:
            if is_hole_center_points:
                checks.append(
                    {
                        "id": "SKETCH-DIM-001",
                        "status": "pass",
                        "message": "Point-only hole-center placement sketch does not require profile driving dimensions.",
                    }
                )
            else:
                checks.append(
                    {
                        "id": "SKETCH-DIM-001",
                        "status": "warn",
                        "message": "Sketch has zero driving dimensions; verify parametric intent.",
                    }
                )
        else:
            checks.append(
                {
                    "id": "SKETCH-DIM-001",
                    "status": "pass",
                    "message": f"Sketch has {record['driving_dimension_count']} driving dimension(s).",
                }
            )

        # 5. Degenerate geometry check
        if record["degenerate_entities"]:
            checks.append(
                {
                    "id": "SKETCH-GEO-001",
                    "status": "fail",
                    "message": (
                        f"Detected {len(record['degenerate_entities'])} degenerate zero-length/zero-radius "
                        f"entity(ies): {', '.join(record['degenerate_entities'][:5])}."
                    ),
                }
            )

        # 6. Open profile loop check
        if check_profiles and record["open_loop_detected"]:
            checks.append(
                {
                    "id": "SKETCH-LOOP-001",
                    "status": "warn",
                    "message": (
                        f"Detected open sketch contour(s) (open_endpoints={record['open_endpoint_count']}, "
                        f"open_profile_paths={record['open_profile_paths']})."
                    ),
                }
            )

        # 7. Unreferenced construction geometry check
        if record["unreferenced_construction"]:
            checks.append(
                {
                    "id": "SKETCH-CONSTR-001",
                    "status": "warn",
                    "message": (
                        f"Detected {len(record['unreferenced_construction'])} unreferenced construction "
                        "entity(ies) with zero constraints."
                    ),
                }
            )

        record["checks"] = checks
        record["status"] = aggregate_checks(checks).value.lower()

    except Exception as exc:
        record["errors"].append(str(exc))
        record["status"] = "blocked"

    return record


def solve_and_verify_sketch(sketch: Any) -> dict[str, Any]:
    """Run ``PlanarSketch.Solve()`` and re-read full verification evidence.

    Note: Unlike SolidWorks ``SketchManager.FullyDefineSketch``, Autodesk Inventor's
    COM API does not expose a single UI auto-dimensioning call. Full definition is
    achieved by adding explicit ``GeometricConstraints`` and ``DimensionConstraints``,
    followed by ``solve_and_verify_sketch(sketch)`` to confirm ``status == 'pass'``.
    """
    if sketch is None:
        raise ValueError("Cannot solve None sketch.")
    solve_fn = getattr(sketch, "Solve", None)
    if callable(solve_fn):
        solve_fn()
    record = inspect_sketch(sketch)
    if record["status"] != "pass":
        raise RuntimeError(
            f"Sketch '{record.get('name')}' failed full-definition and editability verification: {record}"
        )
    return record


def _sketch_consumers(sketch: Any) -> tuple[list[str], bool | None]:
    """Return ``(consumed_by_feature_names, dangling_bool)`` for a PlanarSketch."""
    consumed_by: list[str] = []
    dependents = getattr(sketch, "Dependents", None)
    if dependents is not None:
        try:
            for _idx, dep in iter_com_collection(dependents):
                dep_name = getattr(dep, "Name", None)
                if dep_name:
                    consumed_by.append(str(dep_name))
        except Exception:
            pass

    owned_by = getattr(sketch, "OwnedBy", None)
    if owned_by is not None:
        owner_name = getattr(owned_by, "Name", None)
        if owner_name and str(owner_name) not in consumed_by:
            consumed_by.append(str(owner_name))

    consumed_flag = getattr(sketch, "Consumed", None)
    if consumed_flag is not None:
        dangling = (not bool(consumed_flag)) and (not bool(consumed_by))
    else:
        dangling = not bool(consumed_by)
    return consumed_by, dangling


def inspect_model_sketches(
    doc: Any,
    *,
    sketch_name: str | None = None,
    check_profiles: bool = True,
) -> dict[str, Any]:
    """Audit all PlanarSketches (or a single named sketch) in an Inventor PartDocument."""
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    sketches_col = getattr(comp_def, "Sketches", None)
    if sketches_col is None:
        return {
            "ok": False,
            "status": "blocked",
            "document": str(getattr(part_doc, "DisplayName", "") or ""),
            "sketch_count": 0,
            "sketches": [],
            "errors": ["PartComponentDefinition does not expose Sketches collection."],
        }

    records: list[dict[str, Any]] = []
    target_lower = sketch_name.strip().lower() if sketch_name else None

    for _idx, sketch in iter_com_collection(sketches_col):
        name = str(getattr(sketch, "Name", "") or "")
        if target_lower is not None and name.lower() != target_lower:
            continue

        record = inspect_sketch(sketch, check_profiles=check_profiles)
        consumed_by, dangling = _sketch_consumers(sketch)
        record["consumed_by"] = consumed_by
        record["dangling"] = dangling
        if dangling is True:
            record["checks"].append(
                {
                    "id": "SKETCH-USE-001",
                    "status": "warn",
                    "message": f"Sketch '{name}' is not consumed by any downstream feature (dangling).",
                }
            )
            record["status"] = aggregate_checks(record["checks"]).value.lower()
        records.append(record)

    if target_lower is not None and not records:
        return {
            "ok": False,
            "status": "fail",
            "document": str(getattr(part_doc, "DisplayName", "") or ""),
            "sketch_count": 0,
            "sketches": [],
            "errors": [f"Sketch '{sketch_name}' not found in active part."],
        }

    if not records:
        return {
            "ok": True,
            "status": "warn",
            "document": str(getattr(part_doc, "DisplayName", "") or ""),
            "sketch_count": 0,
            "sketches": [],
            "errors": [],
        }

    overall = aggregate_statuses(item["status"] for item in records).value.lower()
    return {
        "ok": overall in {"pass", "warn"},
        "status": overall,
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "sketch_count": len(records),
        "sketches": records,
        "errors": [err for item in records for err in item.get("errors", [])],
    }


def audit_active_sketch(
    app: Any,
    *,
    sketch_name: str | None = None,
    check_profiles: bool = True,
) -> dict[str, Any]:
    """Audit the currently edited sketch (if active and unnamed) or sketches on the active part."""
    active_edit = getattr(app, "ActiveEditObject", None)
    if sketch_name is None and active_edit is not None:
        raw_type = getattr(active_edit, "Type", None)
        try:
            if raw_type is not None and int(raw_type) == int(ObjectTypeEnum.kPlanarSketchObject):
                record = inspect_sketch(active_edit, check_profiles=check_profiles)
                return {
                    "ok": record["status"] in {"pass", "warn"},
                    "status": record["status"],
                    "mode": "active_edit_sketch",
                    "sketch_count": 1,
                    "sketches": [record],
                    "errors": list(record.get("errors", [])),
                }
        except (TypeError, ValueError):
            pass

    part_doc, _comp_def = get_active_part_document(app)
    report = inspect_model_sketches(
        part_doc,
        sketch_name=sketch_name,
        check_profiles=check_profiles,
    )
    report["mode"] = "named_sketch" if sketch_name else "all_model_sketches"
    return report


__all__ = [
    "audit_active_sketch",
    "inspect_model_sketches",
    "inspect_sketch",
    "solve_and_verify_sketch",
]
