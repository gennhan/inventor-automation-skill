"""Autodesk Inventor standard ISO Metric hole, tapped hole, and straight slot engine.

1-to-1 enterprise port of ``sw_hole_features.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31) with Vietnam TCVN / ISO 261 defaults:
- Native ``HoleFeatures`` + ``SketchHolePlacementDefinition`` supporting single
  or batch hole center points (``mm`` -> ``cm``) on standard Origin planes,
  named WorkPlanes, or resolved planar B-Rep faces:
  * Drilled holes (``through_all`` and ``blind`` with flat or angled drill tip).
  * Counterbore (``CBore``) holes (``through_all`` or ``blind``).
  * Countersink (``CSink``) holes (default ``90 deg`` per ISO/TCVN, ``through_all`` or ``blind``).
  * Spotface holes (``through_all`` or ``blind``).
  * ISO Metric tapped holes via ``HoleFeatures.CreateTapInfo(...)``
    (default ``"ISO Metric profile"``, right-handed, class ``"6H"``, ``M3``-``M30``
    coarse & fine pitch table, full-depth or explicit thread depth, optional CBore/CSink).
- Deterministic straight ``add_slot(...)`` / ``create_semicircular_slot(...)``:
  uses ``PlanarSketch (2 parallel lines + 2 tangent 180-deg arcs) + ExtrudeFeatures``
  on Inventor 2021-2026 (``Major < 31``), with capability-gated notice via
  ``inv_capability_probe`` when ``Major >= 31``.
- All mutations run inside ``inventor_transaction(app, doc, name)``, execute
  ``doc.Update2(True)``, and return structured verification evidence in MMGS.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

try:
    from inv_capability_probe import recommended_slot_strategy
    from inv_connect import (
        deg_to_rad,
        inventor_transaction,
        mm_to_cm,
    )
    from inv_edge_select import build_object_collection
    from inv_enums import (
        HealthStatusEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
    )
    from inv_part import (
        _require_finite,
        _require_positive,
        _resolve_direction,
        _set_feature_name,
        constrain_hole_center_points,
        extrude_profile,
        sketch,
        sketch_point,
        sketch_slot,
        update_and_verify_part,
    )
    from inv_session import get_active_part_document
except ImportError:
    from .inv_capability_probe import recommended_slot_strategy  # type: ignore[no-redef]
    from .inv_connect import (  # type: ignore[no-redef]
        deg_to_rad,
        inventor_transaction,
        mm_to_cm,
    )
    from .inv_edge_select import build_object_collection  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        HealthStatusEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
    )
    from .inv_part import (  # type: ignore[no-redef]
        _require_finite,
        _require_positive,
        _resolve_direction,
        _set_feature_name,
        constrain_hole_center_points,
        extrude_profile,
        sketch,
        sketch_point,
        sketch_slot,
        update_and_verify_part,
    )
    from .inv_session import get_active_part_document  # type: ignore[no-redef]


DEFAULT_ISO_THREAD_TYPE = "ISO Metric profile"
DEFAULT_ISO_THREAD_CLASS = "6H"
DEFAULT_DRILL_TIP_ANGLE_DEG = 118.0
DEFAULT_COUNTERSINK_ANGLE_DEG = 90.0

# ISO 261 / TCVN standard Metric coarse pitches and tap-drill diameters (mm) for M3..M30.
ISO_METRIC_COARSE_TABLE: dict[str, dict[str, float | str]] = {
    "M3": {"designation": "M3x0.5", "nominal_mm": 3.0, "pitch_mm": 0.5, "tap_drill_mm": 2.5},
    "M4": {"designation": "M4x0.7", "nominal_mm": 4.0, "pitch_mm": 0.7, "tap_drill_mm": 3.3},
    "M5": {"designation": "M5x0.8", "nominal_mm": 5.0, "pitch_mm": 0.8, "tap_drill_mm": 4.2},
    "M6": {"designation": "M6x1", "nominal_mm": 6.0, "pitch_mm": 1.0, "tap_drill_mm": 5.0},
    "M8": {"designation": "M8x1.25", "nominal_mm": 8.0, "pitch_mm": 1.25, "tap_drill_mm": 6.8},
    "M10": {"designation": "M10x1.5", "nominal_mm": 10.0, "pitch_mm": 1.5, "tap_drill_mm": 8.5},
    "M12": {"designation": "M12x1.75", "nominal_mm": 12.0, "pitch_mm": 1.75, "tap_drill_mm": 10.2},
    "M14": {"designation": "M14x2", "nominal_mm": 14.0, "pitch_mm": 2.0, "tap_drill_mm": 12.0},
    "M16": {"designation": "M16x2", "nominal_mm": 16.0, "pitch_mm": 2.0, "tap_drill_mm": 14.0},
    "M18": {"designation": "M18x2.5", "nominal_mm": 18.0, "pitch_mm": 2.5, "tap_drill_mm": 15.5},
    "M20": {"designation": "M20x2.5", "nominal_mm": 20.0, "pitch_mm": 2.5, "tap_drill_mm": 17.5},
    "M22": {"designation": "M22x2.5", "nominal_mm": 22.0, "pitch_mm": 2.5, "tap_drill_mm": 19.5},
    "M24": {"designation": "M24x3", "nominal_mm": 24.0, "pitch_mm": 3.0, "tap_drill_mm": 21.0},
    "M27": {"designation": "M27x3", "nominal_mm": 27.0, "pitch_mm": 3.0, "tap_drill_mm": 24.0},
    "M30": {"designation": "M30x3.5", "nominal_mm": 30.0, "pitch_mm": 3.5, "tap_drill_mm": 26.5},
}

# Common ISO 261 / TCVN Metric fine pitches (mm) for M6..M30.
ISO_METRIC_FINE_TABLE: dict[str, dict[str, float | str]] = {
    "M6x0.75": {"designation": "M6x0.75", "nominal_mm": 6.0, "pitch_mm": 0.75, "tap_drill_mm": 5.25},
    "M8x1": {"designation": "M8x1", "nominal_mm": 8.0, "pitch_mm": 1.0, "tap_drill_mm": 7.0},
    "M10x1.25": {"designation": "M10x1.25", "nominal_mm": 10.0, "pitch_mm": 1.25, "tap_drill_mm": 8.8},
    "M10x1": {"designation": "M10x1", "nominal_mm": 10.0, "pitch_mm": 1.0, "tap_drill_mm": 9.0},
    "M12x1.5": {"designation": "M12x1.5", "nominal_mm": 12.0, "pitch_mm": 1.5, "tap_drill_mm": 10.5},
    "M12x1.25": {"designation": "M12x1.25", "nominal_mm": 12.0, "pitch_mm": 1.25, "tap_drill_mm": 10.8},
    "M14x1.5": {"designation": "M14x1.5", "nominal_mm": 14.0, "pitch_mm": 1.5, "tap_drill_mm": 12.5},
    "M16x1.5": {"designation": "M16x1.5", "nominal_mm": 16.0, "pitch_mm": 1.5, "tap_drill_mm": 14.5},
    "M18x1.5": {"designation": "M18x1.5", "nominal_mm": 18.0, "pitch_mm": 1.5, "tap_drill_mm": 16.5},
    "M20x1.5": {"designation": "M20x1.5", "nominal_mm": 20.0, "pitch_mm": 1.5, "tap_drill_mm": 18.5},
    "M22x1.5": {"designation": "M22x1.5", "nominal_mm": 22.0, "pitch_mm": 1.5, "tap_drill_mm": 20.5},
    "M24x2": {"designation": "M24x2", "nominal_mm": 24.0, "pitch_mm": 2.0, "tap_drill_mm": 22.0},
    "M27x2": {"designation": "M27x2", "nominal_mm": 27.0, "pitch_mm": 2.0, "tap_drill_mm": 25.0},
    "M30x2": {"designation": "M30x2", "nominal_mm": 30.0, "pitch_mm": 2.0, "tap_drill_mm": 28.0},
}

_ISO_DESIGNATION_RE = re.compile(r"^[Mm]\s*(\d+(?:\.\d+)?)\s*(?:[xX]\s*(\d+(?:\.\d+)?))?$")


class HoleFeatureCreationError(RuntimeError):
    """Structured error raised when Inventor HoleFeatures or slot creation fails."""

    code = "INV_HOLE_NOT_CREATED"
    stage = "hole_feature"

    def __init__(self, feature_name: str, diagnostics: dict[str, Any]) -> None:
        self.diagnostics = diagnostics
        super().__init__(
            f"Autodesk Inventor failed to create hole/slot feature '{feature_name}'; "
            f"diagnostics={json.dumps(diagnostics, ensure_ascii=False)}"
        )


@dataclass(frozen=True)
class HoleFeatureEvidence:
    """Structured creation evidence for Inventor holes (strictly MMGS mm / deg)."""

    feature_kind: str
    centers_mm: tuple[tuple[float, float], ...]
    diameter_mm: float | None
    depth_mm: float | None
    through: bool
    plane: str
    direction: str
    feature_names: tuple[str, ...]
    sketch_name: str
    counterbore_diameter_mm: float | None = None
    counterbore_depth_mm: float | None = None
    countersink_diameter_mm: float | None = None
    countersink_angle_deg: float | None = None
    spotface_diameter_mm: float | None = None
    spotface_depth_mm: float | None = None
    flat_bottom: bool | None = None
    bottom_tip_angle_deg: float | None = None
    tapped: bool = False
    thread_type: str | None = None
    thread_designation: str | None = None
    thread_class: str | None = None
    right_handed: bool | None = None
    full_tap_depth: bool | None = None
    thread_depth_mm: float | None = None
    tap_drill_mm: float | None = None
    direction_auto_flipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize to plain JSON-compatible dictionary."""
        data = asdict(self)
        data["centers_mm"] = [list(pt) for pt in self.centers_mm]
        data["center_mm"] = list(self.centers_mm[0]) if self.centers_mm else None
        data["hole_count"] = len(self.centers_mm)
        data["feature_names"] = list(self.feature_names)
        return data


