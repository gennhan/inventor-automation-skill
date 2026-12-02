"""Autodesk Inventor headless standard mechanical part generators (Spur Gear, Helical Spring, Roller Sprocket).

1-to-1 functional parity with ``standard_parts_geometry.py``, ``sw_gear.py``, ``sw_spring.py``,
and ``sw_sprocket.py`` adapted natively to Autodesk Inventor 2021-2027 (Major 25-31) COM:
- 100% headless native Inventor COM modeling (NO Design Accelerator UI dialogs):
  * Spur Gear: involute tooth profile via ``PlanarSketch`` (``SketchSplines`` / ``SketchArcs`` /
    ``SketchLines``), ``ExtrudeFeatures``, and ``CircularPatternFeatures`` (or full-profile
    extrude), with optional hub boss, central bore, and STV parallel keyway cut.
  * Helical Spring (compression / extension / torsion coil body): native ``CoilFeatures``
    (``AddByRevolutionAndHeight`` / ``AddByPitchAndHeight``) using a wire-section
    ``SketchCircle`` and coplanar sketch centerline axis, with volume & bounding-box
    readback verification plus spring-rate and solid-height calculations.
  * Roller Chain Sprocket: roller-seat pocket cut via ``PlanarSketch`` (``SketchArcs`` /
    ``SketchLines``), ``ExtrudeFeatures``, and ``CircularPatternFeatures`` (or full-profile
    extrude), with optional hub boss, bore, and STV parallel keyway cut.
- External API uses MMGS units (``mm``, ``deg``, ``N/mm``, ``MPa``). Every COM call converts
  lengths ``mm -> cm`` (``mm_to_cm``) and angles ``deg -> rad`` (``deg_to_rad``) explicitly.
- ZERO hardcoded standard numerical tables from ``standards/``: parallel keyway dimensions
  (TCVN 4216-86), TCVN 2257-77 preferred modules, and common-normal span measurements (``W``,
  ``zn``) are queried read-only from ``standards/data/key_parallel.csv``,
  ``standards/references/C_trinh-bay-ban-ve/C07_banh-rang-lo-xo-o-lan.md``, and
  ``standards/scripts/gear_w.py`` (invoked with ``-B`` and UTF-8 env so ``standards/`` stays clean).
"""

from __future__ import annotations

import csv
import math
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        deg_to_rad,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        silent_operation,
    )
    from inv_edge_select import build_object_collection
    from inv_enums import (
        DocumentTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        PatternComputeTypeEnum,
        PatternPositioningMethodEnum,
        SplineFitMethodEnum,
    )
    from inv_export import save_document_as
    from inv_measure import collect_bounding_box, collect_mass_properties
    from inv_part import (
        _set_feature_name,
        ensure_mmgs_units,
        new_metric_part,
        resolve_sketch_plane,
        update_and_verify_part,
    )
    from inv_session import fit_active_view, get_active_part_document, resolve_work_axis
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        deg_to_rad,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        silent_operation,
    )
    from .inv_edge_select import build_object_collection  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        DocumentTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        PatternComputeTypeEnum,
        PatternPositioningMethodEnum,
        SplineFitMethodEnum,
    )
    from .inv_export import save_document_as  # type: ignore[no-redef]
    from .inv_measure import collect_bounding_box, collect_mass_properties  # type: ignore[no-redef]
    from .inv_part import (  # type: ignore[no-redef]
        _set_feature_name,
        ensure_mmgs_units,
        new_metric_part,
        resolve_sketch_plane,
        update_and_verify_part,
    )
    from .inv_session import (  # type: ignore[no-redef]
        fit_active_view,
        get_active_part_document,
        resolve_work_axis,
    )


_REPO_ROOT = Path(__file__).resolve().parents[1]
_STANDARDS_ROOT = _REPO_ROOT / "standards"


# ---------------------------------------------------------------------------
# Numeric Validation & Pure Geometry Helpers
# ---------------------------------------------------------------------------


def _finite(name: str, value: Any) -> float:
    """Validate that value is a finite real number (not bool) and return float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, not {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be a finite number")
    return num


def _positive(name: str, value: Any) -> float:
    """Validate that value is a strictly positive finite number."""
    num = _finite(name, value)
    if num <= 0.0:
        raise ValueError(f"{name} must be a finite positive number")
    return num


def _non_negative(name: str, value: Any) -> float:
    """Validate that value is a non-negative finite number."""
    num = _finite(name, value)
    if num < 0.0:
        raise ValueError(f"{name} cannot be negative")
    return num


def _integer(name: str, value: Any, minimum: int, maximum: int) -> int:
    """Validate that value is an integer inside [minimum, maximum]."""
    if isinstance(value, bool) or not isinstance(value, int) or int(value) != value:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    iv = int(value)
    if not (minimum <= iv <= maximum):
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return iv


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    r = round(float(value), digits)
    return 0.0 if r == 0.0 else r


def involute(angle_rad: float) -> float:
    """Standard involute function inv(alpha) = tan(alpha) - alpha."""
    return math.tan(float(angle_rad)) - float(angle_rad)


def _involute_param(t: float) -> float:
    """Parametric involute angle inv(t) = t - atan(t) where t = tan(alpha)."""
    return float(t) - math.atan(float(t))


def _polar_xy(radius: float, angle_rad: float) -> tuple[float, float]:
    """Convert polar coordinates (radius, angle_rad) to Cartesian (x, y)."""
    return radius * math.cos(angle_rad), radius * math.sin(angle_rad)


def _append_unique(points: list[tuple[float, float]], point: tuple[float, float], tol: float = 1e-9) -> None:
    """Append point unless identical to the previous vertex (prevents zero-length segments)."""
    if points and math.dist(points[-1], point) <= tol:
        return
    points.append(point)


def _sample_interior_angles(start_rad: float, end_rad: float, segments: int) -> Iterable[float]:
    """Yield strictly interior sample angles between start_rad and end_rad."""
    for idx in range(1, segments):
        yield start_rad + (end_rad - start_rad) * idx / segments


def polygon_is_closed_ccw(points: Sequence[tuple[float, float]]) -> bool:
    """Return True if a closed 2D polygon (without repeated closing vertex) has positive CCW area."""
    if len(points) < 3:
        return False
    area2 = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
    return area2 > 0.0


# ---------------------------------------------------------------------------
# Read-Only STV Mechanical Standard v1.1.0 Lookups (ZERO Hardcoded Tables)
# ---------------------------------------------------------------------------


def _stv_subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def lookup_stv_parallel_keyway(
    bore_diameter_mm: float,
    *,
    standards_root: Path | None = None,
) -> dict[str, Any]:
    """Read-only lookup of TCVN 4216-86 parallel keyway dimensions from ``standards/data/key_parallel.csv``.

    Returns keyway width ``b_mm``, key height ``h_mm``, hub groove depth ``t2_hub_mm``,
    shaft groove depth ``t1_shaft_mm``, and source citation without duplicating any table in code.
    """
    d = _positive("bore_diameter_mm", bore_diameter_mm)
    root = standards_root or _STANDARDS_ROOT
    csv_path = root / "data" / "key_parallel.csv"
    if not csv_path.is_file():
        return {
            "found": False,
            "bore_diameter_mm": d,
            "error": f"STV keyway data file not found at '{csv_path}'.",
        }

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            try:
                d_over = float(row["d_tren"])
                d_to = float(row["d_den"])
            except (KeyError, TypeError, ValueError):
                continue
            if d_over < d <= d_to:
                return {
                    "found": True,
                    "bore_diameter_mm": d,
                    "range_mm": [d_over, d_to],
                    "b_mm": float(row["b"]),
                    "h_mm": float(row["h"]),
                    "t1_shaft_mm": float(row["t1_truc"]),
                    "t2_hub_mm": float(row["t2_bac"]),
                    "fillet_min_mm": float(row["r_ranh_min"]),
                    "fillet_max_mm": float(row["r_ranh_max"]),
                    "source": str(row.get("nguon", "")).strip(),
                    "stv_file": "standards/data/key_parallel.csv",
                    "status": "verified",
                }

    return {
        "found": False,
        "bore_diameter_mm": d,
        "error": (
            f"Bore diameter {d:g} mm is outside the STV key_parallel.csv range (6 < d <= 500 mm); "
            "provide explicit keyway_width_mm and keyway_depth_mm if required."
        ),
    }


def lookup_stv_standard_modules(
    *,
    standards_root: Path | None = None,
) -> dict[str, Any]:
    """Read-only parser for TCVN 2257-77 Series 1 and Series 2 modules from STV C07."""
    root = standards_root or _STANDARDS_ROOT
    c07_path = root / "references" / "C_trinh-bay-ban-ve" / "C07_banh-rang-lo-xo-o-lan.md"
    if not c07_path.is_file():
        return {"found": False, "series_1": [], "series_2": []}

    text = c07_path.read_text(encoding="utf-8")
    series_1: list[float] = []
    series_2: list[float] = []
    for line in text.splitlines():
        stripped = line.strip()
        if "Dãy 1:" in stripped or "Day 1:" in stripped:
            rhs = stripped.split(":", 1)[1]
            series_1 = [
                float(tok.strip().replace(",", "."))
                for tok in rhs.split(";")
                if tok.strip()
            ]
        elif "Dãy 2:" in stripped or "Day 2:" in stripped:
            rhs = stripped.split(":", 1)[1]
            series_2 = [
                float(tok.strip().replace(",", "."))
                for tok in rhs.split(";")
                if tok.strip()
            ]
    return {
        "found": bool(series_1 or series_2),
        "standard": "TCVN 2257-77",
        "series_1": series_1,
        "series_2": series_2,
        "stv_file": "standards/references/C_trinh-bay-ban-ve/C07_banh-rang-lo-xo-o-lan.md",
    }


def lookup_stv_gear_span_measurement(
    module_mm: float,
    teeth: int,
    *,
    profile_shift_coeff: float = 0.0,
    pressure_angle_deg: float = 20.0,
    helix_angle_deg: float = 0.0,
    standards_root: Path | None = None,
) -> dict[str, Any]:
    """Invoke read-only ``standards/scripts/gear_w.py`` via ``python -B`` for span measurement W & zn."""
    root = standards_root or _STANDARDS_ROOT
    script = root / "scripts" / "gear_w.py"
    if not script.is_file():
        return {"available": False, "reason": f"STV script not found: {script}"}

    args = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(script),
        str(float(module_mm)),
        str(int(teeth)),
        str(float(profile_shift_coeff)),
    ]
    if abs(float(pressure_angle_deg) - 20.0) > 1e-9 or abs(float(helix_angle_deg)) > 1e-9:
        # gear_w.py positional order: m z x zn alpha beta; compute default zn only if needed
        zn_est = max(1, int(round(int(teeth) * float(pressure_angle_deg) / 180.0 + 0.5)))
        args.extend([str(zn_est), str(float(pressure_angle_deg)), str(float(helix_angle_deg))])

    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            env=_stv_subprocess_env(),
        )
    except Exception as exc:
        return {"available": False, "reason": f"Failed running STV gear_w.py: {exc}"}

    if proc.returncode != 0:
        return {
            "available": False,
            "reason": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
        }

    out = proc.stdout.strip()
    zn_match = re.search(r"zn\s*=\s*(\d+)", out)
    w_match = re.search(r"W\s*=\s*([0-9]+(?:[.,][0-9]+)?)\s*mm", out)
    if not (zn_match and w_match):
        return {"available": False, "raw_output": out, "reason": "Unable to parse gear_w.py output"}

    return {
        "available": True,
        "teeth_spanned_zn": int(zn_match.group(1)),
        "span_measurement_w_mm": float(w_match.group(1).replace(",", ".")),
        "stv_script": "standards/scripts/gear_w.py",
        "raw_output": out,
    }


def _resolve_keyway_dimensions(
    bore_diameter_mm: float,
    keyway: bool,
    keyway_width_mm: float | None,
    keyway_depth_mm: float | None,
    *,
    standards_root: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve optional hub keyway width and depth from explicit arguments or STV key_parallel.csv."""
    if not keyway and keyway_width_mm is None and keyway_depth_mm is None:
        return None
    if bore_diameter_mm <= 0.0:
        raise ValueError("A positive bore_diameter_mm is required when creating a keyway.")

    if keyway_width_mm is not None and keyway_depth_mm is not None:
        w = _positive("keyway_width_mm", keyway_width_mm)
        depth = _positive("keyway_depth_mm", keyway_depth_mm)
        source = "explicit_input"
        stv_meta: dict[str, Any] | None = None
    else:
        stv_meta = lookup_stv_parallel_keyway(bore_diameter_mm, standards_root=standards_root)
        if not stv_meta.get("found"):
            raise ValueError(str(stv_meta.get("error") or "Unable to resolve STV keyway dimensions."))
        w = _positive("keyway_width_mm", keyway_width_mm) if keyway_width_mm is not None else float(stv_meta["b_mm"])
        depth = _positive("keyway_depth_mm", keyway_depth_mm) if keyway_depth_mm is not None else float(stv_meta["t2_hub_mm"])
        source = str(stv_meta.get("source") or "standards/data/key_parallel.csv")

    if w >= bore_diameter_mm:
        raise ValueError(f"Keyway width ({w:g} mm) must be smaller than bore diameter ({bore_diameter_mm:g} mm).")

    return {
        "width_mm": _round(w, 4),
        "depth_mm": _round(depth, 4),
        "source": source,
        "stv_lookup": stv_meta,
    }


