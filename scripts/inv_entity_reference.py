"""Autodesk Inventor semantic B-Rep entity reference and topology descriptor engine.

1-to-1 port of ``sw_entity_reference.py`` extended with deterministic Autodesk
Inventor B-Rep indexing across ``SurfaceBodies``, ``Faces``, and ``Edges``.

All returned lengths, coordinates, radii, diameters, areas, and volumes are
strictly in MMGS (``mm``, ``mm^2``, ``mm^3``, ``deg``) converted from internal
Inventor COM units (``cm``, ``rad``) via ``cm_to_mm`` and ``rad_to_deg``.
All COM collections are traversed via strict 1-based ``iter_com_collection()``.
"""

from __future__ import annotations

import hashlib
import json
import math
import numbers
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping

try:
    from inv_connect import cm_to_mm, iter_com_collection, rad_to_deg
    from inv_enums import (
        CurveTypeEnum,
        SurfaceTypeEnum,
        curve_type_name,
        surface_type_name,
    )
    from inv_session import get_active_part_document
except ImportError:
    from .inv_connect import cm_to_mm, iter_com_collection, rad_to_deg  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        CurveTypeEnum,
        SurfaceTypeEnum,
        curve_type_name,
        surface_type_name,
    )
    from .inv_session import get_active_part_document  # type: ignore[no-redef]


_CM2_TO_MM2 = cm_to_mm(1.0) ** 2
_CM3_TO_MM3 = cm_to_mm(1.0) ** 3


# ---------------------------------------------------------------------------
# Core Semantic Reference Contract (1-to-1 with sw_entity_reference.py)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SemanticEntityReference:
    """Serializable, audit-safe semantic reference to a B-Rep or feature entity."""

    entity_type: str
    feature_name: str | None = None
    geometry_signature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain JSON-compatible dictionary."""
        return asdict(self)


def geometry_signature(values: Any, precision: int = 6) -> str:
    """Compute a deterministic 24-hex SHA-256 hash over rounded geometric descriptors."""

    def normalize(value: Any) -> Any:
        if isinstance(value, numbers.Real) and not isinstance(value, bool):
            rounded = round(float(value), precision)
            return 0.0 if rounded == 0.0 else rounded
        if isinstance(value, (list, tuple)):
            return [normalize(item) for item in value]
        if isinstance(value, Mapping):
            return {str(key): normalize(value[key]) for key in sorted(value, key=str)}
        return value

    canonical = json.dumps(
        normalize(values),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def reference_from_metadata(
    entity_type: str,
    feature_name: str | None = None,
    geometry: Any = None,
) -> SemanticEntityReference:
    """Create a SemanticEntityReference from entity type, owner feature name, and geometry."""
    return SemanticEntityReference(
        entity_type=str(entity_type),
        feature_name=str(feature_name) if feature_name else None,
        geometry_signature=geometry_signature(geometry) if geometry is not None else None,
    )


def resolve_semantic_reference(
    reference: SemanticEntityReference,
    candidates: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Resolve a SemanticEntityReference against candidate descriptor dicts.

    Scoring matches ``sw_entity_reference.py`` exactly:
    - Matching ``entity_type`` / ``type``: +4
    - Matching ``feature_name`` / ``name``: +3
    - Matching ``geometry_signature``: +5
    """
    scored: list[tuple[int, Mapping[str, Any]]] = []
    for candidate in candidates:
        score = 0
        if str(candidate.get("entity_type", candidate.get("type", ""))) == reference.entity_type:
            score += 4
        if (
            reference.feature_name
            and candidate.get("feature_name", candidate.get("name")) == reference.feature_name
        ):
            score += 3
        if (
            reference.geometry_signature
            and candidate.get("geometry_signature") == reference.geometry_signature
        ):
            score += 5
        if score:
            scored.append((score, candidate))

    if not scored:
        return {"status": "not_found", "reference": reference.to_dict(), "candidates": []}

    best_score = max(score for score, _ in scored)
    best = [candidate for score, candidate in scored if score == best_score]
    if len(best) != 1:
        return {
            "status": "ambiguous",
            "score": best_score,
            "reference": reference.to_dict(),
            "candidates": [dict(item) for item in best],
        }
    return {
        "status": "resolved",
        "score": best_score,
        "reference": reference.to_dict(),
        "entity": dict(best[0]),
    }