# ---------------------------------------------------------------------------
# Validation & Normalization Helpers
# ---------------------------------------------------------------------------


def _normalize_centers_mm(
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
) -> tuple[tuple[float, float], ...]:
    """Normalize either a single ``(x, y)`` pair or a list of ``[(x1, y1), ...]`` in mm."""
    if not isinstance(centers_mm, Sequence) or isinstance(centers_mm, (str, bytes)) or len(centers_mm) == 0:
        raise ValueError("centers_mm must be a (x_mm, y_mm) pair or a non-empty list of (x_mm, y_mm) pairs.")

    first = centers_mm[0]
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        if len(centers_mm) != 2:
            raise ValueError("Single center coordinate must contain exactly 2 numbers (x_mm, y_mm).")
        x = _require_finite("center_x_mm", centers_mm[0])
        y = _require_finite("center_y_mm", centers_mm[1])
        return ((round(x, 6), round(y, 6)),)

    normalized: list[tuple[float, float]] = []
    for idx, pt in enumerate(centers_mm):
        if not isinstance(pt, Sequence) or isinstance(pt, (str, bytes)) or len(pt) != 2:
            raise ValueError(f"Center entry at index {idx} must be a (x_mm, y_mm) pair; got {pt!r}")
        x = _require_finite(f"centers_mm[{idx}][0]", pt[0])
        y = _require_finite(f"centers_mm[{idx}][1]", pt[1])
        normalized.append((round(x, 6), round(y, 6)))
    return tuple(normalized)


def _format_num(val: float) -> str:
    return f"{val:g}"


def normalize_iso_metric_designation(
    thread_size: str,
    *,
    pitch_mm: float | None = None,
) -> dict[str, Any]:
    """Normalize an ISO Metric thread specification (e.g. ``'M8'`` -> ``'M8x1.25'``).

    Returns designation, nominal diameter (mm), pitch (mm), and recommended tap drill (mm).
    """
    raw = str(thread_size or "").strip()
    if not raw:
        raise ValueError("thread_size must be a non-empty ISO Metric size such as 'M6', 'M8x1.25', or 'M10x1'.")

    match = _ISO_DESIGNATION_RE.match(raw)
    if not match:
        raise ValueError(
            f"Invalid ISO Metric thread size '{raw}'. Expected format like 'M6', 'M8x1.25', or 'M12x1.5'."
        )

    nominal = float(match.group(1))
    parsed_pitch = float(match.group(2)) if match.group(2) is not None else None

    if nominal <= 0.0 or nominal > 200.0:
        raise ValueError(f"ISO Metric nominal diameter must be within (0, 200] mm; got {nominal}")

    if pitch_mm is not None:
        explicit_pitch = _require_positive("pitch_mm", pitch_mm)
        if parsed_pitch is not None and abs(parsed_pitch - explicit_pitch) > 1e-6:
            raise ValueError(
                f"Conflicting pitches: thread_size '{raw}' specifies {parsed_pitch} mm but pitch_mm={explicit_pitch} mm."
            )
        parsed_pitch = explicit_pitch

    base_key = f"M{_format_num(nominal)}"
    if parsed_pitch is None:
        if base_key not in ISO_METRIC_COARSE_TABLE:
            supported = ", ".join(ISO_METRIC_COARSE_TABLE.keys())
            raise ValueError(
                f"Unknown coarse pitch for '{raw}'. Specify explicit pitch (e.g. '{base_key}x1.5') "
                f"or use a standard ISO 261 coarse size: {supported}."
            )
        entry = ISO_METRIC_COARSE_TABLE[base_key]
        return {
            "designation": str(entry["designation"]),
            "nominal_mm": float(entry["nominal_mm"]),
            "pitch_mm": float(entry["pitch_mm"]),
            "tap_drill_mm": float(entry["tap_drill_mm"]),
            "series": "coarse",
        }

    designation = f"M{_format_num(nominal)}x{_format_num(parsed_pitch)}"
    if designation in ISO_METRIC_FINE_TABLE:
        entry = ISO_METRIC_FINE_TABLE[designation]
        return {
            "designation": str(entry["designation"]),
            "nominal_mm": float(entry["nominal_mm"]),
            "pitch_mm": float(entry["pitch_mm"]),
            "tap_drill_mm": float(entry["tap_drill_mm"]),
            "series": "fine",
        }
    if base_key in ISO_METRIC_COARSE_TABLE and str(ISO_METRIC_COARSE_TABLE[base_key]["designation"]) == designation:
        entry = ISO_METRIC_COARSE_TABLE[base_key]
        return {
            "designation": str(entry["designation"]),
            "nominal_mm": float(entry["nominal_mm"]),
            "pitch_mm": float(entry["pitch_mm"]),
            "tap_drill_mm": float(entry["tap_drill_mm"]),
            "series": "coarse",
        }

    # Custom/non-table metric pitch: compute approximate ISO tap drill (nominal - pitch)
    if parsed_pitch >= nominal:
        raise ValueError(f"Thread pitch ({parsed_pitch} mm) must be strictly less than nominal diameter ({nominal} mm).")
    return {
        "designation": designation,
        "nominal_mm": nominal,
        "pitch_mm": parsed_pitch,
        "tap_drill_mm": round(nominal - parsed_pitch, 3),
        "series": "custom",
    }