# ---------------------------------------------------------------------------
# Shared Inventor COM Sketch, Extrude & Circular Pattern Helpers
# ---------------------------------------------------------------------------


_COM_UNWRAP_KEYS: tuple[str, ...] = (
    "work_plane",
    "plane",
    "planar_entity",
    "work_axis",
    "axis",
    "entity",
    "object",
    "com_object",
    "document",
    "doc",
)


def _unwrap_com_entity(obj: Any, *, kind: str = "COM entity") -> Any:
    """Recursively unwrap ``(com_obj, meta)`` tuples, lists, or wrapper dicts to the raw COM object."""
    current = obj
    for _ in range(8):
        if isinstance(current, (tuple, list)):
            if not current:
                raise RuntimeError(f"Resolved {kind} is an empty {type(current).__name__}.")
            current = current[0]
            continue
        if isinstance(current, Mapping):
            matched = False
            for key in _COM_UNWRAP_KEYS:
                if key in current and current[key] is not None:
                    current = current[key]
                    matched = True
                    break
            if matched:
                continue
            raise TypeError(
                f"Resolved {kind} wrapper dict does not contain a raw COM object (keys={sorted(current.keys())})."
            )
        break
    if current is None:
        raise RuntimeError(f"Resolved {kind} is None.")
    if isinstance(current, (tuple, list, Mapping)):
        raise TypeError(f"Resolved {kind} could not be unwrapped to a raw COM object (got {type(current).__name__}).")
    return current


def _resolve_raw_sketch_plane(comp_def: Any, plane_name: Any) -> Any:
    """Resolve and unwrap a sketch plane to a raw COM ``WorkPlane`` / planar ``Face``."""
    resolved = resolve_sketch_plane(comp_def, plane_name)
    return _unwrap_com_entity(resolved, kind=f"WorkPlane '{plane_name}'")


