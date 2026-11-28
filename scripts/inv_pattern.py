"""Autodesk Inventor Rectangular Pattern, Circular Pattern, and Mirror feature engine.

1-to-1 enterprise port of ``sw_pattern.py`` (+ mirror parity from ``sw_part.py``)
adapted to Autodesk Inventor (2021-2027, Major 25-31):
- Uses ``TransientObjects.CreateObjectCollection()`` to assemble parent
  ``PartFeature`` objects (or ``SurfaceBody`` objects for body patterns/mirrors).
- Uses TypeLib-verified ``CreateDefinition`` + ``AddByDefinition`` across:
  * ``RectangularPatternFeatures`` (1D or 2D linear arrays along Origin/named
    WorkAxes, 3D direction vectors resolved via Origin axes or linear B-Rep edges
    from ``inv_edge_select``, or explicit COM entities).
  * ``CircularPatternFeatures`` (polar arrays around Origin/named WorkAxes,
    cylindrical/circular B-Rep edges/faces, with ``deg -> rad`` conversion and
    fitted vs. incremental spacing).
  * ``MirrorFeatures`` (mirror features or solid bodies across Origin/named
    WorkPlanes or planar B-Rep faces resolved via ``inv_edge_select``).
- Every mutation executes inside ``inventor_transaction(app, doc, name)``,
  runs mandatory ``doc.Update2(True)``, and returns structured health &
  solid-body verification aligned with ``scripts/core/verification.py``.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        deg_to_rad,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
    )
    from inv_edge_select import (
        build_object_collection,
        iter_model_edges,
        select_edges,
        select_faces,
    )
    from inv_enums import (
        PatternComputeTypeEnum,
        PatternPositioningMethodEnum,
        PatternSpacingTypeEnum,
    )
    from inv_part import (
        _require_finite,
        _require_positive,
        _set_feature_name,
        find_feature_by_name,
        resolve_sketch_plane,
        update_and_verify_part,
    )
    from inv_session import get_active_part_document, resolve_work_axis
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        deg_to_rad,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
    )
    from .inv_edge_select import (  # type: ignore[no-redef]
        build_object_collection,
        iter_model_edges,
        select_edges,
        select_faces,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        PatternComputeTypeEnum,
        PatternPositioningMethodEnum,
        PatternSpacingTypeEnum,
    )
    from .inv_part import (  # type: ignore[no-redef]
        _require_finite,
        _require_positive,
        _set_feature_name,
        find_feature_by_name,
        resolve_sketch_plane,
        update_and_verify_part,
    )
    from .inv_session import get_active_part_document, resolve_work_axis  # type: ignore[no-redef]


_COMPUTE_TYPE_MAP: dict[str, int] = {
    "identical": int(PatternComputeTypeEnum.kIdenticalCompute),
    "adjust": int(PatternComputeTypeEnum.kAdjustToModelCompute),
    "adjust_to_model": int(PatternComputeTypeEnum.kAdjustToModelCompute),
    "optimized": int(PatternComputeTypeEnum.kOptimizedCompute),
}

_SPACING_TYPE_MAP: dict[str, int] = {
    "default": int(PatternSpacingTypeEnum.kDefault),
    "incremental": int(PatternSpacingTypeEnum.kDefault),
    "fitted": int(PatternSpacingTypeEnum.kFitted),
    "fit": int(PatternSpacingTypeEnum.kFitted),
    "fit_to_path": int(PatternSpacingTypeEnum.kFitToPathLength),
}

_AXIS_UNIT_MAP: dict[str, tuple[float, float, float]] = {
    "X": (1.0, 0.0, 0.0),
    "Y": (0.0, 1.0, 0.0),
    "Z": (0.0, 0.0, 1.0),
}


# ---------------------------------------------------------------------------
# Internal Resolution & Validation Helpers
# ---------------------------------------------------------------------------


def _resolve_compute_type(compute_type: str | int) -> tuple[str, int]:
    if isinstance(compute_type, int) and not isinstance(compute_type, bool):
        for label, code in _COMPUTE_TYPE_MAP.items():
            if code == compute_type:
                return label, code
        raise ValueError(f"Unsupported PatternComputeTypeEnum value: {compute_type}")
    key = str(compute_type or "identical").strip().lower()
    if key not in _COMPUTE_TYPE_MAP:
        raise ValueError(
            f"Unsupported compute_type '{compute_type}'. Expected one of: identical, adjust, optimized."
        )
    return key, _COMPUTE_TYPE_MAP[key]


def _resolve_spacing_type(spacing_type: str | int) -> tuple[str, int]:
    if isinstance(spacing_type, int) and not isinstance(spacing_type, bool):
        for label, code in _SPACING_TYPE_MAP.items():
            if code == spacing_type:
                return label, code
        raise ValueError(f"Unsupported PatternSpacingTypeEnum value: {spacing_type}")
    key = str(spacing_type or "default").strip().lower()
    if key not in _SPACING_TYPE_MAP:
        raise ValueError(
            f"Unsupported spacing_type '{spacing_type}'. Expected one of: default, fitted, fit_to_path."
        )
    return key, _SPACING_TYPE_MAP[key]


def _normalize_unit_vector(vector: Sequence[float]) -> tuple[float, float, float]:
    vals = [float(v) for v in vector]
    if len(vals) != 3 or not all(math.isfinite(v) for v in vals):
        raise ValueError("Pattern direction vector must contain 3 finite numbers.")
    mag = math.sqrt(vals[0] ** 2 + vals[1] ** 2 + vals[2] ** 2)
    if mag < 1e-12:
        raise ValueError("Pattern direction vector must be non-zero.")
    return (vals[0] / mag, vals[1] / mag, vals[2] / mag)


def _assemble_parent_collection(
    app: Any,
    comp_def: Any,
    feature_names: str | Sequence[str] | None,
    *,
    pattern_bodies: bool = False,
    body_indices: Sequence[int] | None = None,
) -> tuple[Any, list[str], bool]:
    """Build an Inventor ObjectCollection of named PartFeatures or SurfaceBodies."""
    if pattern_bodies:
        bodies_col = getattr(comp_def, "SurfaceBodies", None)
        if bodies_col is None:
            raise RuntimeError("PartComponentDefinition does not expose SurfaceBodies.")
        selected_bodies: list[Any] = []
        labels: list[str] = []
        allowed = set(int(i) for i in body_indices) if body_indices is not None else None
        for idx, body in iter_com_collection(bodies_col):
            if allowed is not None and idx not in allowed:
                continue
            selected_bodies.append(body)
            labels.append(str(getattr(body, "Name", f"Solid{idx}") or f"Solid{idx}"))
        if not selected_bodies:
            raise ValueError("No solid bodies available to pattern/mirror.")
        return build_object_collection(app, selected_bodies), labels, True

    if feature_names is None:
        raise ValueError("Specify feature_names (or set pattern_bodies=True to pattern/mirror solid bodies).")

    if isinstance(feature_names, str):
        names_list = [feature_names]
    else:
        names_list = [str(n) for n in feature_names]
    if not names_list:
        raise ValueError("feature_names must contain at least one feature name.")

    features = [find_feature_by_name(comp_def, name) for name in names_list]
    actual_labels = [str(getattr(feat, "Name", n) or n) for feat, n in zip(features, names_list)]
    return build_object_collection(app, features), actual_labels, False


def _resolve_linear_direction(
    doc: Any,
    comp_def: Any,
    direction: Any,
    natural_direction: bool = True,
) -> tuple[Any, bool, str]:
    """Resolve a linear pattern direction entity + natural-direction boolean.

    Supports:
    - Origin/signed axis strings: ``'X'``, ``'-X'``, ``'Y'``, ``'-Y'``, ``'Z'``, ``'-Z'``
    - Named WorkAxis strings or 1-based WorkAxis integer indices
    - 3-element direction vectors ``(dx, dy, dz)`` (resolved to Origin WorkAxis if cardinal,
      otherwise matched against parallel linear B-Rep edges via ``inv_edge_select``)
    - Live COM WorkAxis or Edge objects.
    """
    if direction is None:
        raise ValueError("Linear pattern direction cannot be None.")

    if isinstance(direction, str):
        raw = direction.strip()
        if not raw:
            raise ValueError("Linear pattern direction string cannot be empty.")
        sign_flip = raw.startswith("-")
        cleaned = raw.lstrip("+-").strip()
        wa = resolve_work_axis(comp_def, cleaned)
        effective_natural = (not bool(natural_direction)) if sign_flip else bool(natural_direction)
        label = f"{'-' if sign_flip else ''}{getattr(wa, 'Name', cleaned)}"
        return wa, effective_natural, label

    if isinstance(direction, int) and not isinstance(direction, bool):
        wa = resolve_work_axis(comp_def, direction)
        return wa, bool(natural_direction), str(getattr(wa, "Name", f"WorkAxis({direction})"))

    if isinstance(direction, (list, tuple)):
        unit = _normalize_unit_vector(direction)
        # Prefer exact Origin WorkAxis when aligned with X/Y/Z
        for axis_name, axis_vec in _AXIS_UNIT_MAP.items():
            dot = sum(a * b for a, b in zip(unit, axis_vec))
            if abs(dot) >= 1.0 - 1e-6:
                wa = resolve_work_axis(comp_def, axis_name)
                effective_natural = (not bool(natural_direction)) if dot < 0 else bool(natural_direction)
                return wa, effective_natural, f"{'-' if dot < 0 else '+'}{axis_name}"

        # Non-cardinal direction vector: match longest deterministic parallel linear B-Rep edge
        descriptors, _errors = iter_model_edges(doc)
        candidates: list[tuple[dict[str, Any], float]] = []
        for item in descriptors:
            edge_dir = item.get("direction")
            if item.get("is_line") is not True or edge_dir is None:
                continue
            dot = sum(a * b for a, b in zip(unit, edge_dir))
            if abs(dot) >= 1.0 - 1e-6:
                candidates.append((item, dot))
        if not candidates:
            raise ValueError(
                f"No linear B-Rep edge or Origin WorkAxis matches pattern direction vector {unit}."
            )
        candidates.sort(key=lambda pair: (-(pair[0].get("length_mm") or 0.0), pair[0].get("index", 0)))
        best_item, best_dot = candidates[0]
        effective_natural = (not bool(natural_direction)) if best_dot < 0 else bool(natural_direction)
        return best_item["edge"], effective_natural, f"Edge({best_item.get('entity_id', best_item.get('index'))})"

    # Live COM entity (WorkAxis / Edge)
    return direction, bool(natural_direction), str(getattr(direction, "Name", "DirectionEntity") or "DirectionEntity")


def _resolve_circular_axis(
    doc: Any,
    comp_def: Any,
    axis: Any,
    *,
    axis_edge_spec: Mapping[str, Any] | None = None,
    axis_face_spec: Mapping[str, Any] | None = None,
    app: Any = None,
) -> tuple[Any, str]:
    """Resolve a circular pattern rotation axis from WorkAxis, cylindrical face, circular edge, or COM object."""
    if axis_edge_spec is not None:
        sel = select_edges(doc, axis_edge_spec, app=app)
        if sel["selected_count"] != 1 or sel.get("edge_collection") is None:
            raise ValueError(
                f"axis_edge_spec must match exactly 1 circular/linear edge; matched {sel['selected_count']}."
            )
        return get_com_item(sel["edge_collection"], 1), f"Edge({sel['selected'][0].get('entity_id', 'E1')})"

    if axis_face_spec is not None:
        spec = dict(axis_face_spec)
        spec.setdefault("surface_type", "cylinder")
        sel = select_faces(doc, spec, app=app)
        if sel["selected_count"] != 1 or sel.get("face_collection") is None:
            raise ValueError(
                f"axis_face_spec must match exactly 1 cylindrical face; matched {sel['selected_count']}."
            )
        return get_com_item(sel["face_collection"], 1), f"Face({sel['selected'][0].get('entity_id', 'F1')})"

    if isinstance(axis, (str, int)) and not isinstance(axis, bool):
        wa = resolve_work_axis(comp_def, axis)
        return wa, str(getattr(wa, "Name", str(axis)) or str(axis))

    if axis is None:
        raise ValueError("Circular pattern requires axis (WorkAxis name, axis_edge_spec, or axis_face_spec).")

    return axis, str(getattr(axis, "Name", "AxisEntity") or "AxisEntity")


# ---------------------------------------------------------------------------
# Public Pattern & Mirror Feature APIs
# ---------------------------------------------------------------------------


def rectangular_pattern(
    app: Any,
    doc: Any,
    feature_names: str | Sequence[str] | None,
    *,
    direction: Any = "X",
    spacing_mm: float = 10.0,
    count: int = 2,
    natural_direction: bool = True,
    spacing_type: str = "default",
    midplane_x: bool = False,
    second_direction: Any = None,
    second_spacing_mm: float | None = None,
    second_count: int = 1,
    second_natural_direction: bool = True,
    second_spacing_type: str = "default",
    midplane_y: bool = False,
    compute_type: str = "identical",
    pattern_bodies: bool = False,
    body_indices: Sequence[int] | None = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a 1D or 2D RectangularPatternFeature on features or solid bodies."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)

    x_count = int(count)
    y_count = int(second_count)
    if x_count < 2:
        raise ValueError(f"Rectangular pattern count must be >= 2; got {x_count}")
    if y_count < 1:
        raise ValueError(f"Rectangular pattern second_count must be >= 1; got {y_count}")
    x_spacing = _require_positive("spacing_mm", spacing_mm)

    has_second = y_count > 1
    y_spacing: float | None = None
    if has_second:
        if second_direction is None:
            raise ValueError("second_direction is required when second_count > 1.")
        y_spacing = _require_positive("second_spacing_mm", second_spacing_mm)

    x_sp_label, x_sp_code = _resolve_spacing_type(spacing_type)
    y_sp_label, y_sp_code = _resolve_spacing_type(second_spacing_type)
    comp_label, comp_code = _resolve_compute_type(compute_type)

    parent_col, parent_labels, is_body = _assemble_parent_collection(
        app, comp_def, feature_names, pattern_bodies=pattern_bodies, body_indices=body_indices
    )
    x_entity, x_nat, x_label = _resolve_linear_direction(
        part_doc, comp_def, direction, natural_direction=natural_direction
    )
    y_entity = None
    y_nat = True
    y_label: str | None = None
    if has_second:
        y_entity, y_nat, y_label = _resolve_linear_direction(
            part_doc, comp_def, second_direction, natural_direction=second_natural_direction
        )

    rect_feats = comp_def.Features.RectangularPatternFeatures
    txn_name = f"Rectangular Pattern ({x_count}x{y_count})"

    with inventor_transaction(app, part_doc, txn_name):
        create_def = getattr(rect_feats, "CreateDefinition", None)
        if callable(create_def):
            defn = create_def(
                parent_col,
                x_entity,
                bool(x_nat),
                x_count,
                mm_to_cm(x_spacing),
                x_sp_code,
            )
            defn.ComputeType = comp_code
            if is_body:
                defn.PatternOfBody = True
            if midplane_x:
                defn.XDirectionMidPlanePattern = True
            if has_second:
                assert y_spacing is not None
                defn.YDirectionEntity = y_entity
                defn.NaturalYDirection = bool(y_nat)
                defn.YCount = y_count
                defn.YSpacing = mm_to_cm(y_spacing)
                defn.YDirectionSpacingType = y_sp_code
                if midplane_y:
                    defn.YDirectionMidPlanePattern = True
            feature = rect_feats.AddByDefinition(defn)
        else:
            feature = rect_feats.Add(
                parent_col,
                x_entity,
                bool(x_nat),
                x_count,
                mm_to_cm(x_spacing),
                x_sp_code,
            )
        if feature is None:
            raise RuntimeError("Autodesk Inventor RectangularPatternFeatures returned None.")
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": True,
            "feature_name": actual_name,
            "pattern_type": "rectangular",
            "parents": parent_labels,
            "pattern_bodies": is_body,
            "direction_1": x_label,
            "natural_direction_1": x_nat,
            "count_1": x_count,
            "spacing_1_mm": x_spacing,
            "spacing_type_1": x_sp_label,
            "direction_2": y_label,
            "natural_direction_2": y_nat if has_second else None,
            "count_2": y_count,
            "spacing_2_mm": y_spacing,
            "spacing_type_2": y_sp_label if has_second else None,
            "total_instances": x_count * y_count,
            "compute_type": comp_label,
        }
    )
    return feature, verification


def linear_pattern(
    app: Any,
    doc: Any,
    feature_name: str | Sequence[str],
    first: Any,
    spacing_mm: float,
    count: int,
    second: Any = None,
    second_spacing_mm: float | None = None,
    second_count: int = 1,
    **kwargs: Any,
) -> tuple[Any, dict[str, Any]]:
    """Parity wrapper matching ``sw_pattern.linear_pattern`` (lengths strictly in mm)."""
    return rectangular_pattern(
        app,
        doc,
        feature_name,
        direction=first,
        spacing_mm=spacing_mm,
        count=count,
        second_direction=second,
        second_spacing_mm=second_spacing_mm,
        second_count=second_count,
        **kwargs,
    )


def circular_pattern(
    app: Any,
    doc: Any,
    feature_names: str | Sequence[str] | None,
    axis: Any = "Z",
    *,
    count: int = 4,
    angle_deg: float = 360.0,
    equal_spacing: bool = True,
    natural_direction: bool = True,
    midplane: bool = False,
    compute_type: str = "identical",
    pattern_bodies: bool = False,
    body_indices: Sequence[int] | None = None,
    axis_edge_spec: Mapping[str, Any] | None = None,
    axis_face_spec: Mapping[str, Any] | None = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a CircularPatternFeature around a WorkAxis or cylindrical/circular B-Rep entity."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)

    inst_count = int(count)
    if inst_count < 2:
        raise ValueError(f"Circular pattern count must be >= 2; got {inst_count}")
    angle_val = _require_positive("angle_deg", angle_deg)
    if angle_val > 360.0 + 1e-6:
        raise ValueError(f"Circular pattern angle_deg must be within (0, 360]; got {angle_val}")
    comp_label, comp_code = _resolve_compute_type(compute_type)

    parent_col, parent_labels, is_body = _assemble_parent_collection(
        app, comp_def, feature_names, pattern_bodies=pattern_bodies, body_indices=body_indices
    )
    axis_entity, axis_label = _resolve_circular_axis(
        part_doc,
        comp_def,
        axis,
        axis_edge_spec=axis_edge_spec,
        axis_face_spec=axis_face_spec,
        app=app,
    )

    circ_feats = comp_def.Features.CircularPatternFeatures
    angle_rad = deg_to_rad(angle_val)
    fit_within = bool(equal_spacing)

    with inventor_transaction(app, part_doc, f"Circular Pattern ({inst_count}x, {angle_val} deg)"):
        create_def = getattr(circ_feats, "CreateDefinition", None)
        if callable(create_def):
            defn = create_def(
                parent_col,
                axis_entity,
                bool(natural_direction),
                inst_count,
                angle_rad,
                fit_within,
            )
            defn.ComputeType = comp_code
            try:
                defn.PositioningMethod = (
                    int(PatternPositioningMethodEnum.kFittedPositioningMethod)
                    if fit_within
                    else int(PatternPositioningMethodEnum.kIncrementalPositioningMethod)
                )
            except Exception:
                pass
            if is_body:
                defn.PatternOfBody = True
            if midplane:
                defn.MidPlanePattern = True
            feature = circ_feats.AddByDefinition(defn)
        else:
            feature = circ_feats.Add(
                parent_col,
                axis_entity,
                bool(natural_direction),
                inst_count,
                angle_rad,
                fit_within,
                comp_code,
            )
        if feature is None:
            raise RuntimeError("Autodesk Inventor CircularPatternFeatures returned None.")
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": True,
            "feature_name": actual_name,
            "pattern_type": "circular",
            "parents": parent_labels,
            "pattern_bodies": is_body,
            "axis": axis_label,
            "natural_direction": bool(natural_direction),
            "count": inst_count,
            "angle_deg": angle_val,
            "equal_spacing": fit_within,
            "compute_type": comp_label,
        }
    )
    return feature, verification


def mirror_feature(
    app: Any,
    doc: Any,
    feature_names: str | Sequence[str] | None,
    mirror_plane: Any = "YZ",
    *,
    face_spec: Mapping[str, Any] | None = None,
    mirror_bodies: bool = False,
    body_indices: Sequence[int] | None = None,
    remove_original: bool = False,
    compute_type: str = "identical",
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Mirror named feature(s) or solid body/bodies across a WorkPlane or planar B-Rep face."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    comp_label, comp_code = _resolve_compute_type(compute_type)

    parent_col, parent_labels, is_body = _assemble_parent_collection(
        app, comp_def, feature_names, pattern_bodies=mirror_bodies, body_indices=body_indices
    )
    plane_entity, plane_label = resolve_sketch_plane(
        comp_def, mirror_plane, face_spec=face_spec, doc=part_doc, app=app
    )

    mirror_feats = comp_def.Features.MirrorFeatures
    with inventor_transaction(app, part_doc, f"Mirror ({plane_label})"):
        create_def = getattr(mirror_feats, "CreateDefinition", None)
        if callable(create_def):
            defn = create_def(parent_col, plane_entity, comp_code)
            if is_body:
                defn.MirrorOfBody = True
            if remove_original:
                defn.RemoveOriginal = True
            feature = mirror_feats.AddByDefinition(defn)
        else:
            feature = mirror_feats.Add(
                parent_col,
                plane_entity,
                bool(remove_original),
                comp_code,
            )
        if feature is None:
            raise RuntimeError("Autodesk Inventor MirrorFeatures returned None.")
        actual_name = _set_feature_name(feature, feature_name)

    verification = update_and_verify_part(part_doc, feature)
    verification.update(
        {
            "feature_created": True,
            "feature_name": actual_name,
            "parents": parent_labels,
            "mirror_bodies": is_body,
            "mirror_plane": plane_label,
            "remove_original": bool(remove_original),
            "compute_type": comp_label,
        }
    )
    return feature, verification


__all__ = [
    "circular_pattern",
    "linear_pattern",
    "mirror_feature",
    "rectangular_pattern",
]