def _create_sketch_hole_placement(
    app: Any,
    doc: Any,
    comp_def: Any,
    centers_mm: tuple[tuple[float, float], ...],
    *,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    sketch_name: str | None = None,
    add_dimensions: bool = True,
) -> tuple[Any, str, str]:
    """Create a PlanarSketch with constrained hole-center SketchPoints and SketchHolePlacementDefinition."""
    pts: list[Any] = []
    with sketch(
        app,
        doc,
        plane=plane,
        face_spec=face_spec,
        name=sketch_name,
        audit=False,
    ) as sk_ref:
        for x_mm, y_mm in centers_mm:
            pts.append(sketch_point(app, sk_ref, x_mm, y_mm, hole_center=True))
        if add_dimensions and pts:
            try:
                constrain_hole_center_points(app, sk_ref, pts, centers_mm)
            except Exception:
                pass

    point_col = build_object_collection(app, pts)
    placement = comp_def.Features.HoleFeatures.CreateSketchPlacementDefinition(point_col)
    return placement, sk_ref.name, sk_ref.plane_label


def _detect_inventor_major(app: Any) -> int:
    sw_ver = getattr(app, "SoftwareVersion", None)
    raw = getattr(sw_ver, "Major", None) if sw_ver is not None else None
    try:
        return int(raw) if raw is not None else 25
    except (TypeError, ValueError):
        return 25


def _hole_extent_direction(direction: str | int) -> tuple[str, int]:
    label, code = _resolve_direction(direction)
    if code == int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection):
        # HoleFeatures distance/through-all extents expect Positive or Negative direction
        raise ValueError(
            "Hole features require 'positive' or 'negative' extent direction (not 'symmetric')."
        )
    return label, code


def _call_distance_hole(
    method: Callable[..., Any],
    base_args: tuple[Any, ...],
    *,
    flat_bottom: bool,
    bottom_tip_angle_deg: float,
) -> Any:
    """Invoke an Add*ByDistanceExtent method honoring Inventor's optional FlatBottom/TipAngle rules."""
    if flat_bottom:
        return method(*base_args, True)
    tip_deg = _require_positive("bottom_tip_angle_deg", bottom_tip_angle_deg)
    if not (10.0 <= tip_deg < 180.0):
        raise ValueError(f"bottom_tip_angle_deg must be within [10, 180); got {tip_deg}")
    return method(*base_args, False, deg_to_rad(tip_deg))


def _is_workplane_placement(plane: Any, face_spec: Mapping[str, Any] | None) -> bool:
    """Return True when the hole sketch is placed on a WorkPlane (not a B-Rep Face)."""
    if face_spec is not None:
        return False
    raw_type = getattr(plane, "Type", None)
    try:
        if raw_type is not None and int(raw_type) == int(ObjectTypeEnum.kFaceObject):
            return False
    except (TypeError, ValueError):
        pass
    return True


def _is_driver_lost(feature: Any, verification: Mapping[str, Any]) -> bool:
    """Return True when the newly created hole evaluates to HealthStatus == 11780 (driver_lost)."""
    driver_lost_code = int(HealthStatusEnum.kDriverLostHealth)
    raw_health = getattr(feature, "HealthStatus", None)
    if raw_health is not None:
        try:
            if int(raw_health) == driver_lost_code:
                return True
        except (TypeError, ValueError):
            pass
    v_code = verification.get("feature_health_code")
    if v_code is not None:
        try:
            if int(v_code) == driver_lost_code:
                return True
        except (TypeError, ValueError):
            pass
    return str(verification.get("feature_health") or "").strip().lower() == "driver_lost"


def _is_up_to_date(feature: Any, verification: Mapping[str, Any]) -> bool:
    """Return True when the hole evaluates to HealthStatus == kUpToDateHealth (up_to_date)."""
    ok_code = int(HealthStatusEnum.kUpToDateHealth)
    raw_health = getattr(feature, "HealthStatus", None)
    if raw_health is not None:
        try:
            return int(raw_health) == ok_code
        except (TypeError, ValueError):
            pass
    v_code = verification.get("feature_health_code")
    if v_code is not None:
        try:
            return int(v_code) == ok_code
        except (TypeError, ValueError):
            pass
    return str(verification.get("feature_health") or "").strip().lower() == "up_to_date"


def _cleanup_unhealthy_hole(app: Any, part_doc: Any, feature: Any) -> None:
    """Cleanly delete/undo an unhealthy HoleFeature before retrying with flipped extent direction."""
    delete_fn = getattr(feature, "Delete", None)
    if callable(delete_fn):
        def _do_delete() -> None:
            try:
                delete_fn()
            except TypeError:
                delete_fn(False, False, False)

        try:
            if getattr(app, "TransactionManager", None) is not None:
                with inventor_transaction(app, part_doc, "Delete Unhealthy Hole"):
                    _do_delete()
            else:
                _do_delete()
            return
        except Exception:
            pass

    tx_mgr = getattr(app, "TransactionManager", None)
    undo_fn = getattr(tx_mgr, "UndoTransaction", None) if tx_mgr is not None else None
    if callable(undo_fn):
        try:
            undo_fn()
        except Exception:
            pass