# ---------------------------------------------------------------------------
# Internal Geometry Conversion & Vector Helpers
# ---------------------------------------------------------------------------


def _normalize_vector(vec: Iterable[float] | None) -> list[float] | None:
    if vec is None:
        return None
    try:
        vals = [float(v) for v in vec]
    except (TypeError, ValueError):
        return None
    if len(vals) != 3 or not all(math.isfinite(v) for v in vals):
        return None
    mag = math.sqrt(vals[0] ** 2 + vals[1] ** 2 + vals[2] ** 2)
    if mag < 1e-12:
        return None
    return [round(v / mag, 6) for v in vals]


def _point_obj_to_mm(point: Any) -> list[float] | None:
    """Convert an Inventor Point/Vector-like COM object (X, Y, Z in cm) or 3-tuple to mm."""
    if point is None:
        return None
    if isinstance(point, (list, tuple)) and len(point) >= 3:
        raw = [float(point[0]), float(point[1]), float(point[2])]
    else:
        try:
            raw = [float(point.X), float(point.Y), float(point.Z)]
        except Exception:
            return None
    if not all(math.isfinite(v) for v in raw):
        return None
    return [round(cm_to_mm(v), 6) for v in raw]


def _vector_obj_to_unit(vec: Any) -> list[float] | None:
    """Convert an Inventor UnitVector/Vector COM object (X, Y, Z) or 3-tuple to unit vector."""
    if vec is None:
        return None
    if isinstance(vec, (list, tuple)) and len(vec) >= 3:
        return _normalize_vector(vec[:3])
    try:
        return _normalize_vector((vec.X, vec.Y, vec.Z))
    except Exception:
        return None


def _range_box_to_mm(box: Any) -> dict[str, list[float]] | None:
    """Convert an Inventor Box (MinPoint, MaxPoint in cm) to mm bounds."""
    if box is None:
        return None
    lo = _point_obj_to_mm(getattr(box, "MinPoint", None))
    hi = _point_obj_to_mm(getattr(box, "MaxPoint", None))
    if lo is None or hi is None:
        return None
    return {
        "min_mm": lo,
        "max_mm": hi,
        "size_mm": [round(hi[i] - lo[i], 6) for i in range(3)],
    }


def _safe_positive_mm(value_cm: Any) -> float | None:
    if value_cm is None or isinstance(value_cm, bool):
        return None
    try:
        mm_val = cm_to_mm(float(value_cm))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(mm_val) or mm_val <= 0.0:
        return None
    return round(mm_val, 6)


def _feature_name(entity: Any) -> str | None:
    try:
        feat = getattr(entity, "CreatedByFeature", None)
        if feat is not None:
            name = getattr(feat, "Name", None)
            if name:
                return str(name)
    except Exception:
        pass
    return None


def _transient_key(entity: Any) -> int | None:
    try:
        key = getattr(entity, "TransientKey", None)
        if key is not None:
            return int(key)
    except Exception:
        pass
    return None


def _collection_count(col: Any) -> int:
    if col is None:
        return 0
    try:
        return int(col.Count)
    except Exception:
        return 0


def _collect_transient_keys(collection: Any) -> set[int]:
    keys: set[int] = set()
    if collection is None:
        return keys
    try:
        for _idx, item in iter_com_collection(collection):
            tk = _transient_key(item)
            if tk is not None:
                keys.add(tk)
    except Exception:
        pass
    return keys