def _ensure_part_document(
    app: Any,
    doc: Any = None,
    *,
    create_new_part: bool = False,
    require_empty: bool = False,
) -> tuple[Any, bool]:
    """Return ``(part_doc, created_new)``, validating DocumentType and optional empty-body rule."""
    created = False
    if doc is not None:
        part_doc = _unwrap_com_entity(doc, kind="PartDocument")
    elif create_new_part:
        part_doc, _meta = new_metric_part(app, create_visible=True)
        part_doc = _unwrap_com_entity(part_doc, kind="PartDocument")
        created = True
    else:
        part_doc = _unwrap_com_entity(get_active_part_document(app), kind="PartDocument")

    if part_doc is None:
        raise RuntimeError("No active Autodesk Inventor PartDocument (.ipt) available.")

    doc_type = int(getattr(part_doc, "DocumentType", int(DocumentTypeEnum.kPartDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kPartDocumentObject):
        raise ValueError(
            f"An Autodesk Inventor PartDocument (.ipt, DocumentType=12290) is required; got {doc_type}."
        )

    ensure_mmgs_units(part_doc)
    if require_empty:
        comp_def = getattr(part_doc, "ComponentDefinition", None)
        bodies = getattr(comp_def, "SurfaceBodies", None) if comp_def is not None else None
        if bodies is not None and int(getattr(bodies, "Count", 0) or 0) > 0:
            raise ValueError("Standard part pilot requires an empty PartDocument with no existing solid bodies.")

    return part_doc, created


def _normal_work_axis_for_plane(comp_def: Any, plane_name: str) -> Any:
    """Resolve the Origin WorkAxis perpendicular to an Origin sketch plane (XY->Z, XZ->Y, YZ->X)."""
    token = str(plane_name or "XY Plane").strip().lower()
    if "yz" in token or "right" in token:
        return _unwrap_com_entity(resolve_work_axis(comp_def, "X"), kind="WorkAxis 'X'")
    if "xz" in token or "top" in token:
        return _unwrap_com_entity(resolve_work_axis(comp_def, "Y"), kind="WorkAxis 'Y'")
    return _unwrap_com_entity(resolve_work_axis(comp_def, "Z"), kind="WorkAxis 'Z'")


def _verify_surface_bodies_before_save(
    part_doc: Any,
    comp_def: Any,
    primary_feature: Any,
    part_label: str,
) -> dict[str, Any]:
    """Run ``doc.Update2(True)`` verification and enforce ``comp_def.SurfaceBodies.Count >= 1`` before save."""
    verification = update_and_verify_part(part_doc, primary_feature)
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is not None:
        surface_body_count = int(getattr(bodies_col, "Count", 0) or 0)
    else:
        surface_body_count = int(verification.get("solid_body_count", 0) or 0)
    verification["surface_body_count"] = surface_body_count
    if surface_body_count < 1:
        raise RuntimeError(
            f"{part_label} rebuild produced 0 SurfaceBodies after doc.Update2(True) "
            f"(update_ok={verification.get('update_ok')}, health={verification.get('health_status')}); "
            "refusing to save an empty .ipt document."
        )
    return verification


def _pt2d_cm(tg: Any, x_mm: float, y_mm: float) -> Any:
    """Create an Inventor Point2d converting external MMGS mm -> internal Inventor cm."""
    # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
    return tg.CreatePoint2d(mm_to_cm(x_mm), mm_to_cm(y_mm))


def _extrude_sketch_profile(
    comp_def: Any,
    sketch: Any,
    distance_mm: float | None,
    *,
    operation: int = int(PartFeatureOperationEnum.kJoinOperation),
    direction: int = int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    through_all: bool = False,
    feature_name: str | None = None,
) -> tuple[Any, str]:
    """Create an ExtrudeFeature from a closed PlanarSketch using TypeLib-verified CreateExtrudeDefinition."""
    profile = sketch.Profiles.AddForSolid()
    if profile is None:
        raise RuntimeError("PlanarSketch.Profiles.AddForSolid() returned None.")

    extrude_feats = comp_def.Features.ExtrudeFeatures
    create_def = getattr(extrude_feats, "CreateExtrudeDefinition", None)
    if callable(create_def):
        ext_def = create_def(profile, int(operation))
        if through_all:
            ext_def.SetThroughAllExtent(int(direction))
        else:
            dist_val = _positive("distance_mm", distance_mm)
            # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
            ext_def.SetDistanceExtent(mm_to_cm(dist_val), int(direction))
        feature = extrude_feats.Add(ext_def)
    else:
        if through_all:
            feature = extrude_feats.AddByThroughAllExtent(profile, int(direction), int(operation))
        else:
            dist_val = _positive("distance_mm", distance_mm)
            # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
            feature = extrude_feats.AddByDistanceExtent(profile, mm_to_cm(dist_val), int(direction), int(operation))

    if feature is None:
        raise RuntimeError("Autodesk Inventor ExtrudeFeatures returned None.")
    actual_name = _set_feature_name(feature, feature_name)
    return feature, actual_name


def _circular_pattern_feature(
    app: Any,
    comp_def: Any,
    seed_feature: Any,
    axis_entity: Any,
    count: int,
    *,
    total_angle_deg: float = 360.0,
    feature_name: str | None = None,
) -> tuple[Any, str]:
    """Create a CircularPatternFeature via TypeLib-verified CreateDefinition + AddByDefinition."""
    parent_col = build_object_collection(app, [seed_feature])
    circ_feats = comp_def.Features.CircularPatternFeatures
    # Explicit unit conversion: external deg -> Inventor internal rad
    angle_rad = deg_to_rad(total_angle_deg)

    create_def = getattr(circ_feats, "CreateDefinition", None)
    add_by_def = getattr(circ_feats, "AddByDefinition", None)
    if callable(create_def) and callable(add_by_def):
        pdef = create_def(
            parent_col,
            axis_entity,
            True,  # NaturalAxisDirection
            int(count),
            angle_rad,
            True,  # FitWithinAngle
        )
        try:
            pdef.ComputeType = int(PatternComputeTypeEnum.kIdenticalCompute)
        except Exception:
            pass
        try:
            pdef.PositioningMethod = int(PatternPositioningMethodEnum.kFittedPositioningMethod)
        except Exception:
            pass
        pattern_feat = add_by_def(pdef)
    else:
        pattern_feat = circ_feats.Add(
            parent_col,
            axis_entity,
            True,
            int(count),
            angle_rad,
            True,
            int(PatternComputeTypeEnum.kIdenticalCompute),
        )

    if pattern_feat is None:
        raise RuntimeError("Autodesk Inventor CircularPatternFeatures returned None.")
    actual_name = _set_feature_name(pattern_feat, feature_name)
    return pattern_feat, actual_name


def _draw_closed_polyline(sketch: Any, tg: Any, points_mm: Sequence[tuple[float, float]]) -> int:
    """Draw a closed polyline in mm (converted mm -> cm) connecting consecutive SketchPoints."""
    lines = sketch.SketchLines
    count = len(points_mm)
    if count < 3:
        raise ValueError("Closed polyline requires at least 3 vertices.")
    prev_end_pt: Any = None
    first_start_pt: Any = None
    created = 0
    for idx in range(count):
        x1, y1 = points_mm[idx]
        x2, y2 = points_mm[(idx + 1) % count]
        start_arg = prev_end_pt if prev_end_pt is not None else _pt2d_cm(tg, x1, y1)
        end_arg = first_start_pt if (idx == count - 1 and first_start_pt is not None) else _pt2d_cm(tg, x2, y2)
        seg = lines.AddByTwoPoints(start_arg, end_arg)
        if seg is None:
            raise RuntimeError(f"Failed to create sketch segment {idx + 1}/{count}.")
        if first_start_pt is None:
            first_start_pt = getattr(seg, "StartSketchPoint", None)
        prev_end_pt = getattr(seg, "EndSketchPoint", None)
        created += 1
    return created


def _sketch_point_xy_cm(pt: Any) -> tuple[float, float] | None:
    """Return ``(x_cm, y_cm)`` for a ``SketchPoint`` (via ``.Geometry``) or ``Point2d``."""
    geom = getattr(pt, "Geometry", None)
    src = geom if geom is not None else pt
    x = getattr(src, "X", None)
    y = getattr(src, "Y", None)
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return float(x), float(y)
    return None


def _spline_endpoint(spline: Any, *, is_end: bool, fallback: Any) -> Any:
    """Extract the shared ``SketchPoint`` at the start or end of a ``SketchSpline``."""
    attr = "EndSketchPoint" if is_end else "StartSketchPoint"
    pt = getattr(spline, attr, None)
    if pt is not None:
        return pt
    fit_point_fn = getattr(spline, "FitPoint", None)
    if callable(fit_point_fn):
        try:
            idx = int(getattr(spline, "FitPointCount", 0) or 0) if is_end else 1
            if idx >= 1:
                fp = fit_point_fn(idx)
                if fp is not None:
                    return fp
        except Exception:
            pass
    return fallback


def _match_arc_endpoints(
    arc: Any,
    target_a_mm: tuple[float, float],
    target_b_mm: tuple[float, float],
    tg: Any,
) -> tuple[Any, Any]:
    """Return ``(sketch_pt_a, sketch_pt_b)`` matched geometrically to ``target_a_mm`` / ``target_b_mm``.

    Inventor normalizes ``SketchArc`` orientation counter-clockwise regardless of ``AddByThreePoints``
    argument order; matching ``StartSketchPoint`` / ``EndSketchPoint`` by sheet coordinates ensures
    subsequent lines attach to the exact shared ``SketchPoint`` without creating self-intersecting loops.
    """
    sp = getattr(arc, "StartSketchPoint", None)
    ep = getattr(arc, "EndSketchPoint", None)
    if sp is not None and ep is not None:
        sp_xy = _sketch_point_xy_cm(sp)
        ep_xy = _sketch_point_xy_cm(ep)
        if sp_xy is not None and ep_xy is not None:
            ta_cm = (mm_to_cm(target_a_mm[0]), mm_to_cm(target_a_mm[1]))
            tb_cm = (mm_to_cm(target_b_mm[0]), mm_to_cm(target_b_mm[1]))
            direct_cost = math.dist(sp_xy, ta_cm) + math.dist(ep_xy, tb_cm)
            swapped_cost = math.dist(sp_xy, tb_cm) + math.dist(ep_xy, ta_cm)
            return (sp, ep) if direct_cost <= swapped_cost else (ep, sp)
        return sp, ep
    return (
        sp or _pt2d_cm(tg, *target_a_mm),
        ep or _pt2d_cm(tg, *target_b_mm),
    )


def _draw_spline_or_polyline(
    app: Any,
    sketch: Any,
    tg: Any,
    points_mm: Sequence[tuple[float, float]],
) -> tuple[Any, Any, str]:
    """Draw a smooth SketchSpline through points_mm (converted mm -> cm), falling back to SketchLines.

    Returns ``(start_endpoint_or_pt2d, end_endpoint_or_pt2d, entity_kind)``.
    """
    splines = getattr(sketch, "SketchSplines", None)
    if splines is not None and callable(getattr(splines, "Add", None)) and len(points_mm) >= 3:
        fit_pts = app.TransientObjects.CreateObjectCollection()
        for px, py in points_mm:
            fit_pts.Add(_pt2d_cm(tg, px, py))
        spline = splines.Add(fit_pts, int(SplineFitMethodEnum.kSmoothSplineFit))
        if spline is not None:
            return (
                _spline_endpoint(spline, is_end=False, fallback=_pt2d_cm(tg, *points_mm[0])),
                _spline_endpoint(spline, is_end=True, fallback=_pt2d_cm(tg, *points_mm[-1])),
                "sketch_spline",
            )

    lines = sketch.SketchLines
    first_pt = None
    prev_pt = None
    for idx in range(len(points_mm) - 1):
        start_arg = prev_pt if prev_pt is not None else _pt2d_cm(tg, *points_mm[idx])
        end_arg = _pt2d_cm(tg, *points_mm[idx + 1])
        seg = lines.AddByTwoPoints(start_arg, end_arg)
        if seg is None:
            raise RuntimeError("Failed to create flank chord line segment.")
        if first_pt is None:
            first_pt = getattr(seg, "StartSketchPoint", None)
        prev_pt = getattr(seg, "EndSketchPoint", None)
    return (
        first_pt or _pt2d_cm(tg, *points_mm[0]),
        prev_pt or _pt2d_cm(tg, *points_mm[-1]),
        "sketch_lines",
    )


def _add_hub_bore_keyway_features(
    app: Any,
    comp_def: Any,
    sketch_plane: Any,
    *,
    bore_diameter_mm: float,
    hub_diameter_mm: float,
    hub_length_mm: float,
    base_thickness_mm: float,
    keyway_info: dict[str, Any] | None,
    prefix: str,
) -> list[dict[str, Any]]:
    """Optionally add hub boss, central bore cut, and parallel keyway cut in Inventor COM."""
    sketch_plane = _unwrap_com_entity(sketch_plane, kind="WorkPlane")
    tg = app.TransientGeometry
    added: list[dict[str, Any]] = []

    if hub_diameter_mm > 0.0 and hub_length_mm > 0.0:
        hub_sketch = comp_def.Sketches.Add(sketch_plane)
        hub_sketch.Name = f"{prefix}_HubSketch"
        # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
        hub_sketch.SketchCircles.AddByCenterRadius(
            _pt2d_cm(tg, 0.0, 0.0),
            mm_to_cm(hub_diameter_mm / 2.0),
        )
        total_hub_len_mm = max(hub_length_mm, base_thickness_mm)
        _, hub_name = _extrude_sketch_profile(
            comp_def,
            hub_sketch,
            total_hub_len_mm,
            operation=int(PartFeatureOperationEnum.kJoinOperation),
            direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
            feature_name=f"{prefix}_Hub",
        )
        added.append(
            {
                "kind": "hub",
                "feature_name": hub_name,
                "hub_diameter_mm": _round(hub_diameter_mm, 4),
                "hub_length_mm": _round(total_hub_len_mm, 4),
            }
        )

    if bore_diameter_mm > 0.0:
        bore_sketch = comp_def.Sketches.Add(sketch_plane)
        bore_sketch.Name = f"{prefix}_BoreSketch"
        # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
        bore_sketch.SketchCircles.AddByCenterRadius(
            _pt2d_cm(tg, 0.0, 0.0),
            mm_to_cm(bore_diameter_mm / 2.0),
        )
        _, bore_name = _extrude_sketch_profile(
            comp_def,
            bore_sketch,
            None,
            operation=int(PartFeatureOperationEnum.kCutOperation),
            direction=int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
            through_all=True,
            feature_name=f"{prefix}_Bore",
        )
        added.append(
            {
                "kind": "bore",
                "feature_name": bore_name,
                "bore_diameter_mm": _round(bore_diameter_mm, 4),
            }
        )

    if keyway_info is not None:
        kw_w = float(keyway_info["width_mm"])
        kw_d = float(keyway_info["depth_mm"])
        bore_r = bore_diameter_mm / 2.0
        # Place rectangular keyway slot along +Y from y=0 (overlapping bore) to y = bore_r + t2
        kw_sketch = comp_def.Sketches.Add(sketch_plane)
        kw_sketch.Name = f"{prefix}_KeywaySketch"
        p1 = _pt2d_cm(tg, -kw_w / 2.0, 0.0)
        p2 = _pt2d_cm(tg, kw_w / 2.0, bore_r + kw_d)
        kw_sketch.SketchLines.AddAsTwoPointRectangle(p1, p2)
        _, kw_name = _extrude_sketch_profile(
            comp_def,
            kw_sketch,
            None,
            operation=int(PartFeatureOperationEnum.kCutOperation),
            direction=int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
            through_all=True,
            feature_name=f"{prefix}_Keyway",
        )
        added.append(
            {
                "kind": "keyway",
                "feature_name": kw_name,
                "width_mm": _round(kw_w, 4),
                "depth_mm": _round(kw_d, 4),
                "source": keyway_info.get("source"),
            }
        )

    return added


# ===========================================================================
# 1. SPUR GEAR (sw_gear.py + standard_parts_geometry.py 1:1 Parity)
# ===========================================================================


@dataclass(frozen=True)
class SpurGearSpec:
    """Standard external involute spur gear input specification (all dimensions in mm/deg)."""

    module_mm: float
    teeth: int
    face_width_mm: float
    pressure_angle_deg: float = 20.0
    bore_diameter_mm: float = 0.0
    profile_shift_coeff: float = 0.0
    addendum_coeff: float = 1.0
    dedendum_coeff: float = 1.25
    hub_diameter_mm: float = 0.0
    hub_length_mm: float = 0.0
    keyway: bool = False
    keyway_width_mm: float | None = None
    keyway_depth_mm: float | None = None
    involute_segments: int = 12
    tip_arc_segments: int = 4
    root_arc_segments: int = 5
    build_strategy: str = "circular_pattern"


@dataclass(frozen=True)
class SpurGearGeometry:
    """Validated analytical dimensions and closed CCW involute profile for an external spur gear."""

    spec: SpurGearSpec
    pitch_diameter_mm: float
    base_diameter_mm: float
    tip_diameter_mm: float
    outside_diameter_mm: float
    root_diameter_mm: float
    circular_pitch_mm: float
    tooth_thickness_at_pitch_mm: float
    minimum_teeth_without_undercut: int
    undercut_risk: bool
    is_pointed: bool
    outline_points_mm: tuple[tuple[float, float], ...]
    single_tooth_left_flank_mm: tuple[tuple[float, float], ...]
    single_tooth_right_flank_mm: tuple[tuple[float, float], ...]
    single_tooth_tip_mid_mm: tuple[float, float]
    single_tooth_root_left_mm: tuple[float, float]
    single_tooth_root_right_mm: tuple[float, float]
    keyway_info: dict[str, Any] | None = None
    stv_span: dict[str, Any] | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def evidence(self) -> dict[str, Any]:
        """Return JSON-serializable input, analytical gear dimensions, and approximation notices."""
        payload: dict[str, Any] = {
            "gear_type": "standard_external_spur_involute",
            "input": asdict(self.spec),
            "pitch_diameter_mm": _round(self.pitch_diameter_mm, 6),
            "tip_diameter_mm": _round(self.tip_diameter_mm, 6),
            "outside_diameter_mm": _round(self.outside_diameter_mm, 6),
            "root_diameter_mm": _round(self.root_diameter_mm, 6),
            "base_diameter_mm": _round(self.base_diameter_mm, 6),
            "circular_pitch_mm": _round(self.circular_pitch_mm, 6),
            "tooth_thickness_at_pitch_mm": _round(self.tooth_thickness_at_pitch_mm, 6),
            "dimensions_mm": {
                "pitch_diameter": _round(self.pitch_diameter_mm, 6),
                "base_diameter": _round(self.base_diameter_mm, 6),
                "tip_diameter": _round(self.tip_diameter_mm, 6),
                "outside_diameter": _round(self.outside_diameter_mm, 6),
                "root_diameter": _round(self.root_diameter_mm, 6),
                "circular_pitch": _round(self.circular_pitch_mm, 6),
                "tooth_thickness_at_pitch": _round(self.tooth_thickness_at_pitch_mm, 6),
                "face_width": _round(self.spec.face_width_mm, 6),
                "bore_diameter": _round(self.spec.bore_diameter_mm, 6),
                "hub_diameter": _round(self.spec.hub_diameter_mm, 6),
                "hub_length": _round(self.spec.hub_length_mm, 6),
            },
            "profile": {
                "curve": "involute_of_base_circle",
                "addendum_coefficient": float(self.spec.addendum_coeff),
                "dedendum_coefficient": float(self.spec.dedendum_coeff),
                "profile_shift_coefficient": float(self.spec.profile_shift_coeff),
                "root_form": "radial_transition_plus_root_arc",
                "involute_segments_per_flank": int(self.spec.involute_segments),
                "outline_segment_count": len(self.outline_points_mm),
                "is_pointed": bool(self.is_pointed),
                "closed_ccw": polygon_is_closed_ccw(self.outline_points_mm),
            },
            "minimum_teeth_without_undercut": self.minimum_teeth_without_undercut,
            "undercut_risk": self.undercut_risk,
            "warnings": list(self.warnings),
        }
        if self.keyway_info is not None:
            payload["keyway"] = self.keyway_info
        if self.stv_span is not None:
            payload["stv_span_measurement"] = self.stv_span
        return payload


def calculate_gear_center_distance(
    module_mm: float,
    teeth_1: int,
    teeth_2: int,
    *,
    profile_shift_1: float = 0.0,
    profile_shift_2: float = 0.0,
    pressure_angle_deg: float = 20.0,
    internal: bool = False,
) -> dict[str, Any]:
    """Calculate standard and profile-shifted center distance for a mating spur gear pair (mm)."""
    m = _positive("module_mm", module_mm)
    z1 = _integer("teeth_1", teeth_1, 6, 300)
    z2 = _integer("teeth_2", teeth_2, 6, 300)
    x1 = _finite("profile_shift_1", profile_shift_1)
    x2 = _finite("profile_shift_2", profile_shift_2)
    alpha_deg = _finite("pressure_angle_deg", pressure_angle_deg)
    if not (10.0 <= alpha_deg <= 35.0):
        raise ValueError("pressure_angle_deg must be within 10..35 degrees")

    alpha = deg_to_rad(alpha_deg)
    if internal:
        if z2 <= z1:
            raise ValueError("For internal meshing, teeth_2 (ring gear) must exceed teeth_1 (pinion).")
        a_std = m * (z2 - z1) / 2.0
        inv_aw = involute(alpha) + 2.0 * (x2 - x1) * math.tan(alpha) / (z2 - z1)
    else:
        a_std = m * (z1 + z2) / 2.0
        inv_aw = involute(alpha) + 2.0 * (x1 + x2) * math.tan(alpha) / (z1 + z2)

    # Solve inv(alpha_w) = inv_aw via bounded Newton-Raphson when shifted
    if abs(x1) < 1e-12 and abs(x2) < 1e-12:
        alpha_w = alpha
        a_working = a_std
    else:
        if inv_aw < 0.0:
            raise ValueError("Profile shift yields negative working involute angle.")
        aw = max(0.05, alpha)
        for _ in range(30):
            f_val = involute(aw) - inv_aw
            df_val = math.tan(aw) ** 2
            if abs(df_val) < 1e-12:
                break
            step = f_val / df_val
            aw = max(1e-4, min(math.pi / 2.0 - 1e-4, aw - step))
            if abs(step) < 1e-12:
                break
        alpha_w = aw
        a_working = a_std * math.cos(alpha) / math.cos(alpha_w)

    return {
        "module_mm": _round(m, 6),
        "teeth_1": z1,
        "teeth_2": z2,
        "gear_ratio": _round(z2 / z1, 6),
        "standard_center_distance_mm": _round(a_std, 6),
        "working_center_distance_mm": _round(a_working, 6),
        "working_pressure_angle_deg": _round(rad_to_deg(alpha_w), 6),
        "pitch_diameter_1_mm": _round(m * z1, 6),
        "pitch_diameter_2_mm": _round(m * z2, 6),
        "internal": bool(internal),
    }


def calculate_external_spur_gear(
    spec: SpurGearSpec,
    *,
    include_stv_checks: bool = True,
    standards_root: Path | None = None,
) -> SpurGearGeometry:
    """Calculate analytical dimensions and closed CCW involute profile for an external spur gear.

    Matches ``sw_gear.py`` and ``standard_parts_geometry.py`` formulas:
    ``d = m * z``, ``db = d * cos(alpha)``, ``da = d + 2*m*(ha + x)``,
    ``df = d - 2*m*(hf - x)``, ``p = pi * m``, ``s = pi*m/2 + 2*x*m*tan(alpha)``.
    """
    module_mm = _positive("module_mm", spec.module_mm)
    face_width_mm = _positive("face_width_mm", spec.face_width_mm)
    teeth = _integer("teeth", spec.teeth, 6, 300)
    pressure_angle_deg = _finite("pressure_angle_deg", spec.pressure_angle_deg)
    if not (10.0 <= pressure_angle_deg <= 35.0):
        raise ValueError("Pressure angle must be within 10..35 degrees")
    bore_diameter_mm = _non_negative("bore_diameter_mm", spec.bore_diameter_mm)
    hub_diameter_mm = _non_negative("hub_diameter_mm", spec.hub_diameter_mm)
    hub_length_mm = _non_negative("hub_length_mm", spec.hub_length_mm)
    x_shift = _finite("profile_shift_coeff", spec.profile_shift_coeff)
    ha = _positive("addendum_coeff", spec.addendum_coeff)
    hf = _positive("dedendum_coeff", spec.dedendum_coeff)
    inv_segs = _integer("involute_segments", spec.involute_segments, 4, 64)
    tip_segs = _integer("tip_arc_segments", spec.tip_arc_segments, 2, 32)
    root_segs = _integer("root_arc_segments", spec.root_arc_segments, 2, 32)
    strategy = str(spec.build_strategy or "circular_pattern").strip().lower()
    if strategy not in {"circular_pattern", "full_profile"}:
        raise ValueError("build_strategy must be 'circular_pattern' or 'full_profile'")

    alpha = deg_to_rad(pressure_angle_deg)
    pitch_radius_mm = module_mm * teeth / 2.0
    base_radius_mm = pitch_radius_mm * math.cos(alpha)
    outside_radius_mm = pitch_radius_mm + module_mm * (ha + x_shift)
    root_radius_mm = pitch_radius_mm - module_mm * (hf - x_shift)

    if root_radius_mm <= 0.0:
        raise ValueError("Root circle radius is non-positive; increase teeth count or adjust tooth system")
    if outside_radius_mm <= base_radius_mm:
        raise ValueError("Tip circle is not above base circle; cannot generate valid involute tooth profile")
    if bore_diameter_mm >= 2.0 * root_radius_mm:
        raise ValueError("Bore diameter must be smaller than root circle diameter")
    if hub_diameter_mm > 0.0:
        if bore_diameter_mm > 0.0 and hub_diameter_mm <= bore_diameter_mm:
            raise ValueError("Hub diameter must exceed bore diameter")
        if hub_diameter_mm >= 2.0 * root_radius_mm:
            raise ValueError("Hub diameter must be smaller than root circle diameter")

    keyway_info = _resolve_keyway_dimensions(
        bore_diameter_mm,
        bool(spec.keyway),
        spec.keyway_width_mm,
        spec.keyway_depth_mm,
        standards_root=standards_root,
    )
    if keyway_info is not None:
        max_kw_radius = bore_diameter_mm / 2.0 + float(keyway_info["depth_mm"])
        limiting_radius = (hub_diameter_mm / 2.0) if hub_diameter_mm > 0.0 else root_radius_mm
        if max_kw_radius >= limiting_radius:
            raise ValueError(
                f"Keyway outer radius ({max_kw_radius:.3f} mm) reaches or exceeds limiting radius ({limiting_radius:.3f} mm)."
            )

    pitch_angle = 2.0 * math.pi / teeth
    pitch_inv = _involute_param(math.tan(alpha))
    base_half_angle = math.pi / (2.0 * teeth) + 2.0 * x_shift * math.tan(alpha) / teeth + pitch_inv
    start_radius_mm = max(root_radius_mm, base_radius_mm)
    start_t = math.sqrt(max(0.0, (start_radius_mm / base_radius_mm) ** 2 - 1.0))
    tip_t = math.sqrt(max(0.0, (outside_radius_mm / base_radius_mm) ** 2 - 1.0))
    start_half_angle = base_half_angle - _involute_param(start_t)
    tip_half_angle = base_half_angle - _involute_param(tip_t)

    is_pointed = tip_half_angle <= 1e-6
    if tip_half_angle <= 0.0:
        raise ValueError(
            "Tip thickness degenerates to zero; this parameter combination requires profile shift or another tooth system"
        )
    if pitch_angle - 2.0 * start_half_angle <= 0.0:
        raise ValueError("Adjacent root profiles intersect; invalid parameter combination for standard tooth form")

    estimated_segments = teeth * (2 * (inv_segs + 1) + tip_segs + root_segs + 2)
    if strategy == "full_profile" and estimated_segments > 12_000:
        raise ValueError(
            "Discretized full_profile exceeds 12000 segments; use build_strategy='circular_pattern' or reduce sampling"
        )

    # Single tooth geometry centered at angle 0 (used by circular_pattern strategy)
    left_flank_mm: list[tuple[float, float]] = []
    right_flank_mm: list[tuple[float, float]] = []
    for idx in range(inv_segs + 1):
        ratio = idx / inv_segs
        param = start_t + (tip_t - start_t) * ratio
        r_mm = base_radius_mm * math.sqrt(1.0 + param * param)
        half_ang = base_half_angle - _involute_param(param)
        left_flank_mm.append(_polar_xy(r_mm, -half_ang))
        right_flank_mm.append(_polar_xy(r_mm, +half_ang))

    root_left_mm = _polar_xy(root_radius_mm, -start_half_angle)
    root_right_mm = _polar_xy(root_radius_mm, +start_half_angle)
    tip_mid_mm = _polar_xy(outside_radius_mm, 0.0)

    # Full closed CCW outline points in mm (exact sw_gear.py parity)
    outline_mm: list[tuple[float, float]] = []
    for tooth_idx in range(teeth):
        center = tooth_idx * pitch_angle
        left_start_ang = center - start_half_angle
        right_start_ang = center + start_half_angle

        if root_radius_mm < start_radius_mm:
            _append_unique(outline_mm, _polar_xy(root_radius_mm, left_start_ang))

        for idx in range(inv_segs + 1):
            ratio = idx / inv_segs
            param = start_t + (tip_t - start_t) * ratio
            r_mm = base_radius_mm * math.sqrt(1.0 + param * param)
            half_ang = base_half_angle - _involute_param(param)
            _append_unique(outline_mm, _polar_xy(r_mm, center - half_ang))

        for ang in _sample_interior_angles(center - tip_half_angle, center + tip_half_angle, tip_segs):
            _append_unique(outline_mm, _polar_xy(outside_radius_mm, ang))

        for idx in range(inv_segs, -1, -1):
            ratio = idx / inv_segs
            param = start_t + (tip_t - start_t) * ratio
            r_mm = base_radius_mm * math.sqrt(1.0 + param * param)
            half_ang = base_half_angle - _involute_param(param)
            _append_unique(outline_mm, _polar_xy(r_mm, center + half_ang))

        if root_radius_mm < start_radius_mm:
            _append_unique(outline_mm, _polar_xy(root_radius_mm, right_start_ang))

        next_left_ang = center + pitch_angle - start_half_angle
        for ang in _sample_interior_angles(right_start_ang, next_left_ang, root_segs):
            _append_unique(outline_mm, _polar_xy(root_radius_mm, ang))

    if len(outline_mm) < teeth * 8 or not polygon_is_closed_ccw(outline_mm):
        raise RuntimeError("Generated tooth profile orientation or point count is invalid")

    min_teeth = math.ceil(2.0 / (math.sin(alpha) ** 2))
    undercut_risk = (teeth < min_teeth) and (x_shift <= 0.0)
    warnings: list[str] = [
        "Root uses radial transitions and root arcs, which is not equivalent to an exact hob-generated trochoid root fillet.",
        "Backlash, tip relief, lead crowning, gear accuracy grade tolerances (TCVN 1067-84), material, and AGMA/ISO strength checks are not embedded in the solid.",
    ]
    if undercut_risk:
        warnings.append(
            f"Teeth count {teeth} is below theoretical undercut minimum {min_teeth} for pressure angle {pressure_angle_deg:g} deg; undercut risk exists."
        )

    stv_span: dict[str, Any] | None = None
    if include_stv_checks:
        mod_check = lookup_stv_standard_modules(standards_root=standards_root)
        if mod_check.get("found"):
            s1 = mod_check["series_1"]
            s2 = mod_check["series_2"]
            in_s1 = any(math.isclose(module_mm, v, abs_tol=1e-6) for v in s1)
            in_s2 = any(math.isclose(module_mm, v, abs_tol=1e-6) for v in s2)
            if not (in_s1 or in_s2):
                warnings.append(
                    f"Module m={module_mm:g} mm is not in TCVN 2257-77 Series 1 or Series 2 (STV C07); confirm tooling availability."
                )
            elif in_s2 and not in_s1:
                warnings.append(
                    f"Module m={module_mm:g} mm is TCVN 2257-77 Series 2; Series 1 modules are preferred per STV C07."
                )
        stv_span = lookup_stv_gear_span_measurement(
            module_mm,
            teeth,
            profile_shift_coeff=x_shift,
            pressure_angle_deg=pressure_angle_deg,
            standards_root=standards_root,
        )

    return SpurGearGeometry(
        spec=spec,
        pitch_diameter_mm=2.0 * pitch_radius_mm,
        base_diameter_mm=2.0 * base_radius_mm,
        tip_diameter_mm=2.0 * outside_radius_mm,
        outside_diameter_mm=2.0 * outside_radius_mm,
        root_diameter_mm=2.0 * root_radius_mm,
        circular_pitch_mm=math.pi * module_mm,
        tooth_thickness_at_pitch_mm=math.pi * module_mm / 2.0 + 2.0 * x_shift * module_mm * math.tan(alpha),
        minimum_teeth_without_undercut=min_teeth,
        undercut_risk=undercut_risk,
        is_pointed=is_pointed,
        outline_points_mm=tuple(outline_mm),
        single_tooth_left_flank_mm=tuple(left_flank_mm),
        single_tooth_right_flank_mm=tuple(right_flank_mm),
        single_tooth_tip_mid_mm=tip_mid_mm,
        single_tooth_root_left_mm=root_left_mm,
        single_tooth_root_right_mm=root_right_mm,
        keyway_info=keyway_info,
        stv_span=stv_span,
        warnings=tuple(warnings),
    )


def create_spur_gear(
    app: Any,
    spec: SpurGearSpec,
    *,
    doc: Any = None,
    plane_name: str = "XY Plane",
    create_new_part: bool = False,
    output_path: str | Path | None = None,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a headless native Inventor 2021 involute spur gear on a PartDocument (.ipt).

    Uses ``PlanarSketch`` (``SketchSplines`` / ``SketchArcs`` / ``SketchLines``),
    ``ExtrudeFeatures``, and ``CircularPatternFeatures`` (default ``circular_pattern`` strategy)
    or single-pass full-profile extrusion (``full_profile`` strategy), converting all external
    MMGS ``mm``/``deg`` values to Inventor internal ``cm``/``rad``.
    """
    geometry = calculate_external_spur_gear(spec)
    evidence = geometry.evidence()

    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "dry_run": True,
            "part_type": "spur_gear",
            "plane_name": plane_name,
            "build_strategy": spec.build_strategy,
            **evidence,
        }

    part_doc, created_new = _ensure_part_document(app, doc, create_new_part=create_new_part)
    comp_def = part_doc.ComponentDefinition
    sketch_plane = _resolve_raw_sketch_plane(comp_def, plane_name)
    tg = app.TransientGeometry
    prefix = f"SpurGear_m{spec.module_mm:g}_z{spec.teeth}"
    strategy = str(spec.build_strategy or "circular_pattern").strip().lower()
    created_features: list[dict[str, Any]] = []
    flank_entity_kind = "sketch_spline"

    with silent_operation(app), inventor_transaction(app, part_doc, f"Create {prefix}"):
        if strategy == "circular_pattern":
            # 1. Base root cylinder blank (extruded by face_width_mm -> mm_to_cm)
            root_sketch = comp_def.Sketches.Add(sketch_plane)
            root_sketch.Name = f"{prefix}_RootBlankSketch"
            root_r_mm = geometry.root_diameter_mm / 2.0
            # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
            root_sketch.SketchCircles.AddByCenterRadius(
                _pt2d_cm(tg, 0.0, 0.0),
                mm_to_cm(root_r_mm),
            )
            root_feat, root_name = _extrude_sketch_profile(
                comp_def,
                root_sketch,
                spec.face_width_mm,
                operation=int(PartFeatureOperationEnum.kJoinOperation),
                direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                feature_name=f"{prefix}_RootBlank",
            )
            created_features.append({"kind": "root_blank", "feature_name": root_name})

            # 2. Single involute tooth profile sketch (left involute spline + tip arc + right involute spline + root arc)
            tooth_sketch = comp_def.Sketches.Add(sketch_plane)
            tooth_sketch.Name = f"{prefix}_SingleToothSketch"
            left_pts = list(geometry.single_tooth_left_flank_mm)
            right_pts = list(geometry.single_tooth_right_flank_mm)
            # Slightly overlap into root blank so boolean Join is watertight while staying strictly < root_r
            raw_overlap_r = max(
                root_r_mm - min(0.25 * spec.module_mm, 0.5),
                (spec.bore_diameter_mm / 2.0 + 0.5) if spec.bore_diameter_mm > 0 else root_r_mm * 0.45,
            )
            overlap_r_mm = min(raw_overlap_r, max(root_r_mm - 0.05, root_r_mm * 0.95))
            ang_l = math.atan2(geometry.single_tooth_root_left_mm[1], geometry.single_tooth_root_left_mm[0])
            ang_r = math.atan2(geometry.single_tooth_root_right_mm[1], geometry.single_tooth_root_right_mm[0])
            inner_left_mm = _polar_xy(overlap_r_mm, ang_l)
            inner_right_mm = _polar_xy(overlap_r_mm, ang_r)

            l_start, l_tip, flank_entity_kind = _draw_spline_or_polyline(app, tooth_sketch, tg, left_pts)
            r_start, r_tip, _ = _draw_spline_or_polyline(app, tooth_sketch, tg, right_pts)

            # Tip arc via SketchArcs.AddByThreePoints sharing exact SketchPoint endpoints (l_tip, r_tip)
            arcs = getattr(tooth_sketch, "SketchArcs", None)
            if arcs is not None and callable(getattr(arcs, "AddByThreePoints", None)):
                arcs.AddByThreePoints(l_tip, _pt2d_cm(tg, *geometry.single_tooth_tip_mid_mm), r_tip)
            elif arcs is not None and callable(getattr(arcs, "AddByCenterStartEndPoint", None)):
                arcs.AddByCenterStartEndPoint(_pt2d_cm(tg, 0.0, 0.0), l_tip, r_tip, True)
            else:
                tooth_sketch.SketchLines.AddByTwoPoints(l_tip, r_tip)

            # Radial transitions into overlap root + closing chord inside root blank (stitched via SketchPoints)
            l_root_seg = tooth_sketch.SketchLines.AddByTwoPoints(l_start, _pt2d_cm(tg, *inner_left_mm))
            r_root_seg = tooth_sketch.SketchLines.AddByTwoPoints(r_start, _pt2d_cm(tg, *inner_right_mm))
            l_in_pt = getattr(l_root_seg, "EndSketchPoint", None) or _pt2d_cm(tg, *inner_left_mm)
            r_in_pt = getattr(r_root_seg, "EndSketchPoint", None) or _pt2d_cm(tg, *inner_right_mm)
            tooth_sketch.SketchLines.AddByTwoPoints(l_in_pt, r_in_pt)

            tooth_feat, tooth_name = _extrude_sketch_profile(
                comp_def,
                tooth_sketch,
                spec.face_width_mm,
                operation=int(PartFeatureOperationEnum.kJoinOperation),
                direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                feature_name=f"{prefix}_SeedTooth",
            )
            created_features.append({"kind": "seed_tooth", "feature_name": tooth_name})

            # 3. CircularPatternFeatures for all z teeth over 360 deg (deg -> rad)
            axis_entity = _normal_work_axis_for_plane(comp_def, plane_name)
            _, pat_name = _circular_pattern_feature(
                app,
                comp_def,
                tooth_feat,
                axis_entity,
                spec.teeth,
                total_angle_deg=360.0,
                feature_name=f"{prefix}_TeethPattern",
            )
            created_features.append(
                {
                    "kind": "circular_pattern",
                    "feature_name": pat_name,
                    "count": spec.teeth,
                    "angle_deg": 360.0,
                }
            )

            # 4. Optional Hub, Bore & Keyway
            created_features.extend(
                _add_hub_bore_keyway_features(
                    app,
                    comp_def,
                    sketch_plane,
                    bore_diameter_mm=spec.bore_diameter_mm,
                    hub_diameter_mm=spec.hub_diameter_mm,
                    hub_length_mm=spec.hub_length_mm,
                    base_thickness_mm=spec.face_width_mm,
                    keyway_info=geometry.keyway_info,
                    prefix=prefix,
                )
            )
            primary_feature = root_feat
            profile_entity_count = len(left_pts) + len(right_pts) + 4
        else:
            # Exact sw_gear.py full-profile strategy: closed involute polyline + optional bore
            gear_sketch = comp_def.Sketches.Add(sketch_plane)
            gear_sketch.Name = f"{prefix}_ProfileSketch"
            profile_entity_count = _draw_closed_polyline(gear_sketch, tg, geometry.outline_points_mm)
            if spec.bore_diameter_mm > 0.0 and spec.hub_diameter_mm <= 0.0 and geometry.keyway_info is None:
                # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
                gear_sketch.SketchCircles.AddByCenterRadius(
                    _pt2d_cm(tg, 0.0, 0.0),
                    mm_to_cm(spec.bore_diameter_mm / 2.0),
                )
                profile_entity_count += 1
            flank_entity_kind = "polyline_chord_approximation"
            primary_feature, gear_name = _extrude_sketch_profile(
                comp_def,
                gear_sketch,
                spec.face_width_mm,
                operation=int(PartFeatureOperationEnum.kJoinOperation),
                direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                feature_name=prefix,
            )
            created_features.append({"kind": "gear_extrude", "feature_name": gear_name})
            if spec.hub_diameter_mm > 0.0 or geometry.keyway_info is not None:
                created_features.extend(
                    _add_hub_bore_keyway_features(
                        app,
                        comp_def,
                        sketch_plane,
                        bore_diameter_mm=spec.bore_diameter_mm,
                        hub_diameter_mm=spec.hub_diameter_mm,
                        hub_length_mm=spec.hub_length_mm,
                        base_thickness_mm=spec.face_width_mm,
                        keyway_info=geometry.keyway_info,
                        prefix=prefix,
                    )
                )

    verification = _verify_surface_bodies_before_save(part_doc, comp_def, primary_feature, prefix)
    fit_active_view(app)

    save_result = None
    if output_path is not None:
        save_result = save_document_as(
            app,
            output_path,
            doc=part_doc,
            overwrite=True,
            workspace_root=workspace_root,
        )

    evidence.update(
        {
            "ok": bool(verification.get("ok", True)),
            "status": "review_required",
            "part_type": "spur_gear",
            "feature_name": prefix,
            "plane_name": plane_name,
            "build_strategy": strategy,
            "created_new_part": created_new,
            "created_features": created_features,
            "inventor_profile_entity_count": profile_entity_count,
            "inventor_flank_entity": flank_entity_kind,
            "verification": verification,
        }
    )
    if save_result is not None:
        evidence["save_result"] = save_result
    return evidence


# ===========================================================================
# 2. HELICAL SPRING (sw_spring.py + standard_parts_geometry.py 1:1 Parity)
# ===========================================================================


@dataclass(frozen=True)
class HelicalSpringSpec:
    """Helical spring specification (all dimensions in mm/deg, forces in N, modulus in MPa)."""

    wire_diameter_mm: float
    mean_diameter_mm: float | None = None
    outer_diameter_mm: float | None = None
    free_length_mm: float | None = None
    helix_height_mm: float | None = None
    total_coils: float | None = None
    turns: float | None = None
    end_type: str = "open"
    spring_type: str = "compression"
    clockwise: bool = False
    coil_mode: str = "revolution_and_height"
    shear_modulus_mpa: float | None = None
    flat_transition_angle_deg: float = 90.0
    flat_end_angle_deg: float = 270.0
    samples_per_coil: int = 36


# Parity alias matching sw_spring.py
OpenHelicalSpringSpec = HelicalSpringSpec


@dataclass(frozen=True)
class HelicalSpringGeometry:
    """Validated analytical dimensions, bounds, and helical centerline points for a helical spring."""

    spring_type: str
    wire_diameter_mm: float
    mean_diameter_mm: float
    outer_diameter_mm: float
    inner_diameter_mm: float
    free_length_mm: float
    helix_height_mm: float
    total_coils: float
    active_coils: float
    pitch_mm: float
    solid_height_mm: float
    spring_index: float
    wahl_factor: float
    centerline_length_mm: float
    ideal_volume_mm3: float
    expected_bounds_mm: tuple[float, float, float]
    end_type: str
    clockwise: bool
    right_handed: bool
    spring_rate_n_per_mm: float | None
    helix_xyz_mm: tuple[tuple[float, float, float], ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    limitations: tuple[str, ...] = field(default_factory=tuple)

    def evidence(self) -> dict[str, Any]:
        """Return JSON-serializable spring geometry and calculation evidence."""
        return {
            "spring_type": self.spring_type,
            "wire_diameter_mm": _round(self.wire_diameter_mm, 6),
            "mean_diameter_mm": _round(self.mean_diameter_mm, 6),
            "outer_diameter_mm": _round(self.outer_diameter_mm, 6),
            "inner_diameter_mm": _round(self.inner_diameter_mm, 6),
            "free_length_mm": _round(self.free_length_mm, 6),
            "helix_height_mm": _round(self.helix_height_mm, 6),
            "total_coils": _round(self.total_coils, 6),
            "active_coils": _round(self.active_coils, 6),
            "pitch_mm": _round(self.pitch_mm, 6),
            "solid_height_mm": _round(self.solid_height_mm, 6),
            "spring_index": _round(self.spring_index, 6),
            "wahl_factor": _round(self.wahl_factor, 6),
            "centerline_length_mm": _round(self.centerline_length_mm, 6),
            "ideal_volume_mm3": _round(self.ideal_volume_mm3, 6),
            "expected_bounds_mm": [_round(v, 6) for v in self.expected_bounds_mm],
            "end_type": self.end_type,
            "clockwise": self.clockwise,
            "right_handed": self.right_handed,
            "spring_rate_n_per_mm": _round(self.spring_rate_n_per_mm, 6),
            "helix_sample_count": len(self.helix_xyz_mm),
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
        }


def expected_spring_bounds_mm(
    wire_diameter_mm: float,
    mean_diameter_mm: float,
    helix_height_mm: float,
    pitch_mm: float,
) -> list[float]:
    """Expected sorted (radial, radial, axial) bounding extents for a constant-pitch circular-wire coil."""
    circumference = math.pi * float(mean_diameter_mm)
    end_axial_extent = float(wire_diameter_mm) * circumference / math.hypot(circumference, float(pitch_mm))
    radial_outer = float(mean_diameter_mm) + float(wire_diameter_mm)
    return sorted([radial_outer, radial_outer, float(helix_height_mm) + end_axial_extent])


def calculate_helical_spring(
    spec: HelicalSpringSpec,
    *,
    strict_pilot_bounds: bool = False,
) -> HelicalSpringGeometry:
    """Validate and compute helical spring geometry, pitch, solid height, Wahl factor, and spring rate.

    Matches ``sw_spring.validate_spring_spec`` and ``standard_parts_geometry.compression_spring_helix``.
    """
    d = _positive("wire_diameter_mm", spec.wire_diameter_mm)
    if spec.mean_diameter_mm is not None:
        mean_d = _positive("mean_diameter_mm", spec.mean_diameter_mm)
    elif spec.outer_diameter_mm is not None:
        od = _positive("outer_diameter_mm", spec.outer_diameter_mm)
        mean_d = od - d
        if mean_d <= 0.0:
            raise ValueError("outer_diameter_mm must be greater than wire_diameter_mm")
    else:
        raise ValueError("Specify either mean_diameter_mm or outer_diameter_mm")

    raw_length = spec.free_length_mm if spec.free_length_mm is not None else spec.helix_height_mm
    if raw_length is None:
        raise ValueError("Specify either free_length_mm or helix_height_mm")
    length = _positive("free_length_mm", raw_length)

    raw_coils = spec.total_coils if spec.total_coils is not None else spec.turns
    if raw_coils is None:
        raise ValueError("Specify either total_coils or turns")
    nt = _positive("total_coils", raw_coils)

    if not isinstance(spec.clockwise, bool):
        raise ValueError("clockwise must be a boolean")

    spring_type = str(spec.spring_type or "compression").strip().lower()
    if spring_type not in {"compression", "extension", "torsion"}:
        raise ValueError("spring_type must be 'compression', 'extension', or 'torsion'")

    end_type = str(spec.end_type or "open").strip().lower()
    if end_type not in {"open", "closed", "closed_ground"}:
        raise ValueError("end_type must be 'open', 'closed', or 'closed_ground'")

    coil_mode = str(spec.coil_mode or "revolution_and_height").strip().lower()
    if coil_mode not in {"revolution_and_height", "pitch_and_height", "pitch_and_revolution"}:
        raise ValueError("coil_mode must be 'revolution_and_height', 'pitch_and_height', or 'pitch_and_revolution'")

    if mean_d <= d:
        raise ValueError("Mean diameter must be greater than wire diameter")
    if not (0.1 <= d <= 50.0) or mean_d > 500.0 or length > 2000.0 or not (1.0 <= nt <= 100.0):
        raise ValueError(
            "Helical spring requires wire_diameter_mm in 0.1..50 mm, mean_diameter_mm <= 500 mm, "
            "free_length_mm <= 2000 mm, and total_coils in 1..100"
        )
    if strict_pilot_bounds:
        if not (1.0 <= nt <= 20.0) or mean_d < d * 4.0:
            raise ValueError("Strict spring pilot requires turns in 1..20 and mean_diameter_mm >= 4x wire_diameter_mm")

    if end_type == "closed_ground":
        active = nt - 2.0
        solid = nt * d
    elif end_type == "closed":
        active = nt - 2.0
        solid = (nt + 1.0) * d
    else:
        active = nt
        solid = (nt + 1.0) * d

    if active <= 0.0:
        raise ValueError("Active coils count is non-positive; increase total_coils (closed ends require > 2 coils)")

    pitch = length / nt
    if spring_type == "compression" and solid >= length and end_type != "open":
        raise ValueError("Solid height must be less than free_length_mm; increase free_length_mm or reduce total_coils")
    if pitch < d * 1.05:
        raise ValueError(
            f"Helix pitch ({pitch:.3f} mm) is below 1.05x wire diameter ({d:.3f} mm); adjacent coils would self-intersect"
        )
    if strict_pilot_bounds and (pitch < d * 1.25 or pitch > mean_d * 0.5):
        raise ValueError("Strict spring pilot requires pitch >= 1.25x wire diameter and <= 0.5x mean diameter")

    spring_index = mean_d / d
    wahl_factor = (
        ((4.0 * spring_index - 1.0) / (4.0 * spring_index - 4.0)) + (0.615 / spring_index)
        if spring_index > 1.0
        else math.nan
    )
    centerline_length = math.hypot(math.pi * mean_d * nt, length)
    ideal_volume = math.pi * (d / 2.0) ** 2 * centerline_length
    exp_bounds = expected_spring_bounds_mm(d, mean_d, length, pitch)

    rate: float | None = None
    if spec.shear_modulus_mpa is not None:
        g_mpa = _positive("shear_modulus_mpa", spec.shear_modulus_mpa)
        # Linear compression/extension coil rate: k = G * d^4 / (8 * D^3 * Na) [N/mm]
        rate = g_mpa * (d ** 4) / (8.0 * (mean_d ** 3) * active)

    samples = _integer("samples_per_coil", spec.samples_per_coil, 3, 360)
    if samples * nt > 20_000:
        raise ValueError("Helix sample count exceeds 20000; reduce samples_per_coil or total_coils")
    right_handed = not bool(spec.clockwise)
    winding = 1.0 if right_handed else -1.0
    total_pts = max(2, int(round(samples * nt)) + 1)
    radius_mm = mean_d / 2.0
    helix_pts: list[tuple[float, float, float]] = []
    for i in range(total_pts):
        frac = i / (total_pts - 1)
        angle = winding * 2.0 * math.pi * nt * frac
        z = length * frac
        helix_pts.append((radius_mm * math.cos(angle), radius_mm * math.sin(angle), z))

    warnings: list[str] = []
    if spring_index < 4.0 or spring_index > 12.0:
        warnings.append(
            f"Spring index C = D/d = {spring_index:.2f} is outside typical manufacturing range 4..12."
        )
    if pitch < d * 1.25:
        warnings.append(
            f"Pitch ({pitch:.3f} mm) is tight (< 1.25x wire diameter); inspect coil clearance after build."
        )

    limitations: list[str] = [
        "Material fatigue, buckling stability, stress relaxation, and manufacturing tolerances are not certified; run STV E08 / design_calc.py spring for stress verification.",
        "Spring rate and solid height are idealized linear estimates.",
    ]
    if end_type == "open":
        limitations.append("Open-end constant-pitch coil; end coils are not closed or ground.")
    elif end_type == "closed_ground":
        limitations.append(
            "Native Inventor CoilFeature flat-end transition approximates closed ends; flat-face grinding cut is not automatically applied unless post-machined."
        )
    if spring_type in {"extension", "torsion"}:
        limitations.append(
            f"Generated native CoilFeature represents the main helical coil body only; {spring_type} end hooks/legs are not auto-generated."
        )

    return HelicalSpringGeometry(
        spring_type=spring_type,
        wire_diameter_mm=d,
        mean_diameter_mm=mean_d,
        outer_diameter_mm=mean_d + d,
        inner_diameter_mm=mean_d - d,
        free_length_mm=length,
        helix_height_mm=length,
        total_coils=nt,
        active_coils=active,
        pitch_mm=pitch,
        solid_height_mm=solid,
        spring_index=spring_index,
        wahl_factor=wahl_factor,
        centerline_length_mm=centerline_length,
        ideal_volume_mm3=ideal_volume,
        expected_bounds_mm=(exp_bounds[0], exp_bounds[1], exp_bounds[2]),
        end_type=end_type,
        clockwise=bool(spec.clockwise),
        right_handed=right_handed,
        spring_rate_n_per_mm=rate,
        helix_xyz_mm=tuple(helix_pts),
        warnings=tuple(warnings),
        limitations=tuple(limitations),
    )


def _readback_coil_feature(coil_feat: Any) -> dict[str, Any]:
    """Read back verified CoilFeature properties and CoilExtent dimensions (cm -> mm)."""
    info: dict[str, Any] = {
        "name": str(getattr(coil_feat, "Name", "") or ""),
        "clockwise_rotation": bool(getattr(coil_feat, "ClockwiseRotation", False)),
        "flat_start_type": bool(getattr(coil_feat, "FlatStartType", False)),
        "flat_end_type": bool(getattr(coil_feat, "FlatEndType", False)),
    }
    extent = getattr(coil_feat, "Extent", None)
    if extent is not None:
        for attr, out_key, is_length in (
            ("Height", "height_mm", True),
            ("Pitch", "pitch_mm", True),
            ("Revolution", "revolutions", False),
        ):
            param = getattr(extent, attr, None)
            if param is None:
                continue
            raw_val = getattr(param, "Value", param)
            try:
                num = float(raw_val)
            except (TypeError, ValueError):
                continue
            if is_length:
                # Explicit unit conversion: Inventor internal cm -> external MMGS mm
                info[out_key] = _round(cm_to_mm(num), 6)
            else:
                info[out_key] = _round(num, 6)
    return info


def create_helical_spring(
    app: Any,
    spec: HelicalSpringSpec,
    *,
    doc: Any = None,
    plane_name: str = "XZ Plane",
    create_new_part: bool = False,
    require_empty: bool = False,
    output_path: str | Path | None = None,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Create a headless native Inventor 2021 helical spring via ``CoilFeatures``.

    Draws a circular wire cross-section offset at ``mean_diameter_mm / 2`` and a coplanar
    construction centerline axis in the same ``PlanarSketch``, then invokes TypeLib-verified
    ``CoilFeatures.AddByRevolutionAndHeight`` (or ``AddByPitchAndHeight`` /
    ``AddByPitchAndRevolution``) converting ``mm -> cm`` and ``deg -> rad``.
    """
    geometry = calculate_helical_spring(spec)
    evidence = geometry.evidence()

    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "dry_run": True,
            "part_type": "helical_spring",
            "plane_name": plane_name,
            "coil_mode": spec.coil_mode,
            **evidence,
        }

    part_doc, created_new = _ensure_part_document(
        app,
        doc,
        create_new_part=create_new_part,
        require_empty=require_empty,
    )
    comp_def = part_doc.ComponentDefinition
    sketch_plane = _resolve_raw_sketch_plane(comp_def, plane_name)
    tg = app.TransientGeometry
    feature_name = f"HelicalSpring_d{geometry.wire_diameter_mm:g}_D{geometry.mean_diameter_mm:g}_n{geometry.total_coils:g}"
    coil_mode = str(spec.coil_mode or "revolution_and_height").strip().lower()
    flat_ends = geometry.end_type in {"closed", "closed_ground"}

    with silent_operation(app), inventor_transaction(app, part_doc, f"Create {feature_name}"):
        coil_sketch = comp_def.Sketches.Add(sketch_plane)
        coil_sketch.Name = f"{feature_name}_ProfileSketch"

        # 1. Circular wire cross-section at radial offset R = mean_diameter_mm / 2
        # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
        wire_center = _pt2d_cm(tg, geometry.mean_diameter_mm / 2.0, 0.0)
        wire_radius_cm = mm_to_cm(geometry.wire_diameter_mm / 2.0)
        circle = coil_sketch.SketchCircles.AddByCenterRadius(wire_center, wire_radius_cm)
        if circle is None:
            raise RuntimeError("Failed to create spring wire cross-section SketchCircle.")

        # 2. Coplanar construction centerline axis along sketch Y (0, 0) -> (0, height)
        # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
        axis_line = coil_sketch.SketchLines.AddByTwoPoints(
            _pt2d_cm(tg, 0.0, 0.0),
            _pt2d_cm(tg, 0.0, geometry.helix_height_mm),
        )
        if axis_line is None:
            raise RuntimeError("Failed to create spring coil centerline SketchLine.")
        try:
            axis_line.Centerline = True
        except Exception:
            try:
                axis_line.Construction = True
            except Exception:
                pass

        profile = coil_sketch.Profiles.AddForSolid()
        if profile is None:
            raise RuntimeError("Failed to create solid profile for CoilFeatures.")

        coil_feats = comp_def.Features.CoilFeatures
        op_code = int(PartFeatureOperationEnum.kJoinOperation)
        # Explicit unit conversions: external mm -> Inventor cm, external deg -> Inventor rad
        height_cm = mm_to_cm(geometry.helix_height_mm)
        pitch_cm = mm_to_cm(geometry.pitch_mm)
        taper_rad = deg_to_rad(0.0)
        trans_rad = deg_to_rad(spec.flat_transition_angle_deg) if flat_ends else 0.0
        flat_rad = deg_to_rad(spec.flat_end_angle_deg) if flat_ends else 0.0

        if coil_mode == "pitch_and_height":
            coil_feat = coil_feats.AddByPitchAndHeight(
                profile,
                axis_line,
                pitch_cm,
                height_cm,
                op_code,
                False,
                bool(geometry.clockwise),
                taper_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
            )
        elif coil_mode == "pitch_and_revolution":
            coil_feat = coil_feats.AddByPitchAndRevolution(
                profile,
                axis_line,
                pitch_cm,
                float(geometry.total_coils),
                op_code,
                False,
                bool(geometry.clockwise),
                taper_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
            )
        else:
            coil_feat = coil_feats.AddByRevolutionAndHeight(
                profile,
                axis_line,
                float(geometry.total_coils),
                height_cm,
                op_code,
                False,
                bool(geometry.clockwise),
                taper_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
                bool(flat_ends),
                trans_rad,
                flat_rad,
            )

        if coil_feat is None:
            raise RuntimeError("Autodesk Inventor CoilFeatures returned None.")
        actual_name = _set_feature_name(coil_feat, feature_name)

    verification = _verify_surface_bodies_before_save(part_doc, comp_def, coil_feat, feature_name)
    coil_readback = _readback_coil_feature(coil_feat)
    bbox_info = collect_bounding_box(part_doc)
    mass_info = collect_mass_properties(part_doc)
    fit_active_view(app)

    actual_volume_mm3 = mass_info.get("volume_mm3")
    volume_match: bool | None = None
    if isinstance(actual_volume_mm3, (int, float)) and math.isfinite(actual_volume_mm3) and actual_volume_mm3 > 0:
        # Flat-end transitions alter volume slightly relative to ideal constant-pitch helix
        rel_tol = 0.15 if flat_ends else 0.02
        volume_match = math.isclose(actual_volume_mm3, geometry.ideal_volume_mm3, rel_tol=rel_tol)

    save_result = None
    if output_path is not None:
        save_result = save_document_as(
            app,
            output_path,
            doc=part_doc,
            overwrite=True,
            workspace_root=workspace_root,
        )

    evidence.update(
        {
            "ok": bool(verification.get("ok", True)),
            "status": "review_required",
            "part_type": "helical_spring",
            "feature_name": actual_name,
            "plane_name": plane_name,
            "coil_mode": coil_mode,
            "created_new_part": created_new,
            "coil_readback": coil_readback,
            "actual_volume_mm3": _round(actual_volume_mm3, 6) if isinstance(actual_volume_mm3, (int, float)) else None,
            "volume_matches_ideal": volume_match,
            "bounding_box_mm": bbox_info.get("overall") if isinstance(bbox_info, dict) else None,
            "verification": verification,
        }
    )
    if save_result is not None:
        evidence["save_result"] = save_result
    return evidence


# ===========================================================================
# 3. ROLLER CHAIN SPROCKET (sw_sprocket.py + standard_parts_geometry.py 1:1 Parity)
# ===========================================================================


@dataclass(frozen=True)
class SprocketSpec:
    """ANSI/ISO roller chain sprocket specification (all dimensions in mm)."""

    chain_pitch_mm: float
    roller_diameter_mm: float
    teeth: int
    thickness_mm: float
    bore_diameter_mm: float = 0.0
    hub_diameter_mm: float = 0.0
    hub_length_mm: float = 0.0
    keyway: bool = False
    keyway_width_mm: float | None = None
    keyway_depth_mm: float | None = None
    seat_samples: int = 8
    build_strategy: str = "circular_pattern"


@dataclass(frozen=True)
class RollerSprocketGeometry:
    """Validated analytical dimensions and closed CCW profile for a roller chain sprocket."""

    spec: SprocketSpec
    chain_pitch_mm: float
    roller_diameter_mm: float
    teeth: int
    pitch_diameter_mm: float
    outside_diameter_mm: float
    root_diameter_mm: float
    seating_radius_mm: float
    bore_diameter_mm: float
    profile_min_diameter_mm: float
    profile_xy_mm: tuple[tuple[float, float], ...]
    keyway_info: dict[str, Any] | None = None
    limitations: tuple[str, ...] = field(default_factory=tuple)

    def evidence(self) -> dict[str, Any]:
        """Return JSON-serializable sprocket dimensions and verification evidence."""
        payload: dict[str, Any] = {
            "sprocket_type": "roller_chain_sprocket",
            "input": asdict(self.spec),
            "pitch_diameter_mm": _round(self.pitch_diameter_mm, 6),
            "outside_diameter_mm": _round(self.outside_diameter_mm, 6),
            "root_diameter_mm": _round(self.root_diameter_mm, 6),
            "nominal_root_diameter_mm": _round(self.root_diameter_mm, 6),
            "seating_radius_mm": _round(self.seating_radius_mm, 6),
            "actual_profile_min_diameter_mm": _round(self.profile_min_diameter_mm, 6),
            "bore_diameter_mm": _round(self.bore_diameter_mm, 6),
            "thickness_mm": _round(self.spec.thickness_mm, 6),
            "profile_segments": len(self.profile_xy_mm),
            "closed_ccw": polygon_is_closed_ccw(self.profile_xy_mm),
            "limitations": list(self.limitations),
        }
        if self.keyway_info is not None:
            payload["keyway"] = self.keyway_info
        return payload


def calculate_roller_sprocket(
    spec: SprocketSpec,
    *,
    standards_root: Path | None = None,
) -> RollerSprocketGeometry:
    """Compute roller chain sprocket pitch/outside/root diameters and closed CCW profile.

    Matches ``standard_parts_geometry.roller_sprocket_profile`` and ``sw_sprocket.py``:
      * ``PD = P / sin(pi / z)``
      * ``OD = P * (0.6 + cot(pi / z))``
      * ``RD = PD - Dr``
      * ``Rs = 0.505 * Dr``
    """
    p = _positive("chain_pitch_mm", spec.chain_pitch_mm)
    dr = _positive("roller_diameter_mm", spec.roller_diameter_mm)
    z = _integer("teeth", spec.teeth, 6, 300)
    _positive("thickness_mm", spec.thickness_mm)
    bore = _non_negative("bore_diameter_mm", spec.bore_diameter_mm)
    hub_d = _non_negative("hub_diameter_mm", spec.hub_diameter_mm)
    _non_negative("hub_length_mm", spec.hub_length_mm)
    seats = _integer("seat_samples", spec.seat_samples, 3, 64)
    strategy = str(spec.build_strategy or "circular_pattern").strip().lower()
    if strategy not in {"circular_pattern", "full_profile"}:
        raise ValueError("build_strategy must be 'circular_pattern' or 'full_profile'")

    if dr >= p:
        raise ValueError("Roller diameter must be less than chain pitch")

    half_angle = math.pi / z
    pd = p / math.sin(half_angle)
    od = p * (0.6 + 1.0 / math.tan(half_angle))
    rd = pd - dr
    seat_radius = 0.505 * dr
    r_pitch = pd / 2.0
    r_out = od / 2.0

    if bore >= rd:
        raise ValueError("Bore diameter must be less than root diameter")
    if hub_d > 0.0:
        if bore > 0.0 and hub_d <= bore:
            raise ValueError("Hub diameter must exceed bore diameter")
        if hub_d >= rd:
            raise ValueError("Hub diameter must be smaller than root diameter")

    points: list[tuple[float, float]] = []
    for i in range(z):
        seat_angle = 2.0 * math.pi * i / z
        seat_center = _polar_xy(r_pitch, seat_angle)
        seat_span = math.pi
        base_dir = seat_angle + math.pi
        for s in range(seats + 1):
            arc = base_dir + seat_span / 2.0 - seat_span * s / seats
            px = seat_center[0] + seat_radius * math.cos(arc)
            py = seat_center[1] + seat_radius * math.sin(arc)
            points.append((px, py))
        tip_angle = 2.0 * math.pi * (i + 0.5) / z
        points.append(_polar_xy(r_out, tip_angle))

    if strategy == "full_profile" and len(points) > 2500:
        raise ValueError(
            "Discretized full_profile sprocket exceeds 2500 segments; use build_strategy='circular_pattern' or reduce seat_samples"
        )

    # Exact segment-to-origin minimum radius check (exact sw_sprocket parity)
    min_radius = math.inf
    for a, b in zip(points, points[1:] + points[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        len_sq = dx * dx + dy * dy
        if len_sq <= 0.0:
            raise ValueError("Sprocket profile contains a zero-length segment")
        t = max(0.0, min(1.0, -(a[0] * dx + a[1] * dy) / len_sq))
        min_radius = min(min_radius, math.hypot(a[0] + t * dx, a[1] + t * dy))

    if bore >= 2.0 * min_radius:
        raise ValueError("Bore diameter must be less than actual minimum diameter of the discrete tooth profile")

    keyway_info = _resolve_keyway_dimensions(
        bore,
        bool(spec.keyway),
        spec.keyway_width_mm,
        spec.keyway_depth_mm,
        standards_root=standards_root,
    )
    if keyway_info is not None:
        max_kw_radius = bore / 2.0 + float(keyway_info["depth_mm"])
        limiting_r = (hub_d / 2.0) if hub_d > 0.0 else min_radius
        if max_kw_radius >= limiting_r:
            raise ValueError(
                f"Keyway outer radius ({max_kw_radius:.3f} mm) reaches or exceeds limiting radius ({limiting_r:.3f} mm)."
            )

    limitations = (
        "For geometric and visual verification; ANSI B29.1 / ISO 606 exact tooth-flank pressure angles, chain meshing clearance, and wear strength are not certified.",
        "Tooth flank transitions use simplified roller-seat arcs and straight chords; regenerate and re-verify after changing parameters.",
    )

    return RollerSprocketGeometry(
        spec=spec,
        chain_pitch_mm=p,
        roller_diameter_mm=dr,
        teeth=z,
        pitch_diameter_mm=pd,
        outside_diameter_mm=od,
        root_diameter_mm=rd,
        seating_radius_mm=seat_radius,
        bore_diameter_mm=bore,
        profile_min_diameter_mm=2.0 * min_radius,
        profile_xy_mm=tuple(points),
        keyway_info=keyway_info,
        limitations=limitations,
    )


def create_roller_sprocket(
    app: Any,
    spec: SprocketSpec,
    *,
    doc: Any = None,
    plane_name: str = "XY Plane",
    create_new_part: bool = False,
    require_empty: bool = False,
    output_path: str | Path | None = None,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a headless native Inventor 2021 roller chain sprocket on a PartDocument (.ipt).

    Supports ``circular_pattern`` (outer blank disk + single roller-seat tooth-pocket cut +
    ``CircularPatternFeatures`` of ``z`` pockets) and ``full_profile`` (single closed polyline
    extrusion matching ``sw_sprocket.py``), plus optional hub, bore, and STV parallel keyway.
    """
    geometry = calculate_roller_sprocket(spec)
    evidence = geometry.evidence()

    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "dry_run": True,
            "part_type": "roller_sprocket",
            "plane_name": plane_name,
            "build_strategy": spec.build_strategy,
            **evidence,
        }

    part_doc, created_new = _ensure_part_document(
        app,
        doc,
        create_new_part=create_new_part,
        require_empty=require_empty,
    )
    comp_def = part_doc.ComponentDefinition
    sketch_plane = _resolve_raw_sketch_plane(comp_def, plane_name)
    tg = app.TransientGeometry
    prefix = f"Sprocket_p{spec.chain_pitch_mm:g}_z{spec.teeth}"
    strategy = str(spec.build_strategy or "circular_pattern").strip().lower()
    created_features: list[dict[str, Any]] = []

    with silent_operation(app), inventor_transaction(app, part_doc, f"Create {prefix}"):
        if strategy == "circular_pattern":
            # 1. Outer blank plate disk (OD / 2) extruded by thickness_mm -> mm_to_cm
            blank_sketch = comp_def.Sketches.Add(sketch_plane)
            blank_sketch.Name = f"{prefix}_BlankSketch"
            # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
            blank_sketch.SketchCircles.AddByCenterRadius(
                _pt2d_cm(tg, 0.0, 0.0),
                mm_to_cm(geometry.outside_diameter_mm / 2.0),
            )
            blank_feat, blank_name = _extrude_sketch_profile(
                comp_def,
                blank_sketch,
                spec.thickness_mm,
                operation=int(PartFeatureOperationEnum.kJoinOperation),
                direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                feature_name=f"{prefix}_Blank",
            )
            created_features.append({"kind": "blank", "feature_name": blank_name})

            # 2. Single roller-seat tooth pocket cut at angle 0 (centered on pitch circle (r_pitch, 0))
            pocket_sketch = comp_def.Sketches.Add(sketch_plane)
            pocket_sketch.Name = f"{prefix}_RollerPocketSketch"
            r_pitch = geometry.pitch_diameter_mm / 2.0
            r_out = geometry.outside_diameter_mm / 2.0
            rs = geometry.seating_radius_mm
            outer_clear_r = r_out + max(2.0, 0.25 * spec.chain_pitch_mm)
            half_tooth = math.pi / spec.teeth

            seat_bottom_mm = (r_pitch - rs, 0.0)
            seat_top_edge_mm = (r_pitch, +rs)
            seat_bot_edge_mm = (r_pitch, -rs)
            tip_upper_mm = _polar_xy(outer_clear_r, +half_tooth * 0.92)
            tip_lower_mm = _polar_xy(outer_clear_r, -half_tooth * 0.92)

            arcs = getattr(pocket_sketch, "SketchArcs", None)
            if arcs is not None and callable(getattr(arcs, "AddByThreePoints", None)):
                # Supply CCW order (top -> bottom -> bot_edge) and match SketchPoints geometrically
                seat_arc = arcs.AddByThreePoints(
                    _pt2d_cm(tg, *seat_top_edge_mm),
                    _pt2d_cm(tg, *seat_bottom_mm),
                    _pt2d_cm(tg, *seat_bot_edge_mm),
                )
                p_top, p_bot = _match_arc_endpoints(seat_arc, seat_top_edge_mm, seat_bot_edge_mm, tg)
                seg_u = pocket_sketch.SketchLines.AddByTwoPoints(p_top, _pt2d_cm(tg, *tip_upper_mm))
                seg_l = pocket_sketch.SketchLines.AddByTwoPoints(p_bot, _pt2d_cm(tg, *tip_lower_mm))
                u_end = getattr(seg_u, "EndSketchPoint", None) or _pt2d_cm(tg, *tip_upper_mm)
                l_end = getattr(seg_l, "EndSketchPoint", None) or _pt2d_cm(tg, *tip_lower_mm)
                pocket_sketch.SketchLines.AddByTwoPoints(u_end, l_end)
            else:
                pocket_pts = [seat_bot_edge_mm, seat_bottom_mm, seat_top_edge_mm, tip_upper_mm, tip_lower_mm]
                _draw_closed_polyline(pocket_sketch, tg, pocket_pts)

            pocket_feat, pocket_name = _extrude_sketch_profile(
                comp_def,
                pocket_sketch,
                None,
                operation=int(PartFeatureOperationEnum.kCutOperation),
                direction=int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
                through_all=True,
                feature_name=f"{prefix}_RollerPocketCut",
            )
            created_features.append({"kind": "seed_pocket_cut", "feature_name": pocket_name})

            # 3. CircularPatternFeatures for z pockets over 360 deg (deg -> rad)
            axis_entity = _normal_work_axis_for_plane(comp_def, plane_name)
            _, pat_name = _circular_pattern_feature(
                app,
                comp_def,
                pocket_feat,
                axis_entity,
                spec.teeth,
                total_angle_deg=360.0,
                feature_name=f"{prefix}_PocketsPattern",
            )
            created_features.append(
                {
                    "kind": "circular_pattern",
                    "feature_name": pat_name,
                    "count": spec.teeth,
                    "angle_deg": 360.0,
                }
            )

            # 4. Optional Hub, Bore & Keyway
            created_features.extend(
                _add_hub_bore_keyway_features(
                    app,
                    comp_def,
                    sketch_plane,
                    bore_diameter_mm=spec.bore_diameter_mm,
                    hub_diameter_mm=spec.hub_diameter_mm,
                    hub_length_mm=spec.hub_length_mm,
                    base_thickness_mm=spec.thickness_mm,
                    keyway_info=geometry.keyway_info,
                    prefix=prefix,
                )
            )
            primary_feature = blank_feat
        else:
            # Full-profile polyline strategy (exact sw_sprocket.py parity)
            sp_sketch = comp_def.Sketches.Add(sketch_plane)
            sp_sketch.Name = f"{prefix}_ProfileSketch"
            _draw_closed_polyline(sp_sketch, tg, geometry.profile_xy_mm)
            if spec.bore_diameter_mm > 0.0 and spec.hub_diameter_mm <= 0.0 and geometry.keyway_info is None:
                # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
                sp_sketch.SketchCircles.AddByCenterRadius(
                    _pt2d_cm(tg, 0.0, 0.0),
                    mm_to_cm(spec.bore_diameter_mm / 2.0),
                )
            primary_feature, sp_name = _extrude_sketch_profile(
                comp_def,
                sp_sketch,
                spec.thickness_mm,
                operation=int(PartFeatureOperationEnum.kJoinOperation),
                direction=int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                feature_name=prefix,
            )
            created_features.append({"kind": "sprocket_extrude", "feature_name": sp_name})
            if spec.hub_diameter_mm > 0.0 or geometry.keyway_info is not None:
                created_features.extend(
                    _add_hub_bore_keyway_features(
                        app,
                        comp_def,
                        sketch_plane,
                        bore_diameter_mm=spec.bore_diameter_mm,
                        hub_diameter_mm=spec.hub_diameter_mm,
                        hub_length_mm=spec.hub_length_mm,
                        base_thickness_mm=spec.thickness_mm,
                        keyway_info=geometry.keyway_info,
                        prefix=prefix,
                    )
                )

    verification = _verify_surface_bodies_before_save(part_doc, comp_def, primary_feature, prefix)
    fit_active_view(app)

    save_result = None
    if output_path is not None:
        save_result = save_document_as(
            app,
            output_path,
            doc=part_doc,
            overwrite=True,
            workspace_root=workspace_root,
        )

    evidence.update(
        {
            "ok": bool(verification.get("ok", True)),
            "status": "review_required",
            "part_type": "roller_sprocket",
            "feature_name": prefix,
            "plane_name": plane_name,
            "build_strategy": strategy,
            "created_new_part": created_new,
            "created_features": created_features,
            "verification": verification,
        }
    )
    if save_result is not None:
        evidence["save_result"] = save_result
    return evidence


__all__ = [
    "SpurGearSpec",
    "SpurGearGeometry",
    "HelicalSpringSpec",
    "OpenHelicalSpringSpec",
    "HelicalSpringGeometry",
    "SprocketSpec",
    "RollerSprocketGeometry",
    "involute",
    "polygon_is_closed_ccw",
    "lookup_stv_parallel_keyway",
    "lookup_stv_standard_modules",
    "lookup_stv_gear_span_measurement",
    "calculate_gear_center_distance",
    "calculate_external_spur_gear",
    "create_spur_gear",
    "expected_spring_bounds_mm",
    "calculate_helical_spring",
    "create_helical_spring",
    "calculate_roller_sprocket",
    "create_roller_sprocket",
]