def _execute_hole_with_auto_flip(
    app: Any,
    part_doc: Any,
    *,
    plane: Any,
    face_spec: Mapping[str, Any] | None,
    dir_label: str,
    dir_code: int,
    attempt_fn: Callable[[str, int], tuple[Any, str, str, str]],
) -> tuple[Any, dict[str, Any], str, str, str, str, bool]:
    """Create and verify a HoleFeature, retrying ONCE with opposite direction on WorkPlane driver_lost."""
    feature, actual_name, sk_name, plane_label = attempt_fn(dir_label, dir_code)
    verification = update_and_verify_part(part_doc, feature)

    if _is_workplane_placement(plane, face_spec) and _is_driver_lost(feature, verification):
        _cleanup_unhealthy_hole(app, part_doc, feature)
        opp_label = "positive" if dir_label == "negative" else "negative"
        _, opp_code = _hole_extent_direction(opp_label)
        retry_feature, retry_name, retry_sk, retry_plane = attempt_fn(opp_label, opp_code)
        retry_verification = update_and_verify_part(part_doc, retry_feature)
        flipped_ok = _is_up_to_date(retry_feature, retry_verification)
        return (
            retry_feature,
            retry_verification,
            opp_label,
            retry_name,
            retry_sk,
            retry_plane,
            flipped_ok,
        )

    return feature, verification, dir_label, actual_name, sk_name, plane_label, False


# ---------------------------------------------------------------------------
# Standard Hole Creators (Drilled, CBore, CSink, SpotFace, Tapped ISO Metric)
# ---------------------------------------------------------------------------


def create_drilled_hole(
    app: Any,
    doc: Any,
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
    diameter_mm: float,
    *,
    through: bool = True,
    depth_mm: float | None = None,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    feature_name: str | None = None,
    sketch_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native Inventor drilled HoleFeature (single or batch centers, through or blind)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    pts = _normalize_centers_mm(centers_mm)
    dia = _require_positive("diameter_mm", diameter_mm)
    dir_label, dir_code = _hole_extent_direction(direction)

    is_through = bool(through) and depth_mm is None
    if depth_mm is not None:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind drilled hole requires positive depth_mm (or set through=True).")
        depth_val = None

    hole_feats = comp_def.Features.HoleFeatures
    label = feature_name or ("ThroughHole" if is_through else "BlindHole")

    def _create_once(cur_dir_label: str, cur_dir_code: int) -> tuple[Any, str, str, str]:
        with inventor_transaction(app, part_doc, f"Create Drilled Hole ({label})"):
            placement, sk_name, plane_label = _create_sketch_hole_placement(
                app,
                part_doc,
                comp_def,
                pts,
                plane=plane,
                face_spec=face_spec,
                sketch_name=sketch_name,
            )
            try:
                if is_through:
                    feat = hole_feats.AddDrilledByThroughAllExtent(
                        placement, mm_to_cm(dia), cur_dir_code
                    )
                else:
                    assert depth_val is not None
                    feat = _call_distance_hole(
                        hole_feats.AddDrilledByDistanceExtent,
                        (placement, mm_to_cm(dia), mm_to_cm(depth_val), cur_dir_code),
                        flat_bottom=bool(flat_bottom),
                        bottom_tip_angle_deg=bottom_tip_angle_deg,
                    )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    label,
                    {
                        "operation": "HoleFeatures.AddDrilled",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "centers_mm": [list(p) for p in pts],
                        "diameter_mm": dia,
                        "depth_mm": depth_val,
                        "through": is_through,
                        "direction": cur_dir_label,
                        "error": str(exc),
                    },
                ) from exc
            if feat is None:
                raise HoleFeatureCreationError(
                    label,
                    {
                        "operation": "HoleFeatures.AddDrilled",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "centers_mm": [list(p) for p in pts],
                        "diameter_mm": dia,
                        "depth_mm": depth_val,
                        "error": "COM method returned None",
                    },
                )
            act_name = _set_feature_name(feat, feature_name)
        return feat, act_name, sk_name, plane_label

    (
        feature,
        verification,
        eff_dir_label,
        actual_name,
        sk_name,
        plane_label,
        auto_flipped,
    ) = _execute_hole_with_auto_flip(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        dir_label=dir_label,
        dir_code=dir_code,
        attempt_fn=_create_once,
    )
    evidence = HoleFeatureEvidence(
        feature_kind="through" if is_through else "blind",
        centers_mm=pts,
        diameter_mm=dia,
        depth_mm=depth_val,
        through=is_through,
        plane=plane_label,
        direction=eff_dir_label,
        feature_names=(actual_name,),
        sketch_name=sk_name,
        flat_bottom=None if is_through else bool(flat_bottom),
        bottom_tip_angle_deg=None if (is_through or flat_bottom) else float(bottom_tip_angle_deg),
        direction_auto_flipped=auto_flipped,
    )
    verification["feature_created"] = True
    verification["feature_evidence"] = evidence.to_dict()
    return feature, verification


def create_blind_hole(
    app: Any,
    doc: Any,
    center_mm: Sequence[float] | Sequence[Sequence[float]],
    diameter_mm: float,
    depth_mm: float,
    *,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    name: str = "BlindHole",
) -> tuple[Any, dict[str, Any]]:
    """Create a blind drilled hole (1-to-1 parity with ``sw_hole_features.create_blind_hole``)."""
    return create_drilled_hole(
        app,
        doc,
        center_mm,
        diameter_mm,
        through=False,
        depth_mm=depth_mm,
        plane=plane,
        face_spec=face_spec,
        direction=direction,
        flat_bottom=flat_bottom,
        bottom_tip_angle_deg=bottom_tip_angle_deg,
        feature_name=name,
    )


def create_through_hole(
    app: Any,
    doc: Any,
    center_mm: Sequence[float] | Sequence[Sequence[float]],
    diameter_mm: float,
    *,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    name: str = "ThroughHole",
) -> tuple[Any, dict[str, Any]]:
    """Create a through-all drilled hole (1-to-1 parity with ``sw_hole_features.create_through_hole``)."""
    return create_drilled_hole(
        app,
        doc,
        center_mm,
        diameter_mm,
        through=True,
        depth_mm=None,
        plane=plane,
        face_spec=face_spec,
        direction=direction,
        feature_name=name,
    )