def _extract_byref_vector(raw: Any, dims: int = 3) -> list[float] | None:
    """Extract a ``dims``-length numeric vector from a COM ByRef return value or plain list."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        if len(raw) >= dims and all(isinstance(v, (int, float)) for v in raw[:dims]):
            return [float(raw[i]) for i in range(dims)]
        # Late-bound pywin32 ByRef returns tuple of out-params, e.g. ((nx, ny, nz),) or (pts, (nx, ny, nz))
        for item in reversed(raw):
            if isinstance(item, (list, tuple)) and len(item) >= dims and all(
                isinstance(v, (int, float)) for v in item[:dims]
            ):
                return [float(item[i]) for i in range(dims)]
    return None


def _extract_byref_pair(raw: Any) -> tuple[float, float] | None:
    """Extract a 2-float extent pair from ``GetParamExtents`` ByRef tuple or plain 2-tuple."""
    if not isinstance(raw, (list, tuple)):
        return None
    if len(raw) >= 2 and isinstance(raw[0], (int, float)) and isinstance(raw[1], (int, float)):
        return float(raw[0]), float(raw[1])
    for item in reversed(raw):
        if isinstance(item, (list, tuple)) and len(item) >= 2 and all(
            isinstance(v, (int, float)) for v in item[:2]
        ):
            return float(item[0]), float(item[1])
    return None


def _extract_byref_scalar(raw: Any) -> float | None:
    """Extract a single float from ``GetLengthAtParam`` ByRef tuple or scalar return."""
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, (list, tuple)):
        for item in reversed(raw):
            if isinstance(item, (int, float)):
                return float(item)
    return None


def _read_face_outward_normal(face: Any, point_cm: list[float] | None = None) -> list[float] | None:
    """Read a face's outward unit normal, accounting for COM ByRef signatures and ``Face.IsParamReversed``."""
    evaluator = getattr(face, "Evaluator", None)
    if evaluator is not None and point_cm is not None:
        get_normal_at = getattr(evaluator, "GetNormalAtPoint", None)
        if callable(get_normal_at):
            # TypeLib signature: GetNormalAtPoint(Points, ByRef Normals); also accept 1-arg test mocks.
            for call_args in ((point_cm, []), (point_cm,)):
                try:
                    raw = get_normal_at(*call_args)
                    vec = _extract_byref_vector(raw, dims=3)
                    unit = _normalize_vector(vec if vec is not None else raw)
                    if unit is not None:
                        return unit
                except Exception:
                    continue

    geom = getattr(face, "Geometry", None)
    if geom is not None:
        normal_obj = getattr(geom, "Normal", None)
        unit = _vector_obj_to_unit(normal_obj)
        if unit is not None:
            is_rev = bool(getattr(face, "IsParamReversed", False))
            if is_rev:
                return [round(-c, 6) for c in unit]
            return unit

    return None


def _compute_edge_convexity(
    edge: Any,
    mid_point_mm: list[float] | None,
    adjacent_faces: list[dict[str, Any]],
    *,
    convex_keys: set[int] | None = None,
    concave_keys: set[int] | None = None,
    smooth_angle_deg: float = 2.0,
) -> str | None:
    """Determine edge convexity (``convex`` / ``concave`` / ``smooth`` / ``None``).

    Priority:
    1. Native ``SurfaceBody.ConvexEdges`` / ``ConcaveEdges`` membership via ``TransientKey``.
    2. Exact geometric dihedral sign using adjacent face outward normals and face interior points:
       - If ``n0 · n1 >= cos(smooth_angle_deg)`` -> ``"smooth"``.
       - Vector from edge midpoint to face 1 interior point ``v1 = p1 - mid`` dotted with ``n0``
         and ``v0 = p0 - mid`` dotted with ``n1``: both negative -> ``"convex"``,
         both positive -> ``"concave"``.
    3. Returns ``None`` if geometry is insufficient (never guesses).
    """
    tk = _transient_key(edge)
    if tk is not None:
        if convex_keys and tk in convex_keys:
            return "convex"
        if concave_keys and tk in concave_keys:
            return "concave"

    if len(adjacent_faces) < 2:
        return None

    f0, f1 = adjacent_faces[0], adjacent_faces[1]
    n0 = f0.get("normal")
    n1 = f1.get("normal")
    if n0 is None or n1 is None:
        return None

    dot_n = max(-1.0, min(1.0, sum(a * b for a, b in zip(n0, n1))))
    angle_deg = rad_to_deg(math.acos(dot_n))
    if angle_deg <= smooth_angle_deg:
        return "smooth"

    p0 = f0.get("centroid_mm")
    p1 = f1.get("centroid_mm")
    if mid_point_mm is not None and p0 is not None and p1 is not None:
        v01 = [p1[i] - mid_point_mm[i] for i in range(3)]
        v10 = [p0[i] - mid_point_mm[i] for i in range(3)]
        s0 = sum(n0[i] * v01[i] for i in range(3))
        s1 = sum(n1[i] * v10[i] for i in range(3))
        if abs(s0) > 1e-6 or abs(s1) > 1e-6:
            combined = s0 + s1
            if combined < -1e-6:
                return "convex"
            if combined > 1e-6:
                return "concave"

    return None


