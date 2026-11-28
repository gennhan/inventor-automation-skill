"""Programmatic Autodesk Inventor B-Rep edge and face selection engine.

1-to-1 port of ``sw_edge_select.py`` adapted to Autodesk Inventor B-Rep:
- Traverses ``SurfaceBodies``, ``Edges``, and ``Faces`` via strict 1-based
  ``iter_com_collection()``.
- Filters edges and faces by deterministic MMGS geometric predicates instead of
  fragile UI clicks or unstable COM pointer assumptions.
- Builds ``TransientObjects.CreateEdgeCollection()``,
  ``CreateFaceCollection()``, and ``CreateObjectCollection()`` ready for
  downstream features (fillet, chamfer, hole placement, shell, constraints).
- Returns structured match counts, matched descriptors, and actionable
  diagnostic reasons whenever 0 entities match.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

try:
    from inv_connect import iter_com_collection
    from inv_entity_reference import (
        _collect_transient_keys,
        _compute_edge_convexity,
        _normalize_vector,
        describe_edge_topology,
        describe_face,
    )
    from inv_session import get_active_part_document
except ImportError:
    from .inv_connect import iter_com_collection  # type: ignore[no-redef]
    from .inv_entity_reference import (  # type: ignore[no-redef]
        _collect_transient_keys,
        _compute_edge_convexity,
        _normalize_vector,
        describe_edge_topology,
        describe_face,
    )
    from .inv_session import get_active_part_document  # type: ignore[no-redef]


_AXIS_VECTORS: dict[str, tuple[float, float, float]] = {
    "x": (1.0, 0.0, 0.0),
    "y": (0.0, 1.0, 0.0),
    "z": (0.0, 0.0, 1.0),
}

_VALID_CURVE_TYPES = frozenset(
    {"line", "circle", "arc", "ellipse", "elliptical_arc", "bspline", "polyline"}
)
_VALID_CONVEXITIES = frozenset({"convex", "concave", "smooth"})


def _is_parallel(
    first: Iterable[float] | None,
    second: Iterable[float] | None,
    angle_tolerance_deg: float = 1.0,
) -> bool:
    """Return True if two unit vectors are parallel or anti-parallel within tolerance."""
    if first is None or second is None:
        return False
    u = list(first)
    v = list(second)
    if len(u) != 3 or len(v) != 3 or not all(math.isfinite(val) for val in u + v):
        return False
    dot = abs(sum(a * b for a, b in zip(u, v)))
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot)) <= angle_tolerance_deg


def _is_aligned(
    first: Iterable[float] | None,
    second: Iterable[float] | None,
    angle_tolerance_deg: float = 1.0,
) -> bool:
    """Return True if two unit vectors point in the same direction (signed) within tolerance."""
    if first is None or second is None:
        return False
    u = list(first)
    v = list(second)
    if len(u) != 3 or len(v) != 3 or not all(math.isfinite(val) for val in u + v):
        return False
    dot = sum(a * b for a, b in zip(u, v))
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot)) <= angle_tolerance_deg


def _validate_non_negative(name: str, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return float(value)


def _validate_finite(name: str, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _parse_axis_vector(axis: Any) -> tuple[str, tuple[float, float, float] | None]:
    """Parse axis specifier ('all', 'vertical', 'x'/'y'/'z', or 3-vector) to unit vector."""
    if axis is None:
        return "all", None
    if isinstance(axis, str):
        key = axis.strip().lower()
        if key == "all":
            return "all", None
        if key == "vertical":
            return "z", _AXIS_VECTORS["z"]
        if key in _AXIS_VECTORS:
            return key, _AXIS_VECTORS[key]
        raise ValueError(f"Unknown edge selection axis: {axis!r}")
    if isinstance(axis, (list, tuple)) and len(axis) == 3:
        unit = _normalize_vector(axis)
        if unit is None:
            raise ValueError("Axis vector must be a finite non-zero 3-element vector")
        return f"vector({unit[0]:.3f},{unit[1]:.3f},{unit[2]:.3f})", (unit[0], unit[1], unit[2])
    raise ValueError(f"Unknown edge selection axis: {axis!r}")


def _parse_curve_types(curve_type: Any) -> set[str] | None:
    if curve_type is None:
        return None
    if isinstance(curve_type, str):
        items = [curve_type]
    elif isinstance(curve_type, (list, tuple, set, frozenset)):
        items = list(curve_type)
    else:
        raise ValueError(f"curve_type must be a string or iterable of strings; got {curve_type!r}")
    normalized: set[str] = set()
    for item in items:
        val = str(item).strip().lower()
        if val not in _VALID_CURVE_TYPES:
            raise ValueError(
                f"Unsupported curve_type {item!r}. Expected one of {sorted(_VALID_CURVE_TYPES)}."
            )
        normalized.add(val)
    return normalized


def _strip_com_handles(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe copy of an edge/face descriptor without raw COM references."""
    return {k: v for k, v in descriptor.items() if k not in {"edge", "face"}}