def create_counterbore_hole(
    app: Any,
    doc: Any,
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
    hole_diameter_mm: float,
    counterbore_diameter_mm: float,
    counterbore_depth_mm: float,
    *,
    through: bool = True,
    depth_mm: float | None = None,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    name: str = "Counterbore",
) -> tuple[Any, dict[str, Any]]:
    """Create a native Inventor counterbore HoleFeature (single or batch centers, through or blind)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    pts = _normalize_centers_mm(centers_mm)
    dia = _require_positive("hole_diameter_mm", hole_diameter_mm)
    cb_dia = _require_positive("counterbore_diameter_mm", counterbore_diameter_mm)
    cb_depth = _require_positive("counterbore_depth_mm", counterbore_depth_mm)
    if cb_dia <= dia:
        raise ValueError(
            f"counterbore_diameter_mm ({cb_dia}) must be strictly greater than hole_diameter_mm ({dia})."
        )
    dir_label, dir_code = _hole_extent_direction(direction)

    is_through = bool(through) and depth_mm is None
    if depth_mm is not None:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        if depth_val <= cb_depth:
            raise ValueError(
                f"Blind hole depth_mm ({depth_val}) must exceed counterbore_depth_mm ({cb_depth})."
            )
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind counterbore hole requires depth_mm (or set through=True).")
        depth_val = None

    hole_feats = comp_def.Features.HoleFeatures

    def _create_once(cur_dir_label: str, cur_dir_code: int) -> tuple[Any, str, str, str]:
        with inventor_transaction(app, part_doc, f"Create Counterbore Hole ({name})"):
            placement, sk_name, plane_label = _create_sketch_hole_placement(
                app, part_doc, comp_def, pts, plane=plane, face_spec=face_spec
            )
            try:
                if is_through:
                    feat = hole_feats.AddCBoreByThroughAllExtent(
                        placement,
                        mm_to_cm(dia),
                        cur_dir_code,
                        mm_to_cm(cb_dia),
                        mm_to_cm(cb_depth),
                    )
                else:
                    assert depth_val is not None
                    feat = _call_distance_hole(
                        hole_feats.AddCBoreByDistanceExtent,
                        (
                            placement,
                            mm_to_cm(dia),
                            mm_to_cm(depth_val),
                            cur_dir_code,
                            mm_to_cm(cb_dia),
                            mm_to_cm(cb_depth),
                        ),
                        flat_bottom=bool(flat_bottom),
                        bottom_tip_angle_deg=bottom_tip_angle_deg,
                    )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    name,
                    {
                        "operation": "HoleFeatures.AddCBore",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "centers_mm": [list(p) for p in pts],
                        "hole_diameter_mm": dia,
                        "counterbore_diameter_mm": cb_dia,
                        "counterbore_depth_mm": cb_depth,
                        "depth_mm": depth_val,
                        "direction": cur_dir_label,
                        "error": str(exc),
                    },
                ) from exc
            if feat is None:
                raise HoleFeatureCreationError(
                    name, {"operation": "HoleFeatures.AddCBore", "error": "COM method returned None"}
                )
            act_name = _set_feature_name(feat, name)
        return feat, act_name, sk_name, plane_label

    (
        feature,
        verification,
        eff_dir_label,
        actual_name,
        sk_name,
        plane_label,
        auto_flipped,
    ) = _execute_hole_with_auto_flip(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        dir_label=dir_label,
        dir_code=dir_code,
        attempt_fn=_create_once,
    )
    evidence = HoleFeatureEvidence(
        feature_kind="counterbore",
        centers_mm=pts,
        diameter_mm=dia,
        depth_mm=depth_val,
        through=is_through,
        plane=plane_label,
        direction=eff_dir_label,
        feature_names=(actual_name,),
        sketch_name=sk_name,
        counterbore_diameter_mm=cb_dia,
        counterbore_depth_mm=cb_depth,
        flat_bottom=None if is_through else bool(flat_bottom),
        bottom_tip_angle_deg=None if (is_through or flat_bottom) else float(bottom_tip_angle_deg),
        direction_auto_flipped=auto_flipped,
    )
    verification["feature_created"] = True
    verification["feature_evidence"] = evidence.to_dict()
    return feature, verification


def create_countersink_hole(
    app: Any,
    doc: Any,
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
    hole_diameter_mm: float,
    countersink_diameter_mm: float,
    *,
    included_angle_deg: float = DEFAULT_COUNTERSINK_ANGLE_DEG,
    through: bool = True,
    depth_mm: float | None = None,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    name: str = "Countersink",
) -> tuple[Any, dict[str, Any]]:
    """Create a native Inventor countersink HoleFeature (default 90 deg per ISO/TCVN)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    pts = _normalize_centers_mm(centers_mm)
    dia = _require_positive("hole_diameter_mm", hole_diameter_mm)
    cs_dia = _require_positive("countersink_diameter_mm", countersink_diameter_mm)
    angle = _require_finite("included_angle_deg", included_angle_deg)
    if cs_dia <= dia:
        raise ValueError(
            f"countersink_diameter_mm ({cs_dia}) must be strictly greater than hole_diameter_mm ({dia})."
        )
    if not (10.0 <= angle < 170.0):
        raise ValueError(f"included_angle_deg must be within [10, 170); got {angle}")
    dir_label, dir_code = _hole_extent_direction(direction)

    is_through = bool(through) and depth_mm is None
    if depth_mm is not None:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind countersink hole requires depth_mm (or set through=True).")
        depth_val = None

    hole_feats = comp_def.Features.HoleFeatures

    def _create_once(cur_dir_label: str, cur_dir_code: int) -> tuple[Any, str, str, str]:
        with inventor_transaction(app, part_doc, f"Create Countersink Hole ({name})"):
            placement, sk_name, plane_label = _create_sketch_hole_placement(
                app, part_doc, comp_def, pts, plane=plane, face_spec=face_spec
            )
            try:
                if is_through:
                    feat = hole_feats.AddCSinkByThroughAllExtent(
                        placement,
                        mm_to_cm(dia),
                        cur_dir_code,
                        mm_to_cm(cs_dia),
                        deg_to_rad(angle),
                    )
                else:
                    assert depth_val is not None
                    feat = _call_distance_hole(
                        hole_feats.AddCSinkByDistanceExtent,
                        (
                            placement,
                            mm_to_cm(dia),
                            mm_to_cm(depth_val),
                            cur_dir_code,
                            mm_to_cm(cs_dia),
                            deg_to_rad(angle),
                        ),
                        flat_bottom=bool(flat_bottom),
                        bottom_tip_angle_deg=bottom_tip_angle_deg,
                    )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    name,
                    {
                        "operation": "HoleFeatures.AddCSink",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "centers_mm": [list(p) for p in pts],
                        "hole_diameter_mm": dia,
                        "countersink_diameter_mm": cs_dia,
                        "included_angle_deg": angle,
                        "depth_mm": depth_val,
                        "direction": cur_dir_label,
                        "error": str(exc),
                    },
                ) from exc
            if feat is None:
                raise HoleFeatureCreationError(
                    name, {"operation": "HoleFeatures.AddCSink", "error": "COM method returned None"}
                )
            act_name = _set_feature_name(feat, name)
        return feat, act_name, sk_name, plane_label

    (
        feature,
        verification,
        eff_dir_label,
        actual_name,
        sk_name,
        plane_label,
        auto_flipped,
    ) = _execute_hole_with_auto_flip(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        dir_label=dir_label,
        dir_code=dir_code,
        attempt_fn=_create_once,
    )
    evidence = HoleFeatureEvidence(
        feature_kind="countersink",
        centers_mm=pts,
        diameter_mm=dia,
        depth_mm=depth_val,
        through=is_through,
        plane=plane_label,
        direction=eff_dir_label,
        feature_names=(actual_name,),
        sketch_name=sk_name,
        countersink_diameter_mm=cs_dia,
        countersink_angle_deg=angle,
        flat_bottom=None if is_through else bool(flat_bottom),
        bottom_tip_angle_deg=None if (is_through or flat_bottom) else float(bottom_tip_angle_deg),
        direction_auto_flipped=auto_flipped,
    )
    verification["feature_created"] = True
    verification["feature_evidence"] = evidence.to_dict()
    return feature, verification