# ---------------------------------------------------------------------------
# Face, Edge, and Body B-Rep Descriptors (MMGS)
# ---------------------------------------------------------------------------


def describe_face(
    face: Any,
    *,
    body_index: int = 1,
    face_index: int = 1,
) -> dict[str, Any]:
    """Extract a deterministic MMGS geometric descriptor for an Inventor ``Face``."""
    errors: list[str] = []

    raw_surface_type = getattr(face, "SurfaceType", int(SurfaceTypeEnum.kUnknownSurface))
    try:
        surface_type_code = int(raw_surface_type)
    except (TypeError, ValueError):
        surface_type_code = int(SurfaceTypeEnum.kUnknownSurface)
        errors.append(f"Invalid SurfaceType value: {raw_surface_type!r}")
    surface_label = surface_type_name(surface_type_code)

    evaluator = getattr(face, "Evaluator", None)
    area_mm2: float | None = None
    range_box_mm: dict[str, list[float]] | None = None

    if evaluator is not None:
        try:
            raw_area = getattr(evaluator, "Area", None)
            if raw_area is not None and math.isfinite(float(raw_area)) and float(raw_area) >= 0.0:
                area_mm2 = round(float(raw_area) * _CM2_TO_MM2, 6)
        except Exception as exc:
            errors.append(f"Failed to read Face.Evaluator.Area: {exc}")

        try:
            range_box_mm = _range_box_to_mm(getattr(evaluator, "RangeBox", None))
        except Exception as exc:
            errors.append(f"Failed to read Face.Evaluator.RangeBox: {exc}")

    point_on_face_obj = getattr(face, "PointOnFace", None)
    point_on_face_cm: list[float] | None = None
    if point_on_face_obj is not None:
        try:
            point_on_face_cm = [
                float(point_on_face_obj.X),
                float(point_on_face_obj.Y),
                float(point_on_face_obj.Z),
            ]
        except Exception:
            point_on_face_cm = None

    centroid_mm = _point_obj_to_mm(point_on_face_obj)
    if centroid_mm is None and range_box_mm is not None:
        lo = range_box_mm["min_mm"]
        hi = range_box_mm["max_mm"]
        centroid_mm = [round((lo[i] + hi[i]) / 2.0, 6) for i in range(3)]

    normal = _read_face_outward_normal(face, point_cm=point_on_face_cm)

    geom = getattr(face, "Geometry", None)
    axis: list[float] | None = None
    radius_mm: float | None = None
    diameter_mm: float | None = None
    base_point_mm: list[float] | None = None
    half_angle_deg: float | None = None

    if geom is not None:
        axis = _vector_obj_to_unit(getattr(geom, "AxisVector", None))
        if axis is None and surface_label == "plane":
            axis = normal

        base_point_mm = (
            _point_obj_to_mm(getattr(geom, "BasePoint", None))
            or _point_obj_to_mm(getattr(geom, "CenterPoint", None))
            or _point_obj_to_mm(getattr(geom, "RootPoint", None))
        )

        radius_mm = _safe_positive_mm(getattr(geom, "Radius", None))
        if radius_mm is None:
            radius_mm = _safe_positive_mm(getattr(geom, "MajorRadius", None))
        if radius_mm is not None:
            diameter_mm = round(radius_mm * 2.0, 6)

        raw_half_angle = getattr(geom, "HalfAngle", None)
        if raw_half_angle is not None:
            try:
                half_angle_deg = round(rad_to_deg(float(raw_half_angle)), 6)
            except (TypeError, ValueError):
                pass

    feat_name = _feature_name(face)
    sig_payload = {
        "surface_type": surface_label,
        "centroid_mm": centroid_mm,
        "normal": normal,
        "axis": axis,
        "area_mm2": area_mm2,
        "radius_mm": radius_mm,
    }
    sig = geometry_signature(sig_payload)
    ref = SemanticEntityReference(
        entity_type="face",
        feature_name=feat_name,
        geometry_signature=sig,
    )

    return {
        "entity_id": f"B{body_index}:F{face_index}",
        "entity_type": "face",
        "body_index": body_index,
        "face_index": face_index,
        "transient_key": _transient_key(face),
        "feature_name": feat_name,
        "surface_type_code": surface_type_code,
        "surface_type": surface_label,
        "area_mm2": area_mm2,
        "centroid_mm": centroid_mm,
        "range_box_mm": range_box_mm,
        "normal": normal,
        "axis": axis,
        "base_point_mm": base_point_mm,
        "radius_mm": radius_mm,
        "diameter_mm": diameter_mm,
        "half_angle_deg": half_angle_deg,
        "edge_count": _collection_count(getattr(face, "Edges", None)),
        "geometry_signature": sig,
        "semantic_reference": ref.to_dict(),
        "errors": errors,
    }