# ---------------------------------------------------------------------------
# Descriptor & Iteration API (Parity with sw_edge_select.py)
# ---------------------------------------------------------------------------


def describe_edge(
    edge: Any,
    index: int = 1,
    *,
    body_index: int = 1,
    convex_keys: set[int] | None = None,
    concave_keys: set[int] | None = None,
) -> dict[str, Any]:
    """Describe a single Inventor B-Rep ``Edge`` in MMGS and attach its COM handle."""
    desc = describe_edge_topology(
        edge,
        body_index=body_index,
        edge_index=index,
        include_adjacent_faces=True,
        convex_keys=convex_keys,
        concave_keys=concave_keys,
    )
    desc["index"] = index
    desc["edge"] = edge
    return desc


def describe_convexity(
    edge: Any,
    *,
    convex_keys: set[int] | None = None,
    concave_keys: set[int] | None = None,
) -> str | None:
    """Classify an Inventor ``Edge`` as ``'convex'``, ``'concave'``, ``'smooth'``, or ``None``."""
    if edge is None:
        return None
    desc = describe_edge_topology(
        edge,
        include_adjacent_faces=True,
        convex_keys=convex_keys,
        concave_keys=concave_keys,
    )
    return _compute_edge_convexity(
        edge,
        desc.get("mid_point_mm"),
        desc.get("adjacent_faces") or [],
        convex_keys=convex_keys,
        concave_keys=concave_keys,
    )


