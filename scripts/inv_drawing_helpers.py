"""Reusable 3D sketch and 2D TCVN drawing helpers promoted from live Inventor 2021-2027 jobs.

Rules enforced by this module:
- External parameters and return values are MMGS (mm, deg, kg); Inventor COM calls convert via
  inv_connect.mm_to_cm / cm_to_mm.
- All Inventor COM collections are iterated strictly 1-based via inv_connect.iter_com_collection.
- All COM enums are imported from inv_enums (zero hardcoded integer guesses, zero gencache).
- Zero CJK characters (100% technical English).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

try:
    import inv_connect
    import inv_enums
except ImportError:
    from . import inv_connect, inv_enums  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# 3D Sketch & Part Helpers
# ---------------------------------------------------------------------------


def arc_endpoint_near(arc: Any, target_pt2d: Any) -> Any:
    """Return whichever of ``arc.StartSketchPoint`` / ``arc.EndSketchPoint`` is closest to ``target_pt2d``.

    Autodesk Inventor normalizes all ``SketchArc`` entities to counter-clockwise (CCW) storage.
    When an arc is created clockwise (``CounterClockwise=False`` or CW ``AddByThreePoints``),
    Inventor swaps ``StartSketchPoint`` and ``EndSketchPoint``. Using this helper prevents
    broken/self-intersecting loops when chaining lines after arcs.
    """
    sp = arc.StartSketchPoint
    ep = arc.EndSketchPoint
    ds = math.hypot(float(sp.Geometry.X) - float(target_pt2d.X), float(sp.Geometry.Y) - float(target_pt2d.Y))
    de = math.hypot(float(ep.Geometry.X) - float(target_pt2d.X), float(ep.Geometry.Y) - float(target_pt2d.Y))
    return sp if ds <= de else ep


def model_point_to_sketch(sketch: Any, tg: Any, x_mm: float, y_mm: float, z_mm: float) -> Any:
    """Convert a 3D model point in mm into a 2D Point2d on any PlanarSketch (XY, XZ, offset, angled)."""
    p3 = tg.CreatePoint(
        inv_connect.mm_to_cm(x_mm),
        inv_connect.mm_to_cm(y_mm),
        inv_connect.mm_to_cm(z_mm),
    )
    return sketch.ModelToSketchSpace(p3)


def ensure_part_mass_cached(part_doc: Any, *, save: bool = False) -> float:
    """Force physical mass computation and flush cache so 2D KTM ``<MASS>`` never displays ``N/A``."""
    mp = part_doc.ComponentDefinition.MassProperties
    try:
        mp.CacheResultsOnCompute = True
    except Exception:
        pass
    mass_kg = float(mp.Mass)
    part_doc.Update2(True)
    if save:
        part_doc.Save()
    return mass_kg


def ensure_revolved_face_work_axis(
    app: Any,
    part_doc: Any,
    axis_name: str,
    *,
    center_mm: Sequence[float],
    radius_mm: float,
    axis_plane: str = "XZ",
    tol_mm: float = 0.3,
) -> Any:
    """Find or create a named hidden ``WorkAxis`` on a cylindrical face matching ``center_mm`` and ``radius_mm``.

    Useful for exposing hidden hole centerlines in orthographic 2D views via
    ``drawing_view.SetIncludeStatus(work_axis, True)``.

    Args:
        axis_plane: Which two coordinates of ``center_mm`` (``(x, y, z)``) identify the cylinder axis:
            - ``"XZ"``: vertical Y-axis hole located by ``(x, z)``
            - ``"XY"``: Z-axis bore located by ``(x, y)``
            - ``"YZ"``: X-axis bore located by ``(y, z)``
    """
    comp = part_doc.ComponentDefinition
    for _, wa in inv_connect.iter_com_collection(comp.WorkAxes):
        if str(getattr(wa, "Name", "")) == axis_name:
            return wa

    plane_key = axis_plane.strip().upper()
    tx, ty, tz = float(center_mm[0]), float(center_mm[1]), float(center_mm[2])
    cyl_type = int(inv_enums.SurfaceTypeEnum.kCylinderSurface)

    target_face = None
    for _, body in inv_connect.iter_com_collection(comp.SurfaceBodies):
        for _, face in inv_connect.iter_com_collection(body.Faces):
            try:
                if int(face.SurfaceType) != cyl_type:
                    continue
                cyl = face.Geometry
                cx = inv_connect.cm_to_mm(cyl.BasePoint.X)
                cy = inv_connect.cm_to_mm(cyl.BasePoint.Y)
                cz = inv_connect.cm_to_mm(cyl.BasePoint.Z)
                r = inv_connect.cm_to_mm(cyl.Radius)
                if abs(r - radius_mm) > tol_mm:
                    continue
                if plane_key == "XZ" and abs(cx - tx) <= tol_mm and abs(cz - tz) <= tol_mm:
                    target_face = face
                    break
                if plane_key == "XY" and abs(cx - tx) <= tol_mm and abs(cy - ty) <= tol_mm:
                    target_face = face
                    break
                if plane_key == "YZ" and abs(cy - ty) <= tol_mm and abs(cz - tz) <= tol_mm:
                    target_face = face
                    break
            except Exception:
                continue
        if target_face is not None:
            break

    if target_face is None:
        return None

    with inv_connect.inventor_transaction(app, part_doc, f"Add WorkAxis {axis_name}"):
        wa = comp.WorkAxes.AddByRevolvedFace(target_face)
        wa.Name = axis_name
        wa.Visible = False
    part_doc.Update2(True)
    return wa


# ---------------------------------------------------------------------------
# 2D Drawing Curve Query & Section Layout Helpers
# ---------------------------------------------------------------------------


def model_to_sheet_mm(view: Any, tg: Any, x_mm: float, y_mm: float, z_mm: float) -> tuple[float, float]:
    """Map a 3D model point (mm) into 2D sheet coordinates (mm) for ``view``."""
    p3 = tg.CreatePoint(
        inv_connect.mm_to_cm(x_mm),
        inv_connect.mm_to_cm(y_mm),
        inv_connect.mm_to_cm(z_mm),
    )
    p2 = view.ModelToSheetSpace(p3)
    return inv_connect.cm_to_mm(p2.X), inv_connect.cm_to_mm(p2.Y)


def point_to_segment_distance(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    """Euclidean distance from point ``(px, py)`` to finite line segment ``(x1, y1)-(x2, y2)``."""
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def collect_drawing_curves(view: Any) -> list[dict[str, Any]]:
    """Snapshot all ``DrawingCurves`` in ``view`` with sheet-space mm metrics using verified ``CurveTypeEnum``."""
    line_type = int(inv_enums.CurveTypeEnum.kLineSegmentCurve)
    circle_type = int(inv_enums.CurveTypeEnum.kCircleCurve)
    arc_type = int(inv_enums.CurveTypeEnum.kCircularArcCurve)

    curves: list[dict[str, Any]] = []
    for idx, c in inv_connect.iter_com_collection(view.DrawingCurves):
        try:
            ctype = int(c.CurveType)
            item: dict[str, Any] = {"index": idx, "curve": c, "type": ctype}
            if ctype == line_type:
                sp = c.StartPoint
                ep = c.EndPoint
                x1, y1 = inv_connect.cm_to_mm(sp.X), inv_connect.cm_to_mm(sp.Y)
                x2, y2 = inv_connect.cm_to_mm(ep.X), inv_connect.cm_to_mm(ep.Y)
                item.update(
                    {
                        "x1": x1,
                        "y1": y1,
                        "x2": x2,
                        "y2": y2,
                        "mx": 0.5 * (x1 + x2),
                        "my": 0.5 * (y1 + y2),
                        "length": math.hypot(x2 - x1, y2 - y1),
                        "dx": x2 - x1,
                        "dy": y2 - y1,
                    }
                )
            elif ctype in (circle_type, arc_type):
                cp = c.CenterPoint
                cx, cy = inv_connect.cm_to_mm(cp.X), inv_connect.cm_to_mm(cp.Y)
                item.update({"cx": cx, "cy": cy})
                r_mm = 0.0
                try:
                    if ctype == arc_type:
                        sp = c.StartPoint
                        ep = c.EndPoint
                        item["x1"], item["y1"] = inv_connect.cm_to_mm(sp.X), inv_connect.cm_to_mm(sp.Y)
                        item["x2"], item["y2"] = inv_connect.cm_to_mm(ep.X), inv_connect.cm_to_mm(ep.Y)
                        r_mm = math.hypot(item["x1"] - cx, item["y1"] - cy)
                    else:
                        seg = c.Segments.Item(1)
                        r_mm = inv_connect.cm_to_mm(seg.Geometry.Radius)
                except Exception:
                    try:
                        rb = c.Evaluator2D.RangeBox
                        r_mm = 0.5 * inv_connect.cm_to_mm(rb.MaxPoint.X - rb.MinPoint.X)
                    except Exception:
                        r_mm = 0.0
                item["r"] = r_mm
            curves.append(item)
        except Exception:
            continue
    return curves


def find_drawing_line(
    curves: Sequence[dict[str, Any]],
    target_mm: tuple[float, float],
    *,
    orient: str | None = None,
    min_len_mm: float = 0.5,
    max_dist_mm: float = 8.0,
) -> dict[str, Any] | None:
    """Find the closest line-segment ``DrawingCurve`` to ``target_mm`` with optional ``'H'``/``'V'``/``'S'`` filter."""
    line_type = int(inv_enums.CurveTypeEnum.kLineSegmentCurve)
    tx, ty = float(target_mm[0]), float(target_mm[1])
    orient_key = orient.strip().upper() if orient else None
    best: dict[str, Any] | None = None
    best_d = float(max_dist_mm)

    for c in curves:
        if c.get("type") != line_type:
            continue
        length = float(c.get("length", 0.0))
        if length < min_len_mm:
            continue
        dx, dy = abs(float(c["dx"])), abs(float(c["dy"]))
        if orient_key == "H" and dy > 0.35 * max(dx, 1e-6):
            continue
        if orient_key == "V" and dx > 0.35 * max(dy, 1e-6):
            continue
        if orient_key == "S" and (dx < 0.15 * length or dy < 0.15 * length):
            continue
        d = point_to_segment_distance(tx, ty, c["x1"], c["y1"], c["x2"], c["y2"])
        if d < best_d:
            best_d = d
            best = c
    return best


def find_drawing_circle_or_arc(
    curves: Sequence[dict[str, Any]],
    center_mm: tuple[float, float],
    expected_r_mm: float | None = None,
    *,
    arc_only: bool = False,
    circle_only: bool = False,
    max_center_dist_mm: float = 5.0,
    r_tol_mm: float = 2.0,
) -> dict[str, Any] | None:
    """Find the closest circular/arc ``DrawingCurve`` near ``center_mm`` matching optional ``expected_r_mm``."""
    circle_type = int(inv_enums.CurveTypeEnum.kCircleCurve)
    arc_type = int(inv_enums.CurveTypeEnum.kCircularArcCurve)
    tx, ty = float(center_mm[0]), float(center_mm[1])
    best: dict[str, Any] | None = None
    best_score = float("inf")

    for c in curves:
        ctype = c.get("type")
        if circle_only and ctype != circle_type:
            continue
        if arc_only and ctype != arc_type:
            continue
        if ctype not in (circle_type, arc_type):
            continue
        dc = math.hypot(float(c["cx"]) - tx, float(c["cy"]) - ty)
        if dc > max_center_dist_mm:
            continue
        dr = 0.0
        if expected_r_mm is not None:
            dr = abs(float(c.get("r", 0.0)) - float(expected_r_mm))
            if dr > r_tol_mm:
                continue
        score = dc + 0.5 * dr
        if score < best_score:
            best_score = score
            best = c
    return best


def endpoint_intent_near(sheet: Any, line_info: dict[str, Any], target_mm: tuple[float, float]) -> Any:
    """Create a ``GeometryIntent`` at whichever endpoint of ``line_info`` is nearest ``target_mm``."""
    tx, ty = float(target_mm[0]), float(target_mm[1])
    d1 = math.hypot(float(line_info["x1"]) - tx, float(line_info["y1"]) - ty)
    d2 = math.hypot(float(line_info["x2"]) - tx, float(line_info["y2"]) - ty)
    enum_val = (
        int(inv_enums.PointIntentEnum.kStartPointIntent)
        if d1 <= d2
        else int(inv_enums.PointIntentEnum.kEndPointIntent)
    )
    return sheet.CreateGeometryIntent(line_info["curve"], enum_val)


def center_intent(sheet: Any, circle_or_arc_info: dict[str, Any]) -> Any:
    """Create a verified ``kCenterPointIntent (57860)`` ``GeometryIntent`` for a circle or arc."""
    return sheet.CreateGeometryIntent(
        circle_or_arc_info["curve"],
        int(inv_enums.PointIntentEnum.kCenterPointIntent),
    )


def position_unaligned_section_view(
    sec_view: Any,
    tg: Any,
    position_mm: Sequence[float],
    *,
    label_letter: str | None = None,
    label_offset_y_mm: float | None = None,
) -> None:
    """Break alignment on a ``SectionDrawingView``, move it to ``position_mm``, and format its TCVN label."""
    try:
        sec_view.Aligned = False
    except Exception:
        pass
    pos_cm = tg.CreatePoint2d(inv_connect.mm_to_cm(position_mm[0]), inv_connect.mm_to_cm(position_mm[1]))
    sec_view.Position = pos_cm
    if label_letter:
        clean = label_letter.strip()
        try:
            sec_view.Label.FormattedText = f"{clean}-{clean}"
        except Exception:
            pass
    if label_offset_y_mm is not None:
        try:
            cur = sec_view.Position
            sec_view.Label.Position = tg.CreatePoint2d(
                cur.X,
                cur.Y + inv_connect.mm_to_cm(label_offset_y_mm),
            )
        except Exception:
            pass


def configure_tcvn_comma_decimal_marker(dwg_doc: Any) -> bool:
    """Enforce TCVN comma decimal separator (``kCommaDecimalMarker = 41474``) on active linear dim style."""
    try:
        dim_style = dwg_doc.StylesManager.ActiveStandardStyle.ActiveObjectDefaults.LinearDimensionStyle
        dim_style.DecimalMarkerType = int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker)
        return True
    except Exception:
        return False


def format_aigdt_countersink_text(hole_line: str, countersink_spec: str) -> str:
    """Format a two-line Inventor ``LeaderNote.FormattedText`` with native AIGDT countersink symbol (``w``)."""
    return f"{hole_line}<Br/><StyleOverride Font='AIGDT'>w</StyleOverride> {countersink_spec}"


def format_revolved_bore_dim_text(tolerance_suffix: str) -> str:
    """Format ``Dimension.Text.FormattedText`` for a revolved-bore linear dim without duplicating ``Ø``."""
    cleaned = tolerance_suffix.lstrip()
    return f"<DimensionValue/>{cleaned}"