def describe_edge_topology(
    edge: Any,
    *,
    body_index: int = 1,
    edge_index: int = 1,
    include_adjacent_faces: bool = True,
    convex_keys: set[int] | None = None,
    concave_keys: set[int] | None = None,
) -> dict[str, Any]:
    """Extract a deterministic MMGS geometric descriptor for an Inventor ``Edge``."""
    errors: list[str] = []

    raw_curve_type = getattr(edge, "GeometryType", None)
    if raw_curve_type is None:
        raw_curve_type = getattr(edge, "CurveType", int(CurveTypeEnum.kUnknownCurve))
    try:
        curve_type_code = int(raw_curve_type)
    except (TypeError, ValueError):
        curve_type_code = int(CurveTypeEnum.kUnknownCurve)
        errors.append(f"Invalid Edge GeometryType/CurveType value: {raw_curve_type!r}")
    curve_label = curve_type_name(curve_type_code)

    is_line = curve_type_code in (
        int(CurveTypeEnum.kLineCurve),
        int(CurveTypeEnum.kLineSegmentCurve),
    )
    is_full_circle = curve_type_code == int(CurveTypeEnum.kCircleCurve)
    is_arc = curve_type_code == int(CurveTypeEnum.kCircularArcCurve)
    is_circle = is_full_circle or is_arc

    # Endpoints via StartVertex / StopVertex (Inventor uses StopVertex, not EndVertex)
    start_mm: list[float] | None = None
    end_mm: list[float] | None = None
    try:
        sv = getattr(edge, "StartVertex", None)
        if sv is not None:
            start_mm = _point_obj_to_mm(getattr(sv, "Point", None))
    except Exception as exc:
        errors.append(f"Failed to read StartVertex: {exc}")

    try:
        ev = getattr(edge, "StopVertex", None)
        if ev is not None:
            end_mm = _point_obj_to_mm(getattr(ev, "Point", None))
    except Exception as exc:
        errors.append(f"Failed to read StopVertex: {exc}")

    # CurveEvaluator: parameter extents, exact arc length, midpoint, tangent, RangeBox
    evaluator = getattr(edge, "Evaluator", None)
    length_mm: float | None = None
    mid_mm: list[float] | None = None
    direction: list[float] | None = None
    range_box_mm: dict[str, list[float]] | None = None

    if evaluator is not None:
        try:
            range_box_mm = _range_box_to_mm(getattr(evaluator, "RangeBox", None))
        except Exception as exc:
            errors.append(f"Failed to read Edge.Evaluator.RangeBox: {exc}")

        min_param: float | None = None
        max_param: float | None = None
        get_extents = getattr(evaluator, "GetParamExtents", None)
        if callable(get_extents):
            last_ext_exc: Exception | None = None
            for call_args in ((0.0, 0.0), ()):
                try:
                    extents = get_extents(*call_args)
                    pair = _extract_byref_pair(extents)
                    if pair is not None:
                        min_param, max_param = pair
                        last_ext_exc = None
                        break
                except Exception as exc:
                    last_ext_exc = exc
            if last_ext_exc is not None and min_param is None:
                errors.append(f"Failed to read GetParamExtents: {last_ext_exc}")

        if min_param is not None and max_param is not None and max_param > min_param:
            get_len = getattr(evaluator, "GetLengthAtParam", None)
            if callable(get_len):
                last_len_exc: Exception | None = None
                for call_args in ((min_param, max_param, 0.0), (min_param, max_param)):
                    try:
                        raw_len = get_len(*call_args)
                        scalar_len = _extract_byref_scalar(raw_len)
                        length_mm = _safe_positive_mm(scalar_len if scalar_len is not None else raw_len)
                        if length_mm is not None:
                            last_len_exc = None
                            break
                    except Exception as exc:
                        last_len_exc = exc
                if last_len_exc is not None and length_mm is None:
                    errors.append(f"Failed to read GetLengthAtParam: {last_len_exc}")

            mid_param = (min_param + max_param) / 2.0
            get_pt = getattr(evaluator, "GetPointAtParam", None)
            if callable(get_pt):
                for call_args in (([mid_param], []), ([mid_param],)):
                    try:
                        raw_pt = get_pt(*call_args)
                        pt_vec = _extract_byref_vector(raw_pt, dims=3)
                        if pt_vec is not None:
                            mid_mm = _point_obj_to_mm(pt_vec)
                            break
                    except Exception:
                        continue

            if is_line:
                get_tan = getattr(evaluator, "GetTangent", None)
                if callable(get_tan):
                    for call_args in (([mid_param], []), ([mid_param],)):
                        try:
                            raw_tan = get_tan(*call_args)
                            tan_vec = _extract_byref_vector(raw_tan, dims=3)
                            if tan_vec is not None:
                                direction = _normalize_vector(tan_vec)
                                break
                        except Exception:
                            continue

    # Inspect Edge.Geometry (LineSegment, Circle, Arc3d, etc.)
    geom = getattr(edge, "Geometry", None)
    center_mm: list[float] | None = None
    axis: list[float] | None = None
    radius_mm: float | None = None
    diameter_mm: float | None = None

    if geom is not None:
        if start_mm is None:
            start_mm = _point_obj_to_mm(getattr(geom, "StartPoint", None))
        if end_mm is None:
            end_mm = _point_obj_to_mm(getattr(geom, "EndPoint", None))
        if mid_mm is None:
            mid_mm = _point_obj_to_mm(getattr(geom, "MidPoint", None))

        if is_line and direction is None:
            direction = _vector_obj_to_unit(getattr(geom, "Direction", None))

        if is_circle:
            center_mm = _point_obj_to_mm(getattr(geom, "Center", None))
            axis = _vector_obj_to_unit(getattr(geom, "Normal", None))
            radius_mm = _safe_positive_mm(getattr(geom, "Radius", None))
            if radius_mm is not None:
                diameter_mm = round(radius_mm * 2.0, 6)
                if length_mm is None:
                    if is_full_circle:
                        length_mm = round(2.0 * math.pi * radius_mm, 6)
                    else:
                        sweep = getattr(geom, "SweepAngle", None)
                        if sweep is not None and math.isfinite(float(sweep)) and float(sweep) > 0:
                            length_mm = round(radius_mm * float(sweep), 6)

    # Fallbacks for midpoint, direction, and linear length
    if mid_mm is None:
        if is_full_circle and center_mm is not None:
            mid_mm = list(center_mm)
        elif start_mm is not None and end_mm is not None:
            mid_mm = [round((start_mm[i] + end_mm[i]) / 2.0, 6) for i in range(3)]
        else:
            mid_mm = _point_obj_to_mm(getattr(edge, "PointOnEdge", None))

    if is_line and start_mm is not None and end_mm is not None:
        delta = [end_mm[i] - start_mm[i] for i in range(3)]
        if direction is None:
            direction = _normalize_vector(delta)
        if length_mm is None:
            dist = math.sqrt(sum(c * c for c in delta))
            if math.isfinite(dist) and dist > 0.0:
                length_mm = round(dist, 6)

    if is_full_circle and center_mm is not None:
        # For closed circles, mid_point_mm is most usefully the circle center if PointOnEdge was not set
        # or if start==end; keep center_mm explicit and use center_mm as canonical position for holes.
        mid_mm = list(center_mm)

    # Adjacent faces & convexity analysis
    adjacent_faces: list[dict[str, Any]] = []
    if include_adjacent_faces:
        faces_col = getattr(edge, "Faces", None)
        if faces_col is not None:
            try:
                for adj_idx, adj_face in iter_com_collection(faces_col):
                    f_desc = describe_face(adj_face, body_index=body_index, face_index=adj_idx)
                    adjacent_faces.append(
                        {
                            "transient_key": f_desc["transient_key"],
                            "surface_type": f_desc["surface_type"],
                            "normal": f_desc["normal"],
                            "centroid_mm": f_desc["centroid_mm"],
                            "feature_name": f_desc["feature_name"],
                        }
                    )
            except Exception as exc:
                errors.append(f"Failed to read adjacent Edge.Faces: {exc}")

    convexity = _compute_edge_convexity(
        edge,
        mid_mm,
        adjacent_faces,
        convex_keys=convex_keys,
        concave_keys=concave_keys,
    )

    sig_payload = {
        "curve_type": curve_label,
        "mid_point_mm": mid_mm,
        "length_mm": length_mm,
        "direction": direction,
        "center_mm": center_mm,
        "axis": axis,
        "radius_mm": radius_mm,
    }
    sig = geometry_signature(sig_payload)
    ref = SemanticEntityReference(
        entity_type="edge",
        feature_name=adjacent_faces[0]["feature_name"] if adjacent_faces else None,
        geometry_signature=sig,
    )

    return {
        "entity_id": f"B{body_index}:E{edge_index}",
        "entity_type": "edge",
        "body_index": body_index,
        "edge_index": edge_index,
        "transient_key": _transient_key(edge),
        "curve_type_code": curve_type_code,
        "curve_type": curve_label,
        "is_line": is_line,
        "is_circle": is_circle,
        "is_full_circle": is_full_circle,
        "is_arc": is_arc,
        "length_mm": length_mm,
        "start_point_mm": start_mm,
        "end_point_mm": end_mm,
        "mid_point_mm": mid_mm,
        "center_mm": center_mm,
        "direction": direction,
        "axis": axis if axis is not None else direction,
        "radius_mm": radius_mm,
        "diameter_mm": diameter_mm,
        "range_box_mm": range_box_mm,
        "convexity": convexity,
        "adjacent_face_count": len(adjacent_faces),
        "adjacent_faces": adjacent_faces,
        "geometry_signature": sig,
        "semantic_reference": ref.to_dict(),
        "errors": errors,
    }