def create_spotface_hole(
    app: Any,
    doc: Any,
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
    hole_diameter_mm: float,
    spotface_diameter_mm: float,
    spotface_depth_mm: float,
    *,
    through: bool = True,
    depth_mm: float | None = None,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = True,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    name: str = "Spotface",
) -> tuple[Any, dict[str, Any]]:
    """Create a native Inventor spotface HoleFeature (single or batch centers, through or blind)."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    pts = _normalize_centers_mm(centers_mm)
    dia = _require_positive("hole_diameter_mm", hole_diameter_mm)
    sf_dia = _require_positive("spotface_diameter_mm", spotface_diameter_mm)
    sf_depth = _require_positive("spotface_depth_mm", spotface_depth_mm)
    if sf_dia <= dia:
        raise ValueError(
            f"spotface_diameter_mm ({sf_dia}) must be strictly greater than hole_diameter_mm ({dia})."
        )
    dir_label, dir_code = _hole_extent_direction(direction)

    is_through = bool(through) and depth_mm is None
    if depth_mm is not None:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind spotface hole requires depth_mm (or set through=True).")
        depth_val = None

    hole_feats = comp_def.Features.HoleFeatures

    def _create_once(cur_dir_label: str, cur_dir_code: int) -> tuple[Any, str, str, str]:
        with inventor_transaction(app, part_doc, f"Create Spotface Hole ({name})"):
            placement, sk_name, plane_label = _create_sketch_hole_placement(
                app, part_doc, comp_def, pts, plane=plane, face_spec=face_spec
            )
            try:
                if is_through:
                    feat = hole_feats.AddSpotFaceByThroughAllExtent(
                        placement,
                        mm_to_cm(dia),
                        cur_dir_code,
                        mm_to_cm(sf_dia),
                        mm_to_cm(sf_depth),
                    )
                else:
                    assert depth_val is not None
                    feat = _call_distance_hole(
                        hole_feats.AddSpotFaceByDistanceExtent,
                        (
                            placement,
                            mm_to_cm(dia),
                            mm_to_cm(depth_val),
                            cur_dir_code,
                            mm_to_cm(sf_dia),
                            mm_to_cm(sf_depth),
                        ),
                        flat_bottom=bool(flat_bottom),
                        bottom_tip_angle_deg=bottom_tip_angle_deg,
                    )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    name,
                    {
                        "operation": "HoleFeatures.AddSpotFace",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "centers_mm": [list(p) for p in pts],
                        "hole_diameter_mm": dia,
                        "spotface_diameter_mm": sf_dia,
                        "spotface_depth_mm": sf_depth,
                        "direction": cur_dir_label,
                        "error": str(exc),
                    },
                ) from exc
            if feat is None:
                raise HoleFeatureCreationError(
                    name, {"operation": "HoleFeatures.AddSpotFace", "error": "COM method returned None"}
                )
            act_name = _set_feature_name(feat, name)
        return feat, act_name, sk_name, plane_label

    (
        feature,
        verification,
        eff_dir_label,
        actual_name,
        sk_name,
        plane_label,
        auto_flipped,
    ) = _execute_hole_with_auto_flip(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        dir_label=dir_label,
        dir_code=dir_code,
        attempt_fn=_create_once,
    )
    evidence = HoleFeatureEvidence(
        feature_kind="spotface",
        centers_mm=pts,
        diameter_mm=dia,
        depth_mm=depth_val,
        through=is_through,
        plane=plane_label,
        direction=eff_dir_label,
        feature_names=(actual_name,),
        sketch_name=sk_name,
        spotface_diameter_mm=sf_dia,
        spotface_depth_mm=sf_depth,
        flat_bottom=None if is_through else bool(flat_bottom),
        bottom_tip_angle_deg=None if (is_through or flat_bottom) else float(bottom_tip_angle_deg),
        direction_auto_flipped=auto_flipped,
    )
    verification["feature_created"] = True
    verification["feature_evidence"] = evidence.to_dict()
    return feature, verification


def create_tapped_hole(
    app: Any,
    doc: Any,
    centers_mm: Sequence[float] | Sequence[Sequence[float]],
    thread_size: str,
    *,
    pitch_mm: float | None = None,
    thread_type: str = DEFAULT_ISO_THREAD_TYPE,
    thread_class: str = DEFAULT_ISO_THREAD_CLASS,
    right_handed: bool = True,
    full_depth: bool = True,
    thread_depth_mm: float | None = None,
    through: bool = True,
    depth_mm: float | None = None,
    head_type: str = "drilled",
    counterbore_diameter_mm: float | None = None,
    counterbore_depth_mm: float | None = None,
    countersink_diameter_mm: float | None = None,
    countersink_angle_deg: float = DEFAULT_COUNTERSINK_ANGLE_DEG,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    flat_bottom: bool = False,
    bottom_tip_angle_deg: float = DEFAULT_DRILL_TIP_ANGLE_DEG,
    name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native ISO Metric tapped HoleFeature via ``HoleFeatures.CreateTapInfo``.

    TypeLib-verified signature:
    ``HoleFeatures.CreateTapInfo(RightHanded, ThreadType, ThreadDesignation, Class, FullTapDepth, [ThreadDepth])``
    """
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    pts = _normalize_centers_mm(centers_mm)
    spec = normalize_iso_metric_designation(thread_size, pitch_mm=pitch_mm)
    designation = str(spec["designation"])
    nominal_mm = float(spec["nominal_mm"])
    tap_drill_mm = float(spec["tap_drill_mm"])
    dir_label, dir_code = _hole_extent_direction(direction)

    resolved_thread_type = str(thread_type or DEFAULT_ISO_THREAD_TYPE).strip()
    resolved_class = str(thread_class or DEFAULT_ISO_THREAD_CLASS).strip()
    if not resolved_thread_type:
        raise ValueError("thread_type cannot be empty.")
    if not resolved_class:
        raise ValueError("thread_class cannot be empty.")

    head_key = str(head_type or "drilled").strip().lower()
    if head_key not in {"drilled", "counterbore", "countersink"}:
        raise ValueError(
            f"Unsupported tapped hole head_type '{head_type}'. Expected one of: drilled, counterbore, countersink."
        )

    is_through = bool(through) and depth_mm is None
    if depth_mm is not None:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind tapped hole requires positive depth_mm (or set through=True).")
        depth_val = None

    use_full_tap = bool(full_depth) and thread_depth_mm is None
    tap_depth_val: float | None = None
    if thread_depth_mm is not None:
        tap_depth_val = _require_positive("thread_depth_mm", thread_depth_mm)
        use_full_tap = False
        if depth_val is not None and tap_depth_val > depth_val + 1e-6:
            raise ValueError(
                f"thread_depth_mm ({tap_depth_val}) cannot exceed blind drill depth_mm ({depth_val})."
            )
    elif not use_full_tap:
        raise ValueError("Specify thread_depth_mm when full_depth=False.")

    cb_dia: float | None = None
    cb_depth: float | None = None
    cs_dia: float | None = None
    cs_ang: float | None = None
    if head_key == "counterbore":
        cb_dia = _require_positive("counterbore_diameter_mm", counterbore_diameter_mm)
        cb_depth = _require_positive("counterbore_depth_mm", counterbore_depth_mm)
        if cb_dia <= nominal_mm:
            raise ValueError(
                f"counterbore_diameter_mm ({cb_dia}) must exceed nominal thread diameter ({nominal_mm})."
            )
    elif head_key == "countersink":
        cs_dia = _require_positive("countersink_diameter_mm", countersink_diameter_mm)
        cs_ang = _require_finite("countersink_angle_deg", countersink_angle_deg)
        if cs_dia <= nominal_mm:
            raise ValueError(
                f"countersink_diameter_mm ({cs_dia}) must exceed nominal thread diameter ({nominal_mm})."
            )
        if not (10.0 <= cs_ang < 170.0):
            raise ValueError(f"countersink_angle_deg must be within [10, 170); got {cs_ang}")

    hole_feats = comp_def.Features.HoleFeatures
    feature_label = name or f"Tap_{designation.replace('.', '_')}"

    def _create_once(cur_dir_label: str, cur_dir_code: int) -> tuple[Any, str, str, str]:
        with inventor_transaction(app, part_doc, f"Create ISO Tapped Hole ({designation})"):
            placement, sk_name, plane_label = _create_sketch_hole_placement(
                app, part_doc, comp_def, pts, plane=plane, face_spec=face_spec
            )
            try:
                if use_full_tap:
                    tap_info = hole_feats.CreateTapInfo(
                        bool(right_handed),
                        resolved_thread_type,
                        designation,
                        resolved_class,
                        True,
                    )
                else:
                    assert tap_depth_val is not None
                    tap_info = hole_feats.CreateTapInfo(
                        bool(right_handed),
                        resolved_thread_type,
                        designation,
                        resolved_class,
                        False,
                        mm_to_cm(tap_depth_val),
                    )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    feature_label,
                    {
                        "operation": "HoleFeatures.CreateTapInfo",
                        "thread_type": resolved_thread_type,
                        "thread_designation": designation,
                        "thread_class": resolved_class,
                        "right_handed": bool(right_handed),
                        "full_tap_depth": use_full_tap,
                        "thread_depth_mm": tap_depth_val,
                        "tap_drill_mm": tap_drill_mm,
                        "fallback_hint": (
                            "Verify Inventor's Design Data Thread.xls contains thread_type="
                            f"'{resolved_thread_type}' and designation='{designation}', or fall back "
                            f"to a pilot drilled hole at tap_drill_mm={tap_drill_mm} mm."
                        ),
                        "error": str(exc),
                    },
                ) from exc

            try:
                if head_key == "drilled":
                    if is_through:
                        feat = hole_feats.AddDrilledByThroughAllExtent(
                            placement, tap_info, cur_dir_code
                        )
                    else:
                        assert depth_val is not None
                        feat = _call_distance_hole(
                            hole_feats.AddDrilledByDistanceExtent,
                            (placement, tap_info, mm_to_cm(depth_val), cur_dir_code),
                            flat_bottom=bool(flat_bottom),
                            bottom_tip_angle_deg=bottom_tip_angle_deg,
                        )
                elif head_key == "counterbore":
                    assert cb_dia is not None and cb_depth is not None
                    if is_through:
                        feat = hole_feats.AddCBoreByThroughAllExtent(
                            placement,
                            tap_info,
                            cur_dir_code,
                            mm_to_cm(cb_dia),
                            mm_to_cm(cb_depth),
                        )
                    else:
                        assert depth_val is not None
                        feat = _call_distance_hole(
                            hole_feats.AddCBoreByDistanceExtent,
                            (
                                placement,
                                tap_info,
                                mm_to_cm(depth_val),
                                cur_dir_code,
                                mm_to_cm(cb_dia),
                                mm_to_cm(cb_depth),
                            ),
                            flat_bottom=bool(flat_bottom),
                            bottom_tip_angle_deg=bottom_tip_angle_deg,
                        )
                else:
                    assert cs_dia is not None and cs_ang is not None
                    if is_through:
                        feat = hole_feats.AddCSinkByThroughAllExtent(
                            placement,
                            tap_info,
                            cur_dir_code,
                            mm_to_cm(cs_dia),
                            deg_to_rad(cs_ang),
                        )
                    else:
                        assert depth_val is not None
                        feat = _call_distance_hole(
                            hole_feats.AddCSinkByDistanceExtent,
                            (
                                placement,
                                tap_info,
                                mm_to_cm(depth_val),
                                cur_dir_code,
                                mm_to_cm(cs_dia),
                                deg_to_rad(cs_ang),
                            ),
                            flat_bottom=bool(flat_bottom),
                            bottom_tip_angle_deg=bottom_tip_angle_deg,
                        )
            except Exception as exc:
                raise HoleFeatureCreationError(
                    feature_label,
                    {
                        "operation": f"HoleFeatures.AddTapped({head_key})",
                        "plane": plane_label,
                        "sketch_name": sk_name,
                        "thread_designation": designation,
                        "depth_mm": depth_val,
                        "thread_depth_mm": tap_depth_val,
                        "direction": cur_dir_label,
                        "error": str(exc),
                    },
                ) from exc

            if feat is None:
                raise HoleFeatureCreationError(
                    feature_label,
                    {"operation": "HoleFeatures.AddTapped", "error": "COM method returned None"},
                )
            act_name = _set_feature_name(feat, feature_label)
        return feat, act_name, sk_name, plane_label

    (
        feature,
        verification,
        eff_dir_label,
        actual_name,
        sk_name,
        plane_label,
        auto_flipped,
    ) = _execute_hole_with_auto_flip(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        dir_label=dir_label,
        dir_code=dir_code,
        attempt_fn=_create_once,
    )
    evidence = HoleFeatureEvidence(
        feature_kind="tapped",
        centers_mm=pts,
        diameter_mm=nominal_mm,
        depth_mm=depth_val,
        through=is_through,
        plane=plane_label,
        direction=eff_dir_label,
        feature_names=(actual_name,),
        sketch_name=sk_name,
        counterbore_diameter_mm=cb_dia,
        counterbore_depth_mm=cb_depth,
        countersink_diameter_mm=cs_dia,
        countersink_angle_deg=cs_ang,
        flat_bottom=None if is_through else bool(flat_bottom),
        bottom_tip_angle_deg=None if (is_through or flat_bottom) else float(bottom_tip_angle_deg),
        tapped=True,
        thread_type=resolved_thread_type,
        thread_designation=designation,
        thread_class=resolved_class,
        right_handed=bool(right_handed),
        full_tap_depth=use_full_tap,
        thread_depth_mm=tap_depth_val,
        tap_drill_mm=tap_drill_mm,
        direction_auto_flipped=auto_flipped,
    )
    verification["feature_created"] = True
    verification["feature_evidence"] = evidence.to_dict()
    return feature, verification