def iter_model_edges(
    doc: Any,
    body_index: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Iterate all B-Rep edges of an Inventor PartDocument using 1-based COM indexing.

    Returns:
        ``(descriptors, errors)`` where each descriptor contains MMGS geometry
        plus the live ``"edge"`` COM object.
    """
    descriptors: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        _part_doc, comp_def = get_active_part_document(None, doc=doc)
        bodies_col = getattr(comp_def, "SurfaceBodies", None)
        if bodies_col is None:
            return descriptors, ["PartComponentDefinition has no SurfaceBodies collection."]
    except Exception as exc:
        return descriptors, [f"Failed to read solid bodies: {exc}"]

    global_index = 0
    for b_idx, body in iter_com_collection(bodies_col):
        if body_index is not None and b_idx != body_index:
            continue
        convex_keys = _collect_transient_keys(getattr(body, "ConvexEdges", None))
        concave_keys = _collect_transient_keys(getattr(body, "ConcaveEdges", None))
        edges_col = getattr(body, "Edges", None)
        if edges_col is None:
            errors.append(f"Body {b_idx} has no Edges collection.")
            continue
        try:
            for e_idx, edge in iter_com_collection(edges_col):
                global_index += 1
                desc = describe_edge(
                    edge,
                    index=global_index,
                    body_index=b_idx,
                    convex_keys=convex_keys,
                    concave_keys=concave_keys,
                )
                desc["edge_index"] = e_idx
                descriptors.append(desc)
                errors.extend(
                    f"Body {b_idx} edge {e_idx}: {err}" for err in desc.get("errors", [])
                )
        except Exception as exc:
            errors.append(f"Body {b_idx} failed to read edges: {exc}")

    return descriptors, errors


def iter_model_faces(
    doc: Any,
    body_index: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Iterate all B-Rep faces of an Inventor PartDocument using 1-based COM indexing."""
    descriptors: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        _part_doc, comp_def = get_active_part_document(None, doc=doc)
        bodies_col = getattr(comp_def, "SurfaceBodies", None)
        if bodies_col is None:
            return descriptors, ["PartComponentDefinition has no SurfaceBodies collection."]
    except Exception as exc:
        return descriptors, [f"Failed to read solid bodies: {exc}"]

    global_index = 0
    for b_idx, body in iter_com_collection(bodies_col):
        if body_index is not None and b_idx != body_index:
            continue
        faces_col = getattr(body, "Faces", None)
        if faces_col is None:
            errors.append(f"Body {b_idx} has no Faces collection.")
            continue
        try:
            for f_idx, face in iter_com_collection(faces_col):
                global_index += 1
                desc = describe_face(face, body_index=b_idx, face_index=f_idx)
                desc["index"] = global_index
                desc["face"] = face
                descriptors.append(desc)
                errors.extend(
                    f"Body {b_idx} face {f_idx}: {err}" for err in desc.get("errors", [])
                )
        except Exception as exc:
            errors.append(f"Body {b_idx} failed to read faces: {exc}")

    return descriptors, errors


# ---------------------------------------------------------------------------
# Geometric Edge & Face Filter Engines
# ---------------------------------------------------------------------------


def filter_edges(
    descriptors: Iterable[Mapping[str, Any]],
    *,
    curve_type: str | Iterable[str] | None = None,
    axis: str | Iterable[float] = "all",
    min_length_mm: float | None = None,
    max_length_mm: float | None = None,
    length_mm: float | None = None,
    length_tolerance_mm: float = 0.05,
    circular: bool | None = None,
    diameter_mm: float | None = None,
    diameter_tolerance_mm: float = 0.05,
    radius_mm: float | None = None,
    radius_tolerance_mm: float = 0.05,
    position_mm: Iterable[float] | None = None,
    position_tolerance_mm: float = 0.1,
    target_x_mm: float | None = None,
    target_y_mm: float | None = None,
    target_z_mm: float | None = None,
    tol_mm: float = 0.1,
    min_x_mm: float | None = None,
    max_x_mm: float | None = None,
    min_y_mm: float | None = None,
    max_y_mm: float | None = None,
    min_z_mm: float | None = None,
    max_z_mm: float | None = None,
    convexity: str | None = None,
    convex_only: bool = False,
    concave_only: bool = False,
    smooth_only: bool = False,
    angle_tolerance_deg: float = 1.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filter B-Rep edge descriptors by MMGS geometric conditions.

    Preserves 100% of ``sw_edge_select.filter_edges`` parameters and validation,
    and extends them with ``curve_type``, ``length_mm``, ``radius_mm``,
    single-axis targets (``target_x_mm``/``y``/``z`` + ``tol_mm``), bounding-box
    slices (``min_x_mm``..``max_z_mm``), arbitrary axis vectors, and explicit
    ``convexity`` (``'convex'`` / ``'concave'`` / ``'smooth'``).
    """
    for param_name, val in (
        ("min_length_mm", min_length_mm),
        ("max_length_mm", max_length_mm),
        ("length_mm", length_mm),
        ("length_tolerance_mm", length_tolerance_mm),
        ("diameter_mm", diameter_mm),
        ("diameter_tolerance_mm", diameter_tolerance_mm),
        ("radius_mm", radius_mm),
        ("radius_tolerance_mm", radius_tolerance_mm),
        ("position_tolerance_mm", position_tolerance_mm),
        ("tol_mm", tol_mm),
        ("angle_tolerance_deg", angle_tolerance_deg),
    ):
        _validate_non_negative(param_name, val)

    for param_name, val in (
        ("target_x_mm", target_x_mm),
        ("target_y_mm", target_y_mm),
        ("target_z_mm", target_z_mm),
        ("min_x_mm", min_x_mm),
        ("max_x_mm", max_x_mm),
        ("min_y_mm", min_y_mm),
        ("max_y_mm", max_y_mm),
        ("min_z_mm", min_z_mm),
        ("max_z_mm", max_z_mm),
    ):
        _validate_finite(param_name, val)

    if min_length_mm is not None and max_length_mm is not None and min_length_mm > max_length_mm:
        raise ValueError("min_length_mm cannot exceed max_length_mm")
    for lo_name, lo, hi_name, hi in (
        ("min_x_mm", min_x_mm, "max_x_mm", max_x_mm),
        ("min_y_mm", min_y_mm, "max_y_mm", max_y_mm),
        ("min_z_mm", min_z_mm, "max_z_mm", max_z_mm),
    ):
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{lo_name} cannot exceed {hi_name}")

    allowed_curves = _parse_curve_types(curve_type)
    axis_label, target_vector = _parse_axis_vector(axis)

    pos_tuple: tuple[float, float, float] | None = None
    if position_mm is not None:
        pos_list = list(position_mm)
        if len(pos_list) != 3 or not all(
            not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
            for v in pos_list
        ):
            raise ValueError("Edge selection position_mm must contain three finite coordinates")
        pos_tuple = (float(pos_list[0]), float(pos_list[1]), float(pos_list[2]))

    required_convexity: str | None = None
    if convexity is not None:
        c_val = str(convexity).strip().lower()
        if c_val not in _VALID_CONVEXITIES:
            raise ValueError(
                f"Unknown convexity filter {convexity!r}. Expected one of {sorted(_VALID_CONVEXITIES)}."
            )
        required_convexity = c_val

    selected: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for raw_desc in descriptors:
        descriptor = dict(raw_desc)
        reasons: list[str] = []

        if descriptor.get("is_line") is None and descriptor.get("is_circle") is None:
            reasons.append("Curve type unknown")

        if allowed_curves is not None:
            actual_ct = str(descriptor.get("curve_type") or "").lower()
            if actual_ct not in allowed_curves:
                reasons.append(f"curve_type '{actual_ct}' not in {sorted(allowed_curves)}")

        if min_length_mm is not None:
            length = descriptor.get("length_mm")
            if length is None or not math.isfinite(length) or length < min_length_mm:
                reasons.append(f"length {length} < {min_length_mm}")

        if max_length_mm is not None:
            length = descriptor.get("length_mm")
            if length is None or not math.isfinite(length) or length > max_length_mm:
                reasons.append(f"length {length} > {max_length_mm}")

        if length_mm is not None:
            length = descriptor.get("length_mm")
            if length is None or not math.isfinite(length):
                reasons.append("length unknown")
            elif abs(length - length_mm) > length_tolerance_mm:
                reasons.append(f"length {length} deviates from {length_mm}+/-{length_tolerance_mm}")

        if circular is not None:
            if descriptor.get("is_circle") is None or bool(descriptor.get("is_circle")) != bool(circular):
                reasons.append(f"circularity mismatch (required circular={circular})")

        if diameter_mm is not None:
            actual_d = descriptor.get("diameter_mm")
            if actual_d is None or not math.isfinite(actual_d) or actual_d <= 0:
                reasons.append("diameter unknown")
            elif abs(actual_d - diameter_mm) > diameter_tolerance_mm:
                reasons.append(
                    f"diameter {actual_d} deviates from {diameter_mm}+/-{diameter_tolerance_mm}"
                )

        if radius_mm is not None:
            actual_r = descriptor.get("radius_mm")
            if actual_r is None and descriptor.get("diameter_mm") is not None:
                actual_r = float(descriptor["diameter_mm"]) / 2.0
            if actual_r is None or not math.isfinite(actual_r) or actual_r <= 0:
                reasons.append("radius unknown")
            elif abs(actual_r - radius_mm) > radius_tolerance_mm:
                reasons.append(
                    f"radius {actual_r} deviates from {radius_mm}+/-{radius_tolerance_mm}"
                )

        midpoint = descriptor.get("mid_point_mm")
        has_valid_mid = (
            midpoint is not None
            and len(midpoint) == 3
            and all(math.isfinite(val) for val in midpoint)
        )

        if pos_tuple is not None:
            if not has_valid_mid:
                reasons.append("midpoint unknown")
            else:
                distance = max(abs(midpoint[i] - pos_tuple[i]) for i in range(3))
                if distance > position_tolerance_mm:
                    reasons.append(f"midpoint offset {distance:.3f}mm > {position_tolerance_mm}mm")

        for coord_idx, coord_name, target_val in (
            (0, "x", target_x_mm),
            (1, "y", target_y_mm),
            (2, "z", target_z_mm),
        ):
            if target_val is not None:
                if not has_valid_mid:
                    reasons.append(f"midpoint {coord_name} unknown")
                elif abs(midpoint[coord_idx] - target_val) > tol_mm:
                    reasons.append(
                        f"midpoint {coord_name}={midpoint[coord_idx]:.3f}mm outside {target_val}+/-{tol_mm}mm"
                    )

        for coord_idx, coord_name, lo_val, hi_val in (
            (0, "x", min_x_mm, max_x_mm),
            (1, "y", min_y_mm, max_y_mm),
            (2, "z", min_z_mm, max_z_mm),
        ):
            if lo_val is not None or hi_val is not None:
                if not has_valid_mid:
                    reasons.append(f"midpoint {coord_name} unknown for bounding box filter")
                else:
                    coord_v = midpoint[coord_idx]
                    if lo_val is not None and coord_v < lo_val - tol_mm:
                        reasons.append(f"midpoint {coord_name}={coord_v:.3f}mm < min_{coord_name}_mm {lo_val}")
                    if hi_val is not None and coord_v > hi_val + tol_mm:
                        reasons.append(f"midpoint {coord_name}={coord_v:.3f}mm > max_{coord_name}_mm {hi_val}")

        if target_vector is not None:
            if descriptor.get("is_circle"):
                # Match circular edge axis if circular=True or curve_type includes circle/arc,
                # otherwise keep strict sw_edge_select behavior rejecting circles for linear axis filters.
                if circular is True or (allowed_curves and allowed_curves.issubset({"circle", "arc"})):
                    if not _is_parallel(descriptor.get("axis"), target_vector, angle_tolerance_deg):
                        reasons.append(f"circle axis not parallel to {axis_label}")
                else:
                    reasons.append("circular edge has no linear direction")
            elif not _is_parallel(descriptor.get("direction"), target_vector, angle_tolerance_deg):
                reasons.append(f"direction not parallel to {axis_label}")

        if convex_only or concave_only or smooth_only or required_convexity is not None:
            actual_conv = descriptor.get("convexity")
            if actual_conv is None and descriptor.get("edge") is not None:
                actual_conv = describe_convexity(descriptor.get("edge"))
                descriptor["convexity"] = actual_conv
            if actual_conv is not None:
                if convex_only and actual_conv != "convex":
                    reasons.append(f"not convex ({actual_conv})")
                if concave_only and actual_conv != "concave":
                    reasons.append(f"not concave ({actual_conv})")
                if smooth_only and actual_conv != "smooth":
                    reasons.append(f"not smooth ({actual_conv})")
                if required_convexity is not None and actual_conv != required_convexity:
                    reasons.append(f"convexity '{actual_conv}' != '{required_convexity}'")
            elif required_convexity is not None or smooth_only:
                reasons.append(f"convexity unknown (required {required_convexity or 'smooth'})")

        if reasons:
            rejected.append(
                {
                    "index": descriptor.get("index"),
                    "entity_id": descriptor.get("entity_id"),
                    "reasons": reasons,
                }
            )
        else:
            selected.append(descriptor)

    return selected, rejected


def filter_edges_compound(
    descriptors: Iterable[Mapping[str, Any]],
    filter_specs: list[Mapping[str, Any]],
    *,
    mode: str = "union",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate a compound list of edge filter specs via ``'union'`` or ``'intersection'``."""
    if mode not in {"union", "intersection"}:
        raise ValueError(f"compound mode must be 'union' or 'intersection'; got {mode!r}")

    all_descs = [dict(d) for d in descriptors]
    if not filter_specs:
        return all_descs, []

    if mode == "intersection":
        current = all_descs
        all_rejected: list[dict[str, Any]] = []
        for spec in filter_specs:
            current, rej = filter_edges(current, **dict(spec))
            all_rejected.extend(rej)
        return current, all_rejected

    # Union mode: collect deduplicated matches in deterministic order
    matched_by_key: dict[Any, dict[str, Any]] = {}
    rejected_reasons: dict[Any, list[str]] = {}
    for spec in filter_specs:
        sel, rej = filter_edges(all_descs, **dict(spec))
        for item in sel:
            key = item.get("entity_id") or item.get("index")
            matched_by_key[key] = item
        for r in rej:
            key = r.get("entity_id") or r.get("index")
            rejected_reasons.setdefault(key, []).extend(r.get("reasons", []))

    selected = list(matched_by_key.values())
    rejected = [
        {
            "index": d.get("index"),
            "entity_id": d.get("entity_id"),
            "reasons": rejected_reasons.get(d.get("entity_id") or d.get("index"), []),
        }
        for d in all_descs
        if (d.get("entity_id") or d.get("index")) not in matched_by_key
    ]
    return selected, rejected


def filter_faces(
    descriptors: Iterable[Mapping[str, Any]],
    *,
    surface_type: str | Iterable[str] | None = None,
    normal: str | Iterable[float] | None = None,
    signed_normal: bool = True,
    angle_tolerance_deg: float = 1.0,
    min_area_mm2: float | None = None,
    max_area_mm2: float | None = None,
    diameter_mm: float | None = None,
    diameter_tolerance_mm: float = 0.05,
    radius_mm: float | None = None,
    radius_tolerance_mm: float = 0.05,
    target_x_mm: float | None = None,
    target_y_mm: float | None = None,
    target_z_mm: float | None = None,
    tol_mm: float = 0.1,
    min_x_mm: float | None = None,
    max_x_mm: float | None = None,
    min_y_mm: float | None = None,
    max_y_mm: float | None = None,
    min_z_mm: float | None = None,
    max_z_mm: float | None = None,
    feature_name: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filter B-Rep face descriptors by surface type, normal, area, radius, and position."""
    for pname, val in (
        ("angle_tolerance_deg", angle_tolerance_deg),
        ("min_area_mm2", min_area_mm2),
        ("max_area_mm2", max_area_mm2),
        ("diameter_mm", diameter_mm),
        ("diameter_tolerance_mm", diameter_tolerance_mm),
        ("radius_mm", radius_mm),
        ("radius_tolerance_mm", radius_tolerance_mm),
        ("tol_mm", tol_mm),
    ):
        _validate_non_negative(pname, val)

    for pname, val in (
        ("target_x_mm", target_x_mm),
        ("target_y_mm", target_y_mm),
        ("target_z_mm", target_z_mm),
        ("min_x_mm", min_x_mm),
        ("max_x_mm", max_x_mm),
        ("min_y_mm", min_y_mm),
        ("max_y_mm", max_y_mm),
        ("min_z_mm", min_z_mm),
        ("max_z_mm", max_z_mm),
    ):
        _validate_finite(pname, val)

    allowed_surfaces: set[str] | None = None
    if surface_type is not None:
        raw_items = [surface_type] if isinstance(surface_type, str) else list(surface_type)
        allowed_surfaces = {str(item).strip().lower() for item in raw_items}

    target_normal: tuple[float, float, float] | None = None
    if normal is not None:
        if isinstance(normal, str):
            norm_str = normal.strip().lower()
            sign = -1.0 if norm_str.startswith("-") else 1.0
            key = norm_str.lstrip("+-")
            if key not in _AXIS_VECTORS:
                raise ValueError(f"Unknown face normal axis: {normal!r}")
            vec = _AXIS_VECTORS[key]
            target_normal = (vec[0] * sign, vec[1] * sign, vec[2] * sign)
        elif isinstance(normal, (list, tuple)) and len(normal) == 3:
            unit = _normalize_vector(normal)
            if unit is None:
                raise ValueError("Face normal vector must be a finite non-zero 3-element vector")
            target_normal = (unit[0], unit[1], unit[2])
        else:
            raise ValueError(f"Invalid face normal filter: {normal!r}")

    selected: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for raw_desc in descriptors:
        descriptor = dict(raw_desc)
        reasons: list[str] = []

        if allowed_surfaces is not None:
            actual_st = str(descriptor.get("surface_type") or "").lower()
            if actual_st not in allowed_surfaces:
                reasons.append(f"surface_type '{actual_st}' not in {sorted(allowed_surfaces)}")

        if target_normal is not None:
            face_vec = descriptor.get("normal") or descriptor.get("axis")
            ok = (
                _is_aligned(face_vec, target_normal, angle_tolerance_deg)
                if signed_normal
                else _is_parallel(face_vec, target_normal, angle_tolerance_deg)
            )
            if not ok:
                reasons.append(f"normal/axis {face_vec} does not match target {list(target_normal)}")

        area = descriptor.get("area_mm2")
        if min_area_mm2 is not None and (area is None or area < min_area_mm2):
            reasons.append(f"area {area} < {min_area_mm2}")
        if max_area_mm2 is not None and (area is None or area > max_area_mm2):
            reasons.append(f"area {area} > {max_area_mm2}")

        if diameter_mm is not None:
            actual_d = descriptor.get("diameter_mm")
            if actual_d is None or abs(actual_d - diameter_mm) > diameter_tolerance_mm:
                reasons.append(f"diameter {actual_d} deviates from {diameter_mm}+/-{diameter_tolerance_mm}")

        if radius_mm is not None:
            actual_r = descriptor.get("radius_mm")
            if actual_r is None or abs(actual_r - radius_mm) > radius_tolerance_mm:
                reasons.append(f"radius {actual_r} deviates from {radius_mm}+/-{radius_tolerance_mm}")

        centroid = descriptor.get("centroid_mm")
        has_centroid = centroid is not None and len(centroid) == 3 and all(math.isfinite(v) for v in centroid)
        for coord_idx, coord_name, target_val in (
            (0, "x", target_x_mm),
            (1, "y", target_y_mm),
            (2, "z", target_z_mm),
        ):
            if target_val is not None:
                if not has_centroid:
                    reasons.append(f"centroid {coord_name} unknown")
                elif abs(centroid[coord_idx] - target_val) > tol_mm:
                    reasons.append(
                        f"centroid {coord_name}={centroid[coord_idx]:.3f}mm outside {target_val}+/-{tol_mm}mm"
                    )

        for coord_idx, coord_name, lo_val, hi_val in (
            (0, "x", min_x_mm, max_x_mm),
            (1, "y", min_y_mm, max_y_mm),
            (2, "z", min_z_mm, max_z_mm),
        ):
            if lo_val is not None or hi_val is not None:
                if not has_centroid:
                    reasons.append(f"centroid {coord_name} unknown for bounding box filter")
                else:
                    cv = centroid[coord_idx]
                    if lo_val is not None and cv < lo_val - tol_mm:
                        reasons.append(f"centroid {coord_name}={cv:.3f}mm < min_{coord_name}_mm {lo_val}")
                    if hi_val is not None and cv > hi_val + tol_mm:
                        reasons.append(f"centroid {coord_name}={cv:.3f}mm > max_{coord_name}_mm {hi_val}")

        if feature_name is not None:
            if str(descriptor.get("feature_name") or "") != feature_name:
                reasons.append(
                    f"feature_name '{descriptor.get('feature_name')}' != '{feature_name}'"
                )

        if reasons:
            rejected.append(
                {
                    "index": descriptor.get("index"),
                    "entity_id": descriptor.get("entity_id"),
                    "reasons": reasons,
                }
            )
        else:
            selected.append(descriptor)

    return selected, rejected


# ---------------------------------------------------------------------------
# Inventor TransientObjects Collection Builders
# ---------------------------------------------------------------------------


def build_edge_collection(app: Any, edges: Iterable[Any]) -> Any:
    """Create and populate an Inventor ``EdgeCollection`` via ``TransientObjects``."""
    transient = getattr(app, "TransientObjects", None)
    if transient is None:
        raise RuntimeError("Inventor Application does not expose TransientObjects.")
    col = transient.CreateEdgeCollection()
    for edge in edges:
        if edge is not None:
            col.Add(edge)
    return col


def build_face_collection(app: Any, faces: Iterable[Any]) -> Any:
    """Create and populate an Inventor ``FaceCollection`` via ``TransientObjects``."""
    transient = getattr(app, "TransientObjects", None)
    if transient is None:
        raise RuntimeError("Inventor Application does not expose TransientObjects.")
    col = transient.CreateFaceCollection()
    for face in faces:
        if face is not None:
            col.Add(face)
    return col


def build_object_collection(app: Any, objects: Iterable[Any]) -> Any:
    """Create and populate an Inventor ``ObjectCollection`` via ``TransientObjects``."""
    transient = getattr(app, "TransientObjects", None)
    if transient is None:
        raise RuntimeError("Inventor Application does not expose TransientObjects.")
    col = transient.CreateObjectCollection()
    for obj in objects:
        if obj is not None:
            col.Add(obj)
    return col


# ---------------------------------------------------------------------------
# High-Level Selection & Preview Orchestrators
# ---------------------------------------------------------------------------


def select_edges(
    doc: Any,
    edge_spec: Mapping[str, Any] | list[Mapping[str, Any]] | None = None,
    *,
    app: Any = None,
    body_index: int | None = None,
    select_in_ui: bool = False,
    clear_first: bool = True,
    compound_mode: str = "union",
) -> dict[str, Any]:
    """Select B-Rep edges matching geometric criteria and build an Inventor ``EdgeCollection``.

    Must match at least one edge; otherwise returns ``status='error'`` with
    structured diagnostics so downstream fillet/chamfer calls never act on an
    empty selection.
    """
    descriptors, errors = iter_model_edges(doc, body_index=body_index)
    if not descriptors:
        return {
            "status": "error",
            "selected_count": 0,
            "inspected_count": 0,
            "selected": [],
            "rejected_count": 0,
            "rejected_sample": [],
            "edge_collection": None,
            "diagnostic": "No edges found in model; verify active document is a part with solid bodies.",
            "errors": errors + [
                "No edges found in model; verify active document is a part with solid bodies."
            ],
        }

    if isinstance(edge_spec, list):
        selected, rejected = filter_edges_compound(descriptors, edge_spec, mode=compound_mode)
    else:
        selected, rejected = filter_edges(descriptors, **dict(edge_spec or {}))

    if not selected:
        diag = (
            f"No edges matched filter {edge_spec}. Inspected {len(descriptors)} edges "
            f"({len(rejected)} rejected); relax filter criteria or call inv_inspect_entities "
            "to inspect available B-Rep edges."
        )
        return {
            "status": "error",
            "selected_count": 0,
            "inspected_count": len(descriptors),
            "selected": [],
            "rejected_count": len(rejected),
            "rejected_sample": rejected[:50],
            "edge_collection": None,
            "diagnostic": diag,
            "errors": errors + [diag],
        }

    com_edges = [item["edge"] for item in selected if item.get("edge") is not None]
    target_app = app if app is not None else getattr(doc, "Application", None)
    edge_collection = None
    if target_app is not None and getattr(target_app, "TransientObjects", None) is not None:
        edge_collection = build_edge_collection(target_app, com_edges)

    ui_failures: list[str] = []
    if select_in_ui:
        sel_set = getattr(doc, "SelectSet", None)
        if sel_set is not None:
            if clear_first:
                try:
                    sel_set.Clear()
                except Exception:
                    pass
            for item in selected:
                edge_obj = item.get("edge")
                if edge_obj is None:
                    continue
                try:
                    sel_set.Select(edge_obj)
                except Exception as exc:
                    ui_failures.append(f"Edge {item.get('entity_id')}: Select failed ({exc})")
        else:
            ui_failures.append("Document does not expose SelectSet for UI selection.")

    return {
        "status": "ok",
        "selected_count": len(selected),
        "inspected_count": len(descriptors),
        "selected": [_strip_com_handles(item) for item in selected],
        "rejected_count": len(rejected),
        "rejected_sample": rejected[:20],
        "edge_collection": edge_collection,
        "diagnostic": f"Matched {len(selected)} of {len(descriptors)} edges.",
        "errors": errors + ui_failures,
    }


def preview_select_edges(
    doc: Any,
    edge_spec: Mapping[str, Any] | list[Mapping[str, Any]] | None = None,
    *,
    body_index: int | None = None,
    compound_mode: str = "union",
) -> dict[str, Any]:
    """Read-only JSON-serializable edge selection preview (no UI/document mutation)."""
    result = select_edges(
        doc,
        edge_spec=edge_spec,
        app=None,
        body_index=body_index,
        select_in_ui=False,
        compound_mode=compound_mode,
    )
    result.pop("edge_collection", None)
    result["ok"] = result["status"] == "ok"
    return result


def select_faces(
    doc: Any,
    face_spec: Mapping[str, Any] | None = None,
    *,
    app: Any = None,
    body_index: int | None = None,
    select_in_ui: bool = False,
    clear_first: bool = True,
) -> dict[str, Any]:
    """Select B-Rep faces matching geometric criteria and build an Inventor ``FaceCollection``."""
    descriptors, errors = iter_model_faces(doc, body_index=body_index)
    if not descriptors:
        return {
            "status": "error",
            "selected_count": 0,
            "inspected_count": 0,
            "selected": [],
            "rejected_count": 0,
            "rejected_sample": [],
            "face_collection": None,
            "diagnostic": "No faces found in model; verify active document is a part with solid bodies.",
            "errors": errors + [
                "No faces found in model; verify active document is a part with solid bodies."
            ],
        }

    selected, rejected = filter_faces(descriptors, **dict(face_spec or {}))
    if not selected:
        diag = (
            f"No faces matched filter {face_spec}. Inspected {len(descriptors)} faces "
            f"({len(rejected)} rejected); relax filter criteria or call inv_inspect_entities."
        )
        return {
            "status": "error",
            "selected_count": 0,
            "inspected_count": len(descriptors),
            "selected": [],
            "rejected_count": len(rejected),
            "rejected_sample": rejected[:50],
            "face_collection": None,
            "diagnostic": diag,
            "errors": errors + [diag],
        }

    com_faces = [item["face"] for item in selected if item.get("face") is not None]
    target_app = app if app is not None else getattr(doc, "Application", None)
    face_collection = None
    if target_app is not None and getattr(target_app, "TransientObjects", None) is not None:
        face_collection = build_face_collection(target_app, com_faces)

    ui_failures: list[str] = []
    if select_in_ui:
        sel_set = getattr(doc, "SelectSet", None)
        if sel_set is not None:
            if clear_first:
                try:
                    sel_set.Clear()
                except Exception:
                    pass
            for item in selected:
                face_obj = item.get("face")
                if face_obj is None:
                    continue
                try:
                    sel_set.Select(face_obj)
                except Exception as exc:
                    ui_failures.append(f"Face {item.get('entity_id')}: Select failed ({exc})")
        else:
            ui_failures.append("Document does not expose SelectSet for UI selection.")

    return {
        "status": "ok",
        "selected_count": len(selected),
        "inspected_count": len(descriptors),
        "selected": [_strip_com_handles(item) for item in selected],
        "rejected_count": len(rejected),
        "rejected_sample": rejected[:20],
        "face_collection": face_collection,
        "diagnostic": f"Matched {len(selected)} of {len(descriptors)} faces.",
        "errors": errors + ui_failures,
    }


def preview_select_faces(
    doc: Any,
    face_spec: Mapping[str, Any] | None = None,
    *,
    body_index: int | None = None,
) -> dict[str, Any]:
    """Read-only JSON-serializable face selection preview (no UI/document mutation)."""
    result = select_faces(
        doc,
        face_spec=face_spec,
        app=None,
        body_index=body_index,
        select_in_ui=False,
    )
    result.pop("face_collection", None)
    result["ok"] = result["status"] == "ok"
    return result


__all__ = [
    "build_edge_collection",
    "build_face_collection",
    "build_object_collection",
    "describe_convexity",
    "describe_edge",
    "filter_edges",
    "filter_edges_compound",
    "filter_faces",
    "iter_model_edges",
    "iter_model_faces",
    "preview_select_edges",
    "preview_select_faces",
    "select_edges",
    "select_faces",
]