def describe_body(
    body: Any,
    *,
    body_index: int = 1,
    include_faces: bool = True,
    include_edges: bool = True,
    max_faces: int | None = None,
    max_edges: int | None = None,
) -> dict[str, Any]:
    """Build a structured MMGS topology summary for an Inventor ``SurfaceBody``."""
    errors: list[str] = []

    name = str(getattr(body, "Name", f"Solid{body_index}") or f"Solid{body_index}")
    is_solid = bool(getattr(body, "IsSolid", True))
    visible = bool(getattr(body, "Visible", True))
    range_box_mm = _range_box_to_mm(getattr(body, "RangeBox", None))

    volume_mm3: float | None = None
    try:
        raw_vol = getattr(body, "Volume", None)
        if raw_vol is not None and math.isfinite(float(raw_vol)) and float(raw_vol) >= 0.0:
            volume_mm3 = round(float(raw_vol) * _CM3_TO_MM3, 6)
    except Exception as exc:
        errors.append(f"Body {body_index} failed to read Volume: {exc}")

    faces_col = getattr(body, "Faces", None)
    edges_col = getattr(body, "Edges", None)
    face_count = _collection_count(faces_col)
    edge_count = _collection_count(edges_col)

    faces_out: list[dict[str, Any]] = []
    if include_faces and faces_col is not None:
        try:
            for f_idx, face in iter_com_collection(faces_col):
                if max_faces is not None and len(faces_out) >= max_faces:
                    break
                f_desc = describe_face(face, body_index=body_index, face_index=f_idx)
                faces_out.append(f_desc)
                errors.extend(f"{f_desc['entity_id']}: {err}" for err in f_desc["errors"])
        except Exception as exc:
            errors.append(f"Body {body_index} failed to iterate Faces: {exc}")

    convex_keys = _collect_transient_keys(getattr(body, "ConvexEdges", None))
    concave_keys = _collect_transient_keys(getattr(body, "ConcaveEdges", None))

    edges_out: list[dict[str, Any]] = []
    if include_edges and edges_col is not None:
        try:
            for e_idx, edge in iter_com_collection(edges_col):
                if max_edges is not None and len(edges_out) >= max_edges:
                    break
                e_desc = describe_edge_topology(
                    edge,
                    body_index=body_index,
                    edge_index=e_idx,
                    include_adjacent_faces=True,
                    convex_keys=convex_keys,
                    concave_keys=concave_keys,
                )
                edges_out.append(e_desc)
                errors.extend(f"{e_desc['entity_id']}: {err}" for err in e_desc["errors"])
        except Exception as exc:
            errors.append(f"Body {body_index} failed to iterate Edges: {exc}")

    return {
        "body_index": body_index,
        "name": name,
        "is_solid": is_solid,
        "visible": visible,
        "volume_mm3": volume_mm3,
        "range_box_mm": range_box_mm,
        "face_count": face_count,
        "edge_count": edge_count,
        "faces_truncated": max_faces is not None and face_count > len(faces_out),
        "edges_truncated": max_edges is not None and edge_count > len(edges_out),
        "faces": faces_out,
        "edges": edges_out,
        "errors": errors,
    }