# ---------------------------------------------------------------------------
# Deterministic Straight Slot (2 Parallel Lines + 2 Tangent 180-deg Arcs)
# ---------------------------------------------------------------------------


def add_slot(
    app: Any,
    doc: Any,
    start_mm: Sequence[float],
    end_mm: Sequence[float],
    width_mm: float,
    *,
    depth_mm: float | None = None,
    through: bool = True,
    operation: str = "cut",
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    name: str = "StraightSlot",
) -> tuple[Any, dict[str, Any]]:
    """Create a deterministic straight slot via PlanarSketch (2 lines + 2 tangent arcs) + Extrude.

    On Inventor 2021-2026 (Major 25-30), always uses ``PlanarSketch + ExtrudeFeatures``.
    On Inventor 2027+ (Major >= 31), still builds the deterministic sketch+extrude geometry
    and attaches a capability-gated ``slot_strategy`` notice indicating native ``SlotFeature``
    availability.
    """
    part_doc, _comp_def = get_active_part_document(app, doc=doc)
    start = _normalize_centers_mm(start_mm)[0]
    end = _normalize_centers_mm(end_mm)[0]
    w = _require_positive("width_mm", width_mm)
    if math.dist(start, end) <= 1e-6:
        raise ValueError("Slot start_mm and end_mm points cannot coincide.")

    op_key = str(operation or "cut").strip().lower()
    if op_key not in {"cut", "join", "boss", "new_body"}:
        raise ValueError(f"Unsupported slot operation '{operation}'. Expected: cut, join/boss, new_body.")

    is_through = bool(through) and (depth_mm is None or float(depth_mm) == 0.0)
    if depth_mm is not None and float(depth_mm) != 0.0:
        depth_val: float | None = _require_positive("depth_mm", depth_mm)
        is_through = False
    else:
        if not is_through:
            raise ValueError("Blind slot requires positive depth_mm (or set through=True / depth_mm=0).")
        if op_key != "cut":
            raise ValueError("Boss/join slot requires a positive depth_mm (cannot be through_all).")
        depth_val = None

    major = _detect_inventor_major(app)
    recommended = recommended_slot_strategy(major)

    with sketch(
        app,
        part_doc,
        plane=plane,
        face_spec=face_spec,
        audit=False,
    ) as sk_ref:
        slot_geom = sketch_slot(
            app,
            sk_ref,
            start[0],
            start[1],
            end[0],
            end[1],
            w,
        )

    feature, verification = extrude_profile(
        app,
        part_doc,
        sk_ref,
        operation=op_key,
        extent_type="through_all" if is_through else "distance",
        distance_mm=depth_val,
        direction=direction,
        feature_name=name,
        audit_sketch=True,
    )

    slot_notice = (
        f"Inventor Major {major} supports native SlotFeature ({recommended}); "
        "built using portable PlanarSketch + ExtrudeFeatures for Major 25-31 parity."
        if major >= 31
        else f"Inventor Major {major} uses portable PlanarSketch (2 lines + 2 tangent 180-deg arcs) + ExtrudeFeatures."
    )

    evidence = {
        "feature_kind": "semicircular_slot",
        "start_mm": list(start),
        "end_mm": list(end),
        "width_mm": w,
        "radius_mm": slot_geom["radius_mm"],
        "center_to_center_mm": slot_geom["center_to_center_mm"],
        "overall_length_mm": slot_geom["overall_length_mm"],
        "depth_mm": depth_val,
        "through": is_through,
        "operation": verification.get("operation"),
        "plane": sk_ref.plane_label,
        "sketch_name": sk_ref.name,
        "feature_names": [verification.get("feature_name")],
        "constraints_added": slot_geom.get("constraints_added", []),
        "inventor_major": major,
        "recommended_slot_strategy": recommended,
        "slot_strategy_used": "PlanarSketch + ExtrudeFeatures",
        "slot_strategy_notice": slot_notice,
    }
    verification["feature_evidence"] = evidence
    return feature, verification