def inspect_part_entities(
    doc: Any,
    *,
    body_index: int | None = None,
    include_faces: bool = True,
    include_edges: bool = True,
    max_faces: int | None = 200,
    max_edges: int | None = 500,
) -> dict[str, Any]:
    """Inspect all B-Rep bodies, faces, and edges of an Inventor PartDocument in MMGS."""
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        return {
            "ok": False,
            "document": str(getattr(part_doc, "DisplayName", "") or ""),
            "body_count": 0,
            "bodies": [],
            "errors": ["PartComponentDefinition has no SurfaceBodies collection."],
        }

    bodies: list[dict[str, Any]] = []
    errors: list[str] = []
    total_faces = 0
    total_edges = 0

    for b_idx, body in iter_com_collection(bodies_col):
        if body_index is not None and b_idx != body_index:
            continue
        b_desc = describe_body(
            body,
            body_index=b_idx,
            include_faces=include_faces,
            include_edges=include_edges,
            max_faces=max_faces,
            max_edges=max_edges,
        )
        bodies.append(b_desc)
        total_faces += b_desc["face_count"]
        total_edges += b_desc["edge_count"]
        errors.extend(b_desc["errors"])

    return {
        "ok": True,
        "units": "mm",
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "body_count": len(bodies),
        "total_face_count": total_faces,
        "total_edge_count": total_edges,
        "bodies": bodies,
        "errors": errors,
    }


def resolve_entity_on_part(
    doc: Any,
    reference: SemanticEntityReference,
    *,
    body_index: int | None = None,
) -> dict[str, Any]:
    """Resolve a ``SemanticEntityReference`` (face or edge) directly against a live PartDocument.

    Returns ``status`` (``resolved`` / ``ambiguous`` / ``not_found``), matched descriptor
    metadata, and ``com_object`` (the live COM Face/Edge) when uniquely resolved.
    """
    _part_doc, comp_def = get_active_part_document(None, doc=doc)
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        return {"status": "not_found", "reference": reference.to_dict(), "candidates": []}

    entity_type = reference.entity_type.strip().lower()
    candidates: list[dict[str, Any]] = []
    com_map: dict[str, Any] = {}

    for b_idx, body in iter_com_collection(bodies_col):
        if body_index is not None and b_idx != body_index:
            continue
        if entity_type == "face":
            for f_idx, face in iter_com_collection(getattr(body, "Faces", None)):
                desc = describe_face(face, body_index=b_idx, face_index=f_idx)
                candidates.append(desc)
                com_map[desc["entity_id"]] = face
        elif entity_type == "edge":
            convex_keys = _collect_transient_keys(getattr(body, "ConvexEdges", None))
            concave_keys = _collect_transient_keys(getattr(body, "ConcaveEdges", None))
            for e_idx, edge in iter_com_collection(getattr(body, "Edges", None)):
                desc = describe_edge_topology(
                    edge,
                    body_index=b_idx,
                    edge_index=e_idx,
                    convex_keys=convex_keys,
                    concave_keys=concave_keys,
                )
                candidates.append(desc)
                com_map[desc["entity_id"]] = edge

    result = resolve_semantic_reference(reference, candidates)
    if result["status"] == "resolved":
        entity_id = result["entity"]["entity_id"]
        result["com_object"] = com_map.get(entity_id)
    return result


__all__ = [
    "SemanticEntityReference",
    "describe_body",
    "describe_edge_topology",
    "describe_face",
    "geometry_signature",
    "inspect_part_entities",
    "reference_from_metadata",
    "resolve_entity_on_part",
    "resolve_semantic_reference",
]