def create_semicircular_slot(
    app: Any,
    doc: Any,
    start_mm: Sequence[float],
    end_mm: Sequence[float],
    width_mm: float,
    depth_mm: float = 0.0,
    *,
    plane: Any = "XY",
    face_spec: Mapping[str, Any] | None = None,
    direction: str = "negative",
    name: str = "SemicircularSlot",
) -> tuple[Any, dict[str, Any]]:
    """Parity alias for ``sw_hole_features.create_semicircular_slot`` (depth_mm=0 -> through_all)."""
    d = _require_finite("depth_mm", depth_mm)
    return add_slot(
        app,
        doc,
        start_mm,
        end_mm,
        width_mm,
        depth_mm=None if d == 0.0 else d,
        through=(d == 0.0),
        operation="cut",
        plane=plane,
        face_spec=face_spec,
        direction=direction,
        name=name,
    )


def create_hole_pattern(
    app: Any,
    doc: Any,
    positions_mm: Iterable[Sequence[float]],
    creator: Callable[..., tuple[Any, dict[str, Any]]],
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Create holes at explicit 2D positions (1-to-1 parity with ``sw_hole_features.create_hole_pattern``)."""
    positions = list(positions_mm)
    if not positions:
        raise ValueError("positions_mm must contain at least one (x_mm, y_mm) hole location.")
    results: list[dict[str, Any]] = []
    base_name = str(kwargs.pop("name", kwargs.pop("feature_name", "Hole")))
    for index, pos in enumerate(positions, start=1):
        item_kwargs = dict(kwargs)
        if creator is create_drilled_hole:
            item_kwargs["feature_name"] = f"{base_name}_{index}"
        else:
            item_kwargs["name"] = f"{base_name}_{index}"
        _feat, info = creator(app, doc, pos, **item_kwargs)
        results.append(info)
    return results


__all__ = [
    "DEFAULT_COUNTERSINK_ANGLE_DEG",
    "DEFAULT_DRILL_TIP_ANGLE_DEG",
    "DEFAULT_ISO_THREAD_CLASS",
    "DEFAULT_ISO_THREAD_TYPE",
    "HoleFeatureCreationError",
    "HoleFeatureEvidence",
    "ISO_METRIC_COARSE_TABLE",
    "ISO_METRIC_FINE_TABLE",
    "add_slot",
    "create_blind_hole",
    "create_counterbore_hole",
    "create_countersink_hole",
    "create_drilled_hole",
    "create_hole_pattern",
    "create_semicircular_slot",
    "create_spotface_hole",
    "create_tapped_hole",
    "create_through_hole",
    "normalize_iso_metric_designation",
]
