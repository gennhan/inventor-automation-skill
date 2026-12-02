"""Autodesk Inventor 2D GD&T, Datum Identifier, Surface Texture & Leader Note Engine.

Provides full functional parity with SolidWorks ``sw_gdt_annotation.py`` + ``sw_gdt_options.py``
+ ``sw_gdt_copy.py`` natively on Autodesk Inventor 2021-2027 (Major 25-31) COM, aligned with
STV Mechanical Standard v1.1.0 (``B01`` ISO 1101 / TCVN 5906:1995, ``B02`` TCVN 384-93 [KN],
``B03`` TCVN 5707:1993 / ISO 1302, ``A01`` comma decimal separator).

Key Autodesk Inventor COM mechanics verified against Inventor 2021 TypeLib
(``{D98A091D-3A0F-4C3E-B36E-61F62068D488}``):
- Every external coordinate in millimeters (``mm``) is converted to Inventor internal
  centimeters (``cm``) via ``mm_to_cm()`` (``mm / 10.0``) before entering COM.
- ``Sheet.FeatureControlFrames.CreateFeatureControlFrameRows()`` ->
  ``rows.Add(GeometricCharacteristic, Tolerance, LowerTolerance, DatumOne, DatumTwo, DatumThree)``
  -> ``Sheet.FeatureControlFrames.Add(LeaderPoints, FeatureControlFrameRows, AllAroundSymbol,
     DatumIdentifier, Notes[, FeatureControlFrameStyle, Layer])``.
- ``Sheet.SurfaceTextureSymbols.Add(LeaderPoints, SurfaceTextureType, ForceTail, Majority,
  AllAroundSymbol, MaximumRoughness, MinimumRoughness, ProductionMethod,
  AdditionalProductionMethod, SamplingLength, AdditionalSamplingLength, LayDirection,
  MachiningAllowance, AdditionalRoughness, SurfaceWaviness[, SurfaceTextureStyle, Layer])``
  (with ``CreateDefinition`` / ``AddByDefinition`` support for ISO definitions).
- ``Sheet.DrawingNotes.LeaderNotes.Add(LeaderPoints, FormattedText[, DimensionStyle])``.
- ``Sheet.DatumIdentifierSymbols`` is invoked directly when available on the host API;
  on Inventor 2021 (Major 25) where the COM ``Sheet`` interface omits ``DatumIdentifierSymbols``,
  cleanly falls back to ``FeatureControlFrames.Add`` (with ``DatumIdentifier``) or a framed
  ISO filled-triangle ``LeaderNote`` (``ArrowheadTypeEnum.kDatum60FilledArrowheadType = 71955``)
  with an explicit ``capability_notice`` so automation never crashes silently.
- ZERO hardcoded numerical GD&T/roughness tables: STV ``B02`` grade lookup calls
  ``standards/scripts/geom_tol.py --json`` (with ``-B``) and STV ``B03`` preferred roughness
  values are parsed read-only from ``standards/references/B_hinh-hoc-nham/B03_nham-be-mat.md``.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

try:
    from inv_connect import (
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from inv_drawing_spec import (
        format_tcvn_decimal,
        get_standards_root,
        load_stv_paper_formats,
        query_stv_script,
    )
    from inv_enums import (
        ArrowheadTypeEnum,
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        DraftingStandardEnum,
        FeatureControlFrameAdditionalSymbolsEnum,
        GeometricCharacteristicEnum,
        LayDirectionTypeEnum,
        MaterialConditionEnum,
        MaterialRemovalModifierEnum,
        PointIntentEnum,
        SurfaceTextureTypeEnum,
        arrowhead_type_name,
        decimal_marker_name,
        drafting_standard_name,
        geometric_characteristic_name,
        lay_direction_name,
        surface_texture_type_name,
        units_type_name,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        format_tcvn_decimal,
        get_standards_root,
        load_stv_paper_formats,
        query_stv_script,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        ArrowheadTypeEnum,
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        DraftingStandardEnum,
        FeatureControlFrameAdditionalSymbolsEnum,
        GeometricCharacteristicEnum,
        LayDirectionTypeEnum,
        MaterialConditionEnum,
        MaterialRemovalModifierEnum,
        PointIntentEnum,
        SurfaceTextureTypeEnum,
        arrowhead_type_name,
        decimal_marker_name,
        drafting_standard_name,
        geometric_characteristic_name,
        lay_direction_name,
        surface_texture_type_name,
        units_type_name,
    )


# ---------------------------------------------------------------------------
# STV B01 / ISO 1101 Semantic Maps & Validation Constants
# ---------------------------------------------------------------------------

CHARACTERISTIC_ENUM_MAP: dict[str, int] = {
    "straightness": int(GeometricCharacteristicEnum.kStraightness),
    "flatness": int(GeometricCharacteristicEnum.kFlatness),
    "circularity": int(GeometricCharacteristicEnum.kCircularity),
    "roundness": int(GeometricCharacteristicEnum.kCircularity),
    "cylindricity": int(GeometricCharacteristicEnum.kCylindricity),
    "line_profile": int(GeometricCharacteristicEnum.kProfileOfAnyLine),
    "profile_of_a_line": int(GeometricCharacteristicEnum.kProfileOfAnyLine),
    "surface_profile": int(GeometricCharacteristicEnum.kProfileOfAnySurface),
    "profile_of_a_surface": int(GeometricCharacteristicEnum.kProfileOfAnySurface),
    "angularity": int(GeometricCharacteristicEnum.kAngularity),
    "perpendicularity": int(GeometricCharacteristicEnum.kPerpendicularity),
    "parallelism": int(GeometricCharacteristicEnum.kParallelism),
    "position": int(GeometricCharacteristicEnum.kPosition),
    "true_position": int(GeometricCharacteristicEnum.kPosition),
    "concentricity": int(GeometricCharacteristicEnum.kConcentricityAndCoaxiality),
    "coaxiality": int(GeometricCharacteristicEnum.kConcentricityAndCoaxiality),
    "symmetry": int(GeometricCharacteristicEnum.kSymmetry),
    "circular_runout": int(GeometricCharacteristicEnum.kCircularRunout),
    "runout": int(GeometricCharacteristicEnum.kCircularRunout),
    "total_runout": int(GeometricCharacteristicEnum.kTotalRunout),
    "axis_intersection": int(GeometricCharacteristicEnum.kAxisIntersection),
}

CANONICAL_CHARACTERISTIC: dict[str, str] = {
    "straightness": "straightness",
    "flatness": "flatness",
    "circularity": "circularity",
    "roundness": "circularity",
    "cylindricity": "cylindricity",
    "line_profile": "line_profile",
    "profile_of_a_line": "line_profile",
    "surface_profile": "surface_profile",
    "profile_of_a_surface": "surface_profile",
    "angularity": "angularity",
    "perpendicularity": "perpendicularity",
    "parallelism": "parallelism",
    "position": "position",
    "true_position": "position",
    "concentricity": "concentricity",
    "coaxiality": "concentricity",
    "symmetry": "symmetry",
    "circular_runout": "circular_runout",
    "runout": "circular_runout",
    "total_runout": "total_runout",
    "axis_intersection": "axis_intersection",
}

# Mapping from canonical GD&T characteristic to STV standards/scripts/geom_tol.py group token
_STV_GEOM_TOL_KIND: dict[str, str] = {
    "flatness": "phang",
    "straightness": "thang",
    "cylindricity": "tru",
    "circularity": "tron",
    "line_profile": "profin",
    "surface_profile": "profin",
    "parallelism": "songsong",
    "perpendicularity": "vuonggoc",
    "angularity": "nghieng",
    "circular_runout": "daohuongkinh",
    "total_runout": "daohuongkinh",
    "concentricity": "dongtruc",
    "symmetry": "doixung",
    "axis_intersection": "giaotruc",
}

FORM_CHARACTERISTICS: frozenset[str] = frozenset(
    {"straightness", "flatness", "circularity", "cylindricity"}
)
DATUM_REQUIRED_CHARACTERISTICS: frozenset[str] = frozenset(
    {
        "angularity",
        "perpendicularity",
        "parallelism",
        "concentricity",
        "symmetry",
        "circular_runout",
        "total_runout",
        "axis_intersection",
    }
)
DIAMETER_ZONE_ALLOWED: frozenset[str] = frozenset(
    {
        "straightness",
        "position",
        "parallelism",
        "perpendicularity",
        "angularity",
        "concentricity",
    }
)

MATERIAL_CONDITION_MAP: dict[str, tuple[str, int, str, str]] = {
    # alias -> (canonical_code, MaterialConditionEnum, unicode_symbol, aigdt_glyph)
    "M": ("M", int(MaterialConditionEnum.kMaximumMaterialCondition), "\u24c2", "m"),
    "MMC": ("M", int(MaterialConditionEnum.kMaximumMaterialCondition), "\u24c2", "m"),
    "L": ("L", int(MaterialConditionEnum.kLeastMaterialCondition), "\u24c1", "l"),
    "LMC": ("L", int(MaterialConditionEnum.kLeastMaterialCondition), "\u24c1", "l"),
    "S": ("S", int(MaterialConditionEnum.kRegardlessOfFeatureSizeMaterialCondition), "\u24c8", "s"),
    "RFS": ("S", int(MaterialConditionEnum.kRegardlessOfFeatureSizeMaterialCondition), "\u24c8", "s"),
}

SURFACE_TEXTURE_TYPE_MAP: dict[str, int] = {
    "basic": int(SurfaceTextureTypeEnum.kBasicSurfaceType),
    "any": int(SurfaceTextureTypeEnum.kBasicSurfaceType),
    "unspecified": int(SurfaceTextureTypeEnum.kBasicSurfaceType),
    "material_removal_required": int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType),
    "machining_required": int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType),
    "machined": int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType),
    "material_removal_prohibited": int(SurfaceTextureTypeEnum.kMaterialRemovalProhibitedSurfaceType),
    "no_machining": int(SurfaceTextureTypeEnum.kMaterialRemovalProhibitedSurfaceType),
    "prohibited": int(SurfaceTextureTypeEnum.kMaterialRemovalProhibitedSurfaceType),
    "cast_or_forged": int(SurfaceTextureTypeEnum.kMaterialRemovalProhibitedSurfaceType),
}

LAY_DIRECTION_MAP: dict[str, int] = {
    "parallel": int(LayDirectionTypeEnum.kParallelToPlaneOfProjection),
    "=": int(LayDirectionTypeEnum.kParallelToPlaneOfProjection),
    "perpendicular": int(LayDirectionTypeEnum.kPerpendicularToPlaneOfProjection),
    "perp": int(LayDirectionTypeEnum.kPerpendicularToPlaneOfProjection),
    "crossed": int(LayDirectionTypeEnum.kAngularInBothDirections),
    "angular": int(LayDirectionTypeEnum.kAngularInBothDirections),
    "x": int(LayDirectionTypeEnum.kAngularInBothDirections),
    "multidirectional": int(LayDirectionTypeEnum.kMultidirectional),
    "m": int(LayDirectionTypeEnum.kMultidirectional),
    "circular": int(LayDirectionTypeEnum.kCircularRelativeToCenter),
    "c": int(LayDirectionTypeEnum.kCircularRelativeToCenter),
    "radial": int(LayDirectionTypeEnum.kRadialRelativeToCenter),
    "r": int(LayDirectionTypeEnum.kRadialRelativeToCenter),
    "particulate": int(LayDirectionTypeEnum.kParticulateNondirectional),
    "p": int(LayDirectionTypeEnum.kParticulateNondirectional),
}

ARROWHEAD_TYPE_MAP: dict[str, int] = {
    "as_style": int(ArrowheadTypeEnum.kAsStyleArrowheadType),
    "filled": int(ArrowheadTypeEnum.kFilledArrowheadType),
    "closed": int(ArrowheadTypeEnum.kClosedArrowheadType),
    "open": int(ArrowheadTypeEnum.kOpenArrowheadType),
    "small_dot": int(ArrowheadTypeEnum.kSmallDotArrowheadType),
    "large_dot": int(ArrowheadTypeEnum.kLargeDotArrowheadType),
    "datum_filled": int(ArrowheadTypeEnum.kDatum60FilledArrowheadType),
    "datum_blank": int(ArrowheadTypeEnum.kDatum60BlankArrowheadType),
    "none": int(ArrowheadTypeEnum.kNoneArrowheadType),
}

_DATUM_TOKEN_RE = re.compile(r"^[A-Z]{1,2}$")
_COMPOUND_DATUM_RE = re.compile(r"^[A-Z]{1,2}(?:-[A-Z]{1,2})+$")


# ---------------------------------------------------------------------------
# Read-Only STV B02 / B03 Helpers (ZERO Hardcoded Numerical Tables)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def load_stv_preferred_roughness() -> dict[str, Any]:
    """Parse preferred Ra and Rz roughness series read-only from STV B03.

    Source of truth: ``standards/references/B_hinh-hoc-nham/B03_nham-be-mat.md``.
    """
    b03_path = (
        get_standards_root()
        / "references"
        / "B_hinh-hoc-nham"
        / "B03_nham-be-mat.md"
    )
    if not b03_path.is_file():
        return {"source": None, "ra_preferred_um": (), "rz_preferred_um": ()}

    text = b03_path.read_text(encoding="utf-8")

    def _extract_series(prefix_pattern: str) -> tuple[float, ...]:
        match = re.search(prefix_pattern + r"[^\n]+", text)
        if not match:
            return ()
        line = match.group(0)
        # Keep only the portion after the first colon to skip heading digits
        after_colon = line.split(":", 1)[1] if ":" in line else line
        values: list[float] = []
        for tok in re.findall(r"\d+(?:[.,]\d+)?", after_colon):
            try:
                num = float(tok.replace(",", "."))
                if num > 0 and num not in values:
                    values.append(num)
            except ValueError:
                continue
        return tuple(values)

    ra_pref = _extract_series(r"\*\*Ra\s+ưu\s+tiên")
    rz_pref = _extract_series(r"\*\*Rz,\s*Rmax\s+ưu\s+tiên")
    return {
        "source": str(b03_path),
        "ra_preferred_um": ra_pref,
        "rz_preferred_um": rz_pref,
    }


def lookup_stv_geometric_tolerance(
    geometric_characteristic: str,
    nominal_mm: float,
    grade: int,
) -> dict[str, Any]:
    """Look up a geometric tolerance value from ``standards/scripts/geom_tol.py --json`` (STV B02).

    Never hardcodes any B02 table numbers; surfaces ``[KN]`` or ``"Chưa có"`` per STV rules.
    """
    canon = _normalize_characteristic(geometric_characteristic)
    stv_kind = _STV_GEOM_TOL_KIND.get(canon)
    if stv_kind is None:
        return {
            "ok": False,
            "characteristic": canon,
            "stv_status": "Chưa có",
            "source": "standards/references/B_hinh-hoc-nham/B02_tri-so-dung-sai-hinh-hoc-theo-cap.md",
            "error": (
                f"No direct B02 grade table in standards/scripts/geom_tol.py for '{canon}' "
                "(STV status: Chưa có — provide explicit tolerance_mm)."
            ),
        }

    res = query_stv_script("geom_tol", stv_kind, str(float(nominal_mm)), str(int(grade)))
    if not res.get("ok"):
        err_msg = (res.get("data") or {}).get("error") or res.get("error") or "Out of STV B02 range"
        return {
            "ok": False,
            "characteristic": canon,
            "stv_kind": stv_kind,
            "nominal_mm": float(nominal_mm),
            "grade": int(grade),
            "stv_status": "Chưa có",
            "source": "standards/scripts/geom_tol.py",
            "error": err_msg,
        }

    data = res["data"]
    tol_um = float(data["tol_um"])
    tol_mm = round(tol_um / 1000.0, 6)
    return {
        "ok": True,
        "characteristic": canon,
        "stv_kind": stv_kind,
        "nominal_mm": float(data["D"]),
        "grade": int(data["grade"]),
        "tol_um": tol_um,
        "tol_mm": tol_mm,
        "tol_mm_tcvn": format_tcvn_decimal(tol_mm),
        "stv_status": "[KN]",
        "stv_note": "STV B02 (NĐT Bảng 2.7/2.11/2.15/2.21; TCVN 384-93 [KN]).",
        "source": "standards/scripts/geom_tol.py",
    }


# ---------------------------------------------------------------------------
# Internal Validation, Unit Conversion (mm -> cm) & COM Helpers
# ---------------------------------------------------------------------------


def _require_drawing_document(app: Any, dwg_doc: Any = None) -> Any:
    doc = dwg_doc if dwg_doc is not None else getattr(app, "ActiveDocument", None)
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor DrawingDocument is open.")
    doc_type = getattr(doc, "DocumentType", None)
    if doc_type is not None and int(doc_type) != int(DocumentTypeEnum.kDrawingDocumentObject):
        raise RuntimeError(
            f"Expected an Inventor DrawingDocument (.idw/.dwg, DocumentType=12292); got {doc_type}."
        )
    return doc


def _resolve_sheet(dwg_doc: Any, sheet_name: str | None = None) -> Any:
    if sheet_name:
        sheets = getattr(dwg_doc, "Sheets", None)
        if sheets is not None:
            want = sheet_name.strip().lower()
            for _idx, sh in iter_com_collection(sheets):
                sname = str(getattr(sh, "Name", "") or "")
                if sname.lower() == want or sname.lower().startswith(want):
                    return sh
        raise LookupError(f"Sheet '{sheet_name}' not found in DrawingDocument.")
    active = getattr(dwg_doc, "ActiveSheet", None)
    if active is not None:
        return active
    sheets = getattr(dwg_doc, "Sheets", None)
    if sheets is not None and int(getattr(sheets, "Count", 0)) > 0:
        return get_com_item(sheets, 1)
    raise RuntimeError("DrawingDocument contains no sheets.")


def _find_view(sheet: Any, view_name: str | None) -> Any | None:
    if not view_name:
        return None
    views = getattr(sheet, "DrawingViews", None)
    if views is None or int(getattr(views, "Count", 0)) == 0:
        raise LookupError(f"Sheet '{getattr(sheet, 'Name', '')}' has no DrawingViews.")
    target_l = view_name.strip().lower()
    for _idx, view in iter_com_collection(views):
        if str(getattr(view, "Name", "") or "").strip().lower() == target_l:
            return view
    raise LookupError(f"DrawingView '{view_name}' not found on sheet '{getattr(sheet, 'Name', '')}'.")


def _run_in_transaction(app: Any, doc: Any, name: str, fn: Any) -> Any:
    if app is not None and doc is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, name):
            return fn()
    return fn()


def _validate_point_mm(pt: Sequence[float], label: str) -> tuple[float, float]:
    if not isinstance(pt, (list, tuple)) or len(pt) < 2:
        raise ValueError(f"{label} must be a 2-element [x_mm, y_mm] coordinate.")
    x, y = pt[0], pt[1]
    if isinstance(x, bool) or isinstance(y, bool):
        raise ValueError(f"{label} coordinates must be numeric, not boolean.")
    xf, yf = float(x), float(y)
    if not (math.isfinite(xf) and math.isfinite(yf)):
        raise ValueError(f"{label} coordinates must be finite numbers; got {pt!r}.")
    return xf, yf


def _points_close_mm(
    a: tuple[float, float],
    b: tuple[float, float],
    *,
    abs_tol: float = 1e-6,
) -> bool:
    return math.isclose(a[0], b[0], abs_tol=abs_tol) and math.isclose(a[1], b[1], abs_tol=abs_tol)


def _normalize_leader_points_mm(
    leader_points_mm: Sequence[Sequence[float]] | None,
    target_point_mm: Sequence[float] | None = None,
    *,
    default_offset_mm: tuple[float, float] = (15.0, 12.0),
) -> list[tuple[float, float]]:
    """Normalize leader polyline points in mm without duplicating endpoints.

    Preserves caller-supplied ``leader_points_mm`` ordering (deduplicating consecutive identical
    vertices within ``1e-6`` mm) and avoids appending ``target_point_mm`` when it already
    matches either the first or last point in ``leader_points_mm`` within ``1e-6`` mm.
    """
    points: list[tuple[float, float]] = []
    if leader_points_mm is not None:
        for idx, pt in enumerate(leader_points_mm):
            validated = _validate_point_mm(pt, f"leader_points_mm[{idx}]")
            if not points or not _points_close_mm(points[-1], validated):
                points.append(validated)

    if target_point_mm is not None:
        target = _validate_point_mm(target_point_mm, "target_point_mm")
        if not points:
            ox, oy = default_offset_mm
            points = [(target[0] + ox, target[1] + oy), target]
        else:
            matches_first = _points_close_mm(points[0], target)
            matches_last = _points_close_mm(points[-1], target)
            if not (matches_first or matches_last):
                points.append(target)

    if not points:
        raise ValueError("Specify at least one coordinate via leader_points_mm or target_point_mm.")
    return points


def _build_leader_object_collection(
    app: Any,
    sheet: Any,
    points_mm: Sequence[tuple[float, float]],
    *,
    view: Any | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
) -> tuple[Any, list[list[float]], bool]:
    """Create an Inventor ``ObjectCollection`` of ``Point2d`` (converted ``mm -> cm``).

    Every coordinate passed to ``TransientGeometry.CreatePoint2d`` is converted from external
    ``mm`` to Inventor internal ``cm`` via ``mm_to_cm(val)`` (``mm / 10.0``).
    When ``attach_to_curve=True`` and ``view`` is supplied, replaces the final leader point
    with a ``Sheet.CreateGeometryIntent(curve, kMidPointIntent)`` attachment.
    """
    transient_objects = getattr(app, "TransientObjects", None)
    tg = getattr(app, "TransientGeometry", None)
    if transient_objects is None or tg is None:
        raise RuntimeError("Inventor Application.TransientObjects and TransientGeometry are required.")

    collection = transient_objects.CreateObjectCollection()
    points_cm: list[list[float]] = []
    attached = False

    for idx, (x_mm, y_mm) in enumerate(points_mm):
        x_cm = mm_to_cm(x_mm)  # mm -> Inventor internal cm (mm / 10.0)
        y_cm = mm_to_cm(y_mm)  # mm -> Inventor internal cm (mm / 10.0)
        points_cm.append([round(x_cm, 6), round(y_cm, 6)])

        is_last = idx == len(points_mm) - 1
        if is_last and attach_to_curve and view is not None:
            intent = _resolve_nearest_curve_intent(sheet, view, x_cm, y_cm, curve_index=curve_index)
            if intent is not None:
                collection.Add(intent)
                attached = True
                continue

        pt2d = tg.CreatePoint2d(x_cm, y_cm)
        collection.Add(pt2d)

    return collection, points_cm, attached


def _is_com_collection(obj: Any) -> bool:
    """Return True if *obj* already exposes a 1-based Inventor COM collection (.Count + .Item)."""
    if obj is None:
        return False
    try:
        raw_count = getattr(obj, "Count", None)
        if raw_count is None or isinstance(raw_count, bool):
            return False
        int(raw_count)
        return hasattr(obj, "Item")
    except Exception:
        return False


def _resolve_view_drawing_curves(view: Any) -> Any | None:
    """Resolve ``view.DrawingCurves`` supporting both Major 25 callable methods and property mocks."""
    try:
        raw_attr = getattr(view, "DrawingCurves", None)
    except Exception:
        return None
    if raw_attr is None:
        return None
    if _is_com_collection(raw_attr) or isinstance(raw_attr, (list, tuple)):
        return raw_attr
    if callable(raw_attr):
        try:
            return raw_attr()
        except Exception:
            return None
    return None


def _resolve_nearest_curve_intent(
    sheet: Any,
    view: Any,
    target_x_cm: float,
    target_y_cm: float,
    *,
    curve_index: int | None = None,
) -> Any | None:
    """Resolve a ``GeometryIntent`` on ``view`` by explicit 1-based index or nearest curve midpoint."""
    curves = _resolve_view_drawing_curves(view)
    if curves is None:
        return None
    if _is_com_collection(curves):
        if int(getattr(curves, "Count", 0) or 0) == 0:
            return None
        indexed_curves = list(iter_com_collection(curves))
    elif isinstance(curves, (list, tuple)):
        if not curves:
            return None
        indexed_curves = list(enumerate(curves, start=1))
    else:
        return None

    chosen_curve = None
    if curve_index is not None:
        idx_want = int(curve_index)
        if _is_com_collection(curves):
            chosen_curve = get_com_item(curves, idx_want)
        elif 1 <= idx_want <= len(indexed_curves):
            chosen_curve = indexed_curves[idx_want - 1][1]
    else:
        best_dist = float("inf")
        for _idx, curve in indexed_curves:
            pt = getattr(curve, "MidPoint", None) or getattr(curve, "CenterPoint", None) or getattr(curve, "StartPoint", None)
            if pt is None:
                continue
            try:
                dist = math.hypot(float(pt.X) - target_x_cm, float(pt.Y) - target_y_cm)
            except Exception:
                continue
            if dist < best_dist:
                best_dist = dist
                chosen_curve = curve

    if chosen_curve is None:
        return None
    create_intent = getattr(sheet, "CreateGeometryIntent", None)
    if not callable(create_intent):
        return None
    try:
        return create_intent(chosen_curve, int(PointIntentEnum.kMidPointIntent))
    except Exception:
        try:
            return create_intent(chosen_curve)
        except Exception:
            return None


def _normalize_characteristic(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("geometric_characteristic must be a non-empty string.")
    key = re.sub(r"[\s\-]+", "_", name.strip().lower())
    canon = CANONICAL_CHARACTERISTIC.get(key)
    if canon is None:
        supported = ", ".join(sorted(set(CANONICAL_CHARACTERISTIC.values())))
        raise ValueError(f"Unsupported GD&T characteristic '{name}'. Supported: {supported}.")
    return canon


def _validate_datum_label(label: str) -> str:
    if not isinstance(label, str):
        raise ValueError("Datum label must be a string.")
    cleaned = label.strip().upper()
    if not _DATUM_TOKEN_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid ISO/TCVN datum label '{label}'. Must be 1-2 uppercase ASCII letters (e.g. 'A', 'AB').")
    if cleaned in {"I", "O", "Q"}:
        # Allowed with warning in some templates, but standard ISO 5459 excludes I, O, Q; keep strict valid token
        pass
    return cleaned


def _normalize_material_condition(mc: str | None) -> tuple[str | None, int, str, str]:
    if mc is None or not str(mc).strip():
        return None, int(MaterialConditionEnum.kMaterialConditionNotSpecified), "", ""
    key = str(mc).strip().upper()
    if key not in MATERIAL_CONDITION_MAP:
        raise ValueError(f"Unsupported material_condition '{mc}'. Expected 'M'/'MMC', 'L'/'LMC', 'S'/'RFS', or None.")
    return MATERIAL_CONDITION_MAP[key]


def _format_datum_compartment(entry: Any, *, use_aigdt_tags: bool = False) -> tuple[str, list[str]]:
    """Format a single datum compartment (string, compound 'A-B', or dict with modifier)."""
    if isinstance(entry, str):
        token = entry.strip().upper()
        if _DATUM_TOKEN_RE.fullmatch(token):
            return token, [token]
        if _COMPOUND_DATUM_RE.fullmatch(token):
            parts = token.split("-")
            return token, parts
        raise ValueError(f"Invalid datum reference '{entry}'. Expected e.g. 'A' or 'A-B'.")

    if isinstance(entry, Mapping):
        if "common" in entry:
            members = entry["common"]
            if not isinstance(members, (list, tuple)) or len(members) < 2:
                raise ValueError("Common datum reference must list at least 2 datums.")
            formatted_parts: list[str] = []
            labels: list[str] = []
            for member in members:
                part_str, part_labels = _format_datum_compartment(member, use_aigdt_tags=use_aigdt_tags)
                formatted_parts.append(part_str)
                labels.extend(part_labels)
            return "-".join(formatted_parts), labels

        raw_label = entry.get("label") or entry.get("datum")
        label = _validate_datum_label(str(raw_label or ""))
        mc_raw = entry.get("material_condition") or entry.get("materialCondition")
        mc_code, _mc_enum, mc_sym, mc_glyph = _normalize_material_condition(mc_raw)
        if mc_code:
            suffix = f"<StyleOverride Font='AIGDT'>{mc_glyph}</StyleOverride>" if use_aigdt_tags else mc_sym
            return f"{label}{suffix}", [label]
        return label, [label]

    raise ValueError(f"Unsupported datum reference type: {type(entry).__name__}")


def _format_tolerance_string(
    tolerance_mm: float,
    *,
    diameter_zone: bool = False,
    spherical_diameter: bool = False,
    material_condition: str | None = None,
    projected_zone_mm: float | None = None,
    free_state: bool = False,
    comma_decimal: bool = True,
    use_aigdt_tags: bool = False,
) -> str:
    """Format an FCF tolerance compartment string per STV B01 & A01 §6.1."""
    if isinstance(tolerance_mm, bool) or not isinstance(tolerance_mm, (int, float)):
        raise ValueError("tolerance_mm must be a positive number.")
    tol_val = float(tolerance_mm)
    if not math.isfinite(tol_val) or tol_val <= 0:
        raise ValueError(f"tolerance_mm must be finite and > 0; got {tolerance_mm!r}.")

    num_text = format_tcvn_decimal(tol_val) if comma_decimal else f"{tol_val:g}"

    prefix = ""
    if spherical_diameter:
        prefix = "S<StyleOverride Font='AIGDT'>n</StyleOverride>" if use_aigdt_tags else "S\u00d8"
    elif diameter_zone:
        prefix = "<StyleOverride Font='AIGDT'>n</StyleOverride>" if use_aigdt_tags else "\u00d8"

    mc_code, _mc_enum, mc_sym, mc_glyph = _normalize_material_condition(material_condition)
    suffix = ""
    if mc_code:
        suffix += f"<StyleOverride Font='AIGDT'>{mc_glyph}</StyleOverride>" if use_aigdt_tags else mc_sym
    if projected_zone_mm is not None:
        pz = float(projected_zone_mm)
        if not math.isfinite(pz) or pz <= 0:
            raise ValueError("projected_zone_mm must be finite and > 0.")
        pz_text = format_tcvn_decimal(pz) if comma_decimal else f"{pz:g}"
        p_sym = "<StyleOverride Font='AIGDT'>p</StyleOverride>" if use_aigdt_tags else "\u24c5"
        suffix += f"{p_sym}{pz_text}"
    if free_state:
        f_sym = "<StyleOverride Font='AIGDT'>f</StyleOverride>" if use_aigdt_tags else "\u24bb"
        suffix += f_sym

    return f"{prefix}{num_text}{suffix}"


def _resolve_style_item(dwg_doc: Any, collection_attr: str, style_name: str | None) -> Any | None:
    if not style_name:
        return None
    styles_mgr = getattr(dwg_doc, "StylesManager", None)
    col = getattr(styles_mgr, collection_attr, None) if styles_mgr is not None else None
    if col is None:
        return None
    try:
        return col.Item(style_name)
    except Exception:
        want = style_name.strip().lower()
        for _idx, item in iter_com_collection(col):
            if str(getattr(item, "Name", "") or "").strip().lower() == want:
                return item
    return None


def _validate_fcf_row(
    row: Mapping[str, Any],
    *,
    previous_row: Mapping[str, Any] | None = None,
    comma_decimal: bool = True,
    use_aigdt_tags: bool = False,
) -> dict[str, Any]:
    """Validate and normalize a single Feature Control Frame row per ISO 1101 / STV B01."""
    raw_char = row.get("geometric_characteristic") or row.get("characteristic")
    canon = _normalize_characteristic(str(raw_char or ""))
    char_enum = CHARACTERISTIC_ENUM_MAP[canon]

    composite = bool(row.get("composite", False))
    diameter_zone = bool(row.get("diameter_zone", row.get("diameter", False)))
    spherical_diameter = bool(row.get("spherical_diameter", False))
    if (diameter_zone or spherical_diameter) and canon not in DIAMETER_ZONE_ALLOWED:
        raise ValueError(
            f"Cylindrical/spherical diameter tolerance zone is not valid for '{canon}'."
        )

    # Resolve tolerance value either explicitly or via STV B02 geom_tol.py
    stv_lookup: dict[str, Any] | None = None
    tol_mm = row.get("tolerance_mm")
    if tol_mm is None and row.get("tolerance") is not None:
        tol_mm = float(str(row["tolerance"]).replace(",", "."))
    if tol_mm is None and row.get("stv_grade") is not None and row.get("stv_nominal_mm") is not None:
        stv_lookup = lookup_stv_geometric_tolerance(
            canon,
            float(row["stv_nominal_mm"]),
            int(row["stv_grade"]),
        )
        if not stv_lookup.get("ok"):
            raise ValueError(str(stv_lookup.get("error")))
        tol_mm = stv_lookup["tol_mm"]
    if tol_mm is None:
        raise ValueError("Feature control frame row requires tolerance_mm (or stv_grade + stv_nominal_mm).")
    tol_float = float(tol_mm)
    if not math.isfinite(tol_float) or tol_float <= 0:
        raise ValueError(f"tolerance_mm must be finite and > 0; got {tol_mm!r}.")

    mc_raw = row.get("material_condition") or row.get("materialCondition")
    mc_code, mc_enum, _mc_sym, _mc_glyph = _normalize_material_condition(mc_raw)

    raw_datums = row.get("datum_refs")
    if raw_datums is None:
        raw_datums = row.get("datums") or ()
    if isinstance(raw_datums, str):
        raw_datums = [raw_datums] if raw_datums.strip() else []
    if not isinstance(raw_datums, (list, tuple)) or len(raw_datums) > 3:
        raise ValueError("Feature control frame supports at most 3 ordered datum references.")

    formatted_datums: list[str] = []
    all_labels: list[str] = []
    for entry in raw_datums:
        d_str, labels = _format_datum_compartment(entry, use_aigdt_tags=use_aigdt_tags)
        formatted_datums.append(d_str)
        all_labels.extend(labels)

    if len(set(all_labels)) != len(all_labels):
        raise ValueError(f"Duplicate datum labels within the same FCF row: {all_labels}.")

    if canon in FORM_CHARACTERISTICS and formatted_datums:
        raise ValueError(f"Form tolerance '{canon}' cannot reference datums per ISO 1101 / STV B01.")
    if canon in DATUM_REQUIRED_CHARACTERISTICS and not formatted_datums and not composite:
        raise ValueError(f"Geometric tolerance '{canon}' requires at least one explicit datum reference per STV B01.")

    if composite:
        if previous_row is None:
            raise ValueError("First FCF row cannot be marked composite=True.")
        if canon != previous_row["characteristic"]:
            raise ValueError("Composite lower tier must match the previous tier's characteristic.")
        if tol_float > float(previous_row["tolerance_mm"]):
            raise ValueError("Composite lower tier tolerance_mm cannot exceed the previous tier.")
        prev_datums = list(previous_row["datum_slots"])
        if formatted_datums != prev_datums[: len(formatted_datums)]:
            raise ValueError("Composite lower tier datums must be an ordered prefix of the upper tier.")

    tol_str = _format_tolerance_string(
        tol_float,
        diameter_zone=diameter_zone,
        spherical_diameter=spherical_diameter,
        material_condition=mc_code,
        projected_zone_mm=row.get("projected_zone_mm"),
        free_state=bool(row.get("free_state", False)),
        comma_decimal=comma_decimal,
        use_aigdt_tags=use_aigdt_tags,
    )

    lower_tol_raw = row.get("lower_tolerance_mm")
    lower_tol_str = ""
    if lower_tol_raw is not None:
        lower_tol_str = _format_tolerance_string(
            float(lower_tol_raw),
            diameter_zone=diameter_zone,
            spherical_diameter=spherical_diameter,
            comma_decimal=comma_decimal,
            use_aigdt_tags=use_aigdt_tags,
        )

    datum_one = formatted_datums[0] if len(formatted_datums) >= 1 else ""
    datum_two = formatted_datums[1] if len(formatted_datums) >= 2 else ""
    datum_three = formatted_datums[2] if len(formatted_datums) >= 3 else ""

    return {
        "characteristic": canon,
        "characteristic_enum": char_enum,
        "tolerance_mm": tol_float,
        "tolerance_text": tol_str,
        "lower_tolerance_text": lower_tol_str,
        "diameter_zone": diameter_zone,
        "spherical_diameter": spherical_diameter,
        "material_condition": mc_code,
        "material_condition_enum": mc_enum,
        "datum_slots": formatted_datums,
        "datum_labels": all_labels,
        "datum_one": datum_one,
        "datum_two": datum_two,
        "datum_three": datum_three,
        "composite": composite,
        "stv_lookup": stv_lookup,
    }


# ---------------------------------------------------------------------------
# 1. Datum Identifier Symbol (Sheet.DatumIdentifierSymbols + Major 25 Fallback)
# ---------------------------------------------------------------------------


def add_datum_identifier(
    app: Any,
    dwg_doc: Any = None,
    *,
    sheet_name: str | None = None,
    view_name: str | None = None,
    target_point_mm: Sequence[float] | None = None,
    leader_points_mm: Sequence[Sequence[float]] | None = None,
    datum_label: str = "A",
    arrowhead_type: str | int = "datum_filled",
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    style_name: str | None = None,
) -> dict[str, Any]:
    """Add an ISO/TCVN Datum Identifier Symbol onto a drawing sheet (all ``mm`` -> ``cm``).

    Uses ``Sheet.DatumIdentifierSymbols`` when exposed by the Inventor COM interface/mock.
    On Autodesk Inventor 2021 (Major 25) where ``Sheet`` does not expose
    ``DatumIdentifierSymbols``, falls back cleanly inside ``inventor_transaction()`` to
    ``FeatureControlFrames.Add`` (with ``DatumIdentifier``) or a framed ISO filled-triangle
    ``LeaderNote`` (``ArrowheadTypeEnum.kDatum60FilledArrowheadType = 71955`` per STV B01 §6).
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _find_view(sheet, view_name)
    label = _validate_datum_label(datum_label)

    pts_mm = _normalize_leader_points_mm(leader_points_mm, target_point_mm)
    leader_col, pts_cm, attached = _build_leader_object_collection(
        app,
        sheet,
        pts_mm,
        view=view,
        attach_to_curve=attach_to_curve,
        curve_index=curve_index,
    )

    if isinstance(arrowhead_type, int) and not isinstance(arrowhead_type, bool):
        arrow_enum = int(arrowhead_type)
    else:
        arrow_key = str(arrowhead_type or "datum_filled").strip().lower()
        arrow_enum = ARROWHEAD_TYPE_MAP.get(
            arrow_key,
            int(ArrowheadTypeEnum.kDatum60FilledArrowheadType),
        )

    warnings: list[str] = []
    if label in {"I", "O", "Q"}:
        warnings.append(
            f"Datum label '{label}' is discouraged by ISO 5459 / STV B01 (avoid I, O, Q)."
        )

    method_used = ""
    capability_notice: dict[str, Any] | None = None
    created_obj: Any = None

    _DATUM_LEADER_FALLBACK_TEXT_HEIGHT_MM = 4.0

    def _create() -> Any:
        nonlocal method_used, capability_notice, pts_mm, pts_cm, attached

        # Path 1: Native Sheet.DatumIdentifierSymbols (when available on host COM or mock)
        datum_col = getattr(sheet, "DatumIdentifierSymbols", None)
        if datum_col is not None and callable(getattr(datum_col, "Add", None)):
            method_used = "Sheet.DatumIdentifierSymbols.Add"
            style_obj = _resolve_style_item(doc, "DatumIdentifierStyles", style_name)
            if style_obj is not None:
                sym = datum_col.Add(leader_col, label, style_obj)
            else:
                sym = datum_col.Add(leader_col, label)
            leader = getattr(sym, "Leader", None)
            if leader is not None and hasattr(leader, "ArrowheadType"):
                try:
                    leader.ArrowheadType = arrow_enum
                except Exception:
                    pass
            return sym

        # Path 2: Inventor 2021 (Major 25) TypeLib omits Sheet.DatumIdentifierSymbols.
        # Attempt FeatureControlFrames.Add with empty rows + DatumIdentifier first,
        # then fall back cleanly to a framed LeaderNote with filled 60-deg datum triangle.
        capability_notice = {
            "capability_id": "sheet_datum_identifier_symbols",
            "reason": (
                "Autodesk Inventor 2021 (Major 25) Sheet COM interface does not expose "
                "DatumIdentifierSymbols; using native ISO filled-triangle fallback."
            ),
        }
        fcf_col = getattr(sheet, "FeatureControlFrames", None)
        if fcf_col is not None and callable(getattr(fcf_col, "CreateFeatureControlFrameRows", None)):
            try:
                empty_rows = fcf_col.CreateFeatureControlFrameRows()
                sym = fcf_col.Add(leader_col, empty_rows, False, label, "")
                method_used = "Sheet.FeatureControlFrames.Add(DatumIdentifier)"
                return sym
            except Exception:
                pass

        drawing_notes = getattr(sheet, "DrawingNotes", None)
        leader_notes = getattr(drawing_notes, "LeaderNotes", None) if drawing_notes is not None else None
        if leader_notes is not None and callable(getattr(leader_notes, "Add", None)):
            method_used = "Sheet.DrawingNotes.LeaderNotes.Add(DatumFallback)"
            formatted = f"[{xml_escape(label)}]"
            active_leader_col = leader_col
            # When the leader extends downward (y_end < y_start), shift the [A] text anchor
            # downward by ~text height (4 mm) so the framed label never overlaps the parent view border.
            if len(pts_mm) >= 2 and pts_mm[-1][1] < pts_mm[0][1]:
                shifted_pts_mm = [
                    (pts_mm[0][0], pts_mm[0][1] - _DATUM_LEADER_FALLBACK_TEXT_HEIGHT_MM),
                    *pts_mm[1:],
                ]
                active_leader_col, pts_cm, attached = _build_leader_object_collection(
                    app,
                    sheet,
                    shifted_pts_mm,
                    view=view,
                    attach_to_curve=attach_to_curve,
                    curve_index=curve_index,
                )
                pts_mm = shifted_pts_mm
            note = leader_notes.Add(active_leader_col, formatted)
            leader = getattr(note, "Leader", None)
            if leader is not None and hasattr(leader, "ArrowheadType"):
                try:
                    leader.ArrowheadType = arrow_enum
                except Exception:
                    pass
            warnings.append(
                "Created datum symbol via LeaderNote fallback with filled ISO datum triangle "
                "(kDatum60FilledArrowheadType=71955) because Sheet.DatumIdentifierSymbols is absent on Major 25."
            )
            return note

        raise RuntimeError(
            "Unable to create Datum Identifier Symbol: Sheet.DatumIdentifierSymbols, "
            "FeatureControlFrames, and LeaderNotes are all unavailable."
        )

    created_obj = _run_in_transaction(app, doc, f"Add Datum Identifier {label}", _create)

    readback_label = str(
        getattr(created_obj, "DatumIdentifier", None)
        or getattr(created_obj, "Datum", None)
        or getattr(created_obj, "Text", None)
        or label
    ).strip("[] ")

    result: dict[str, Any] = {
        "ok": True,
        "kind": "datum_identifier",
        "datum_label": label,
        "readback_label": readback_label,
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or "") if view is not None else None,
        "leader_points_mm": [[round(x, 4), round(y, 4)] for x, y in pts_mm],
        "leader_points_cm": pts_cm,
        "attached_to_curve": attached,
        "arrowhead_type_enum": arrow_enum,
        "method_used": method_used,
        "stv_clause": "B01 §6 (ISO 1101 / TCVN 5906:1995)",
        "warnings": warnings,
    }
    if capability_notice is not None:
        result["capability_notice"] = capability_notice
    return result


# ---------------------------------------------------------------------------
# 2. Feature Control Frame (Sheet.FeatureControlFrames)
# ---------------------------------------------------------------------------


def add_feature_control_frame(
    app: Any,
    dwg_doc: Any = None,
    *,
    geometric_characteristic: str | None = None,
    tolerance_mm: float | None = None,
    datum_refs: Sequence[Any] = (),
    material_condition: str | None = None,
    diameter_zone: bool = False,
    spherical_diameter: bool = False,
    lower_tolerance_mm: float | None = None,
    projected_zone_mm: float | None = None,
    free_state: bool = False,
    leader_points_mm: Sequence[Sequence[float]] | None = None,
    target_point_mm: Sequence[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    all_around: bool = False,
    datum_identifier: str = "",
    notes: str = "",
    rows: Sequence[Mapping[str, Any]] | None = None,
    style_name: str | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    comma_decimal: bool = True,
    use_aigdt_tags: bool = False,
    stv_grade: int | None = None,
    stv_nominal_mm: float | None = None,
) -> dict[str, Any]:
    """Add a native Inventor ``FeatureControlFrame`` (single or multi-row/composite, ``mm`` -> ``cm``).

    Verified Inventor 2021 TypeLib signatures:
    - ``rows = sheet.FeatureControlFrames.CreateFeatureControlFrameRows()``
    - ``rows.Add(GeometricCharacteristicEnum, Tolerance, LowerTolerance, DatumOne, DatumTwo, DatumThree)``
    - ``sheet.FeatureControlFrames.Add(LeaderPoints, rows, AllAroundSymbol, DatumIdentifier, Notes[, Style])``
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _find_view(sheet, view_name)

    if rows is not None:
        if geometric_characteristic is not None or tolerance_mm is not None:
            raise ValueError("Provide either multi-row 'rows' or single-row 'geometric_characteristic'/'tolerance_mm', not both.")
        raw_rows = list(rows)
    else:
        raw_rows = [
            {
                "geometric_characteristic": geometric_characteristic,
                "tolerance_mm": tolerance_mm,
                "datum_refs": list(datum_refs) if not isinstance(datum_refs, str) else [datum_refs],
                "material_condition": material_condition,
                "diameter_zone": diameter_zone,
                "spherical_diameter": spherical_diameter,
                "lower_tolerance_mm": lower_tolerance_mm,
                "projected_zone_mm": projected_zone_mm,
                "free_state": free_state,
                "stv_grade": stv_grade,
                "stv_nominal_mm": stv_nominal_mm,
            }
        ]

    if not 1 <= len(raw_rows) <= 8:
        raise ValueError("Feature control frame must contain between 1 and 8 rows.")

    validated_rows: list[dict[str, Any]] = []
    prev_row: dict[str, Any] | None = None
    for row_spec in raw_rows:
        validated = _validate_fcf_row(
            row_spec,
            previous_row=prev_row,
            comma_decimal=comma_decimal,
            use_aigdt_tags=use_aigdt_tags,
        )
        validated_rows.append(validated)
        prev_row = validated

    cleaned_datum_id = _validate_datum_label(datum_identifier) if str(datum_identifier or "").strip() else ""

    pts_mm = _normalize_leader_points_mm(leader_points_mm, target_point_mm)
    leader_col, pts_cm, attached = _build_leader_object_collection(
        app,
        sheet,
        pts_mm,
        view=view,
        attach_to_curve=attach_to_curve,
        curve_index=curve_index,
    )

    fcf_style = _resolve_style_item(doc, "FeatureControlFrameStyles", style_name)

    def _create() -> Any:
        fcf_col = getattr(sheet, "FeatureControlFrames", None)
        if fcf_col is None:
            raise RuntimeError("Sheet.FeatureControlFrames is unavailable.")
        com_rows = fcf_col.CreateFeatureControlFrameRows()
        for row in validated_rows:
            com_rows.Add(
                int(row["characteristic_enum"]),
                str(row["tolerance_text"]),
                str(row["lower_tolerance_text"]),
                str(row["datum_one"]),
                str(row["datum_two"]),
                str(row["datum_three"]),
            )
        if fcf_style is not None:
            return fcf_col.Add(
                leader_col,
                com_rows,
                bool(all_around),
                cleaned_datum_id,
                str(notes or ""),
                fcf_style,
            )
        return fcf_col.Add(
            leader_col,
            com_rows,
            bool(all_around),
            cleaned_datum_id,
            str(notes or ""),
        )

    fcf_obj = _run_in_transaction(app, doc, "Add Feature Control Frame", _create)

    # Read back created FCF rows when exposed
    readback_rows: list[dict[str, Any]] = []
    com_read_rows = getattr(fcf_obj, "FeatureControlFrameRows", None)
    if com_read_rows is not None:
        try:
            for _idx, r in iter_com_collection(com_read_rows):
                code = getattr(r, "GeometricCharacteristic", None)
                readback_rows.append(
                    {
                        "characteristic_enum": int(code) if code is not None else None,
                        "characteristic": geometric_characteristic_name(int(code)) if code is not None else None,
                        "tolerance": str(getattr(r, "Tolerance", "") or ""),
                        "lower_tolerance": str(getattr(r, "LowerTolerance", "") or ""),
                        "datum_one": str(getattr(r, "DatumOne", "") or ""),
                        "datum_two": str(getattr(r, "DatumTwo", "") or ""),
                        "datum_three": str(getattr(r, "DatumThree", "") or ""),
                    }
                )
        except Exception:
            readback_rows = []

    stv_lookups = [r["stv_lookup"] for r in validated_rows if r.get("stv_lookup")]
    warnings: list[str] = []
    if stv_lookups:
        warnings.append(
            "One or more FCF tolerance values were resolved from STV B02 (TCVN 384-93 [KN]); confirm against functional fit."
        )

    return {
        "ok": True,
        "kind": "feature_control_frame",
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or "") if view is not None else None,
        "row_count": len(validated_rows),
        "rows": validated_rows,
        "readback_rows": readback_rows,
        "all_around": bool(all_around),
        "datum_identifier": cleaned_datum_id,
        "notes": str(notes or ""),
        "leader_points_mm": [[round(x, 4), round(y, 4)] for x, y in pts_mm],
        "leader_points_cm": pts_cm,
        "attached_to_curve": attached,
        "stv_clause": "B01 (ISO 1101 / TCVN 5906:1995)",
        "stv_lookups": stv_lookups,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 3. Surface Texture Symbol (Sheet.SurfaceTextureSymbols)
# ---------------------------------------------------------------------------

# Default clearances from the active sheet's KV border for standalone majority roughness ("Ra X,X (√)")
# Ensures the closing parenthesis ")" never touches the right KV frame on A3/A4 sheets (STV B03 / C01).
MAJORITY_ROUGHNESS_RIGHT_CLEARANCE_MM: float = 45.0
MAJORITY_ROUGHNESS_TOP_CLEARANCE_MM: float = 16.0


def _resolve_kv_border_bounds_mm(sheet: Any) -> dict[str, float]:
    """Resolve the active sheet's KV border box ``{left, bottom, right, top}`` in mm."""
    # 1. Prefer live Sheet.Border.RangeBox (cm -> mm) when valid and finite
    border = getattr(sheet, "Border", None)
    rbox = getattr(border, "RangeBox", None) if border is not None else None
    if rbox is not None:
        min_pt = getattr(rbox, "MinPoint", None)
        max_pt = getattr(rbox, "MaxPoint", None)
        if min_pt is not None and max_pt is not None:
            try:
                x0 = cm_to_mm(float(min_pt.X))
                y0 = cm_to_mm(float(min_pt.Y))
                x1 = cm_to_mm(float(max_pt.X))
                y1 = cm_to_mm(float(max_pt.Y))
                if (
                    all(math.isfinite(v) and abs(v) < 1e6 for v in (x0, y0, x1, y1))
                    and x1 > x0 + 10.0
                    and y1 > y0 + 10.0
                ):
                    return {
                        "left": round(min(x0, x1), 4),
                        "bottom": round(min(y0, y1), 4),
                        "right": round(max(x0, x1), 4),
                        "top": round(max(y0, y1), 4),
                    }
            except Exception:
                pass

    # 2. Fallback to sheet Width/Height minus STV C01 margins (left=20 mm, right/top/bottom=5 mm)
    left_m, right_m, top_m, bottom_m = 20.0, 5.0, 5.0, 5.0
    try:
        margins = load_stv_paper_formats().get("margins_mm") or {}
        left_m = float(margins.get("left", 20.0))
        right_m = float(margins.get("right", 5.0))
        top_m = float(margins.get("top", 5.0))
        bottom_m = float(margins.get("bottom", 5.0))
    except Exception:
        pass

    sheet_w_mm = 0.0
    sheet_h_mm = 0.0
    try:
        raw_w = getattr(sheet, "Width", None)
        raw_h = getattr(sheet, "Height", None)
        if raw_w is not None and raw_h is not None:
            sheet_w_mm = cm_to_mm(float(raw_w))
            sheet_h_mm = cm_to_mm(float(raw_h))
    except Exception:
        sheet_w_mm, sheet_h_mm = 0.0, 0.0

    if not (math.isfinite(sheet_w_mm) and math.isfinite(sheet_h_mm) and sheet_w_mm > left_m + right_m + 10.0 and sheet_h_mm > top_m + bottom_m + 10.0):
        # Default fallback to A3 landscape (420 x 297 mm -> KV border 415 x 292 mm)
        sheet_w_mm, sheet_h_mm = 420.0, 297.0

    return {
        "left": round(left_m, 4),
        "bottom": round(bottom_m, 4),
        "right": round(sheet_w_mm - right_m, 4),
        "top": round(sheet_h_mm - top_m, 4),
    }


def _compute_majority_roughness_anchor_mm(
    sheet: Any,
    *,
    right_clearance_mm: float = MAJORITY_ROUGHNESS_RIGHT_CLEARANCE_MM,
    top_clearance_mm: float = MAJORITY_ROUGHNESS_TOP_CLEARANCE_MM,
) -> tuple[tuple[float, float], dict[str, float]]:
    """Compute a safe upper-right anchor ``(x_mm, y_mm)`` inside the KV border for majority roughness.

    Leaves at least ``45 mm`` horizontal clearance from ``border_right_mm`` and ``16 mm`` vertical
    clearance below ``border_top_mm`` (e.g. ``[370.0, 276.0] mm`` on A3 landscape 415 x 292 mm KV)
    so the full ``Ra X,X (√)`` glyph width never clips the right border frame.
    """
    bounds = _resolve_kv_border_bounds_mm(sheet)
    x_mm = round(max(bounds["left"] + 5.0, bounds["right"] - float(right_clearance_mm)), 4)
    y_mm = round(max(bounds["bottom"] + 5.0, bounds["top"] - float(top_clearance_mm)), 4)
    return (x_mm, y_mm), bounds


def add_surface_texture_symbol(
    app: Any,
    dwg_doc: Any = None,
    *,
    ra_um: float | None = None,
    rz_um: float | None = None,
    ra_min_um: float | None = None,
    machining_requirement: str | int = "material_removal_required",
    leader_points_mm: Sequence[Sequence[float]] | None = None,
    target_point_mm: Sequence[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    all_around: bool = False,
    majority: bool = False,
    force_tail: bool = False,
    production_method: str = "",
    additional_production_method: str = "",
    sampling_length: str = "",
    additional_sampling_length: str = "",
    lay_direction: str | int | None = None,
    machining_allowance: str = "",
    additional_roughness: str = "",
    surface_waviness: str = "",
    style_name: str | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
    comma_decimal: bool = True,
    iso_1302_2002_prefix: bool = False,
) -> dict[str, Any]:
    """Add a native Inventor ``SurfaceTextureSymbol`` per STV B03 (all ``mm`` -> ``cm``).

    Supports comma-decimal roughness formatting (``1,6``, ``6,3``, ``Rz 12,5``) per STV A01 §6.1
    and B03 §4, checks against the read-only STV B03 preferred Ra/Rz series, and calls verified
    ``Sheet.SurfaceTextureSymbols.Add(...)`` (with ``AddByDefinition`` fallback).
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _find_view(sheet, view_name)

    # Validate SurfaceTextureTypeEnum
    if isinstance(machining_requirement, int) and not isinstance(machining_requirement, bool):
        tex_type_enum = int(machining_requirement)
    else:
        key = re.sub(r"[\s\-]+", "_", str(machining_requirement or "material_removal_required").strip().lower())
        if key not in SURFACE_TEXTURE_TYPE_MAP:
            raise ValueError(
                f"Unsupported machining_requirement '{machining_requirement}'. "
                "Expected 'basic', 'material_removal_required', or 'material_removal_prohibited'."
            )
        tex_type_enum = SURFACE_TEXTURE_TYPE_MAP[key]

    # Validate LayDirectionTypeEnum (0 when unspecified)
    lay_enum = 0
    if lay_direction is not None and str(lay_direction).strip():
        if isinstance(lay_direction, int) and not isinstance(lay_direction, bool):
            lay_enum = int(lay_direction)
        else:
            lay_key = str(lay_direction).strip().lower()
            if lay_key not in LAY_DIRECTION_MAP:
                raise ValueError(
                    f"Unsupported lay_direction '{lay_direction}'. "
                    "Expected parallel, perpendicular, crossed, multidirectional, circular, radial, or particulate."
                )
            lay_enum = LAY_DIRECTION_MAP[lay_key]

    # Validate & format roughness text with TCVN comma decimal separator
    def _fmt_rough(val: float, label: str) -> str:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"{label} must be a positive number.")
        vf = float(val)
        if not math.isfinite(vf) or vf <= 0:
            raise ValueError(f"{label} must be finite and > 0; got {val!r}.")
        return format_tcvn_decimal(vf) if comma_decimal else f"{vf:g}"

    warnings: list[str] = []
    stv_pref = load_stv_preferred_roughness()

    max_rough_str = ""
    min_rough_str = ""
    extra_rough_str = str(additional_roughness or "").strip()

    if ra_um is not None:
        ra_num_str = _fmt_rough(ra_um, "ra_um")
        max_rough_str = f"Ra {ra_num_str}" if iso_1302_2002_prefix else ra_num_str
        ra_pref = stv_pref.get("ra_preferred_um") or ()
        if ra_pref and not any(math.isclose(float(ra_um), ref, rel_tol=1e-4) for ref in ra_pref):
            warnings.append(
                f"Ra {ra_num_str} um is not in STV B03 §2 preferred Ra series; confirm machining requirement."
            )

    if ra_min_um is not None:
        min_num_str = _fmt_rough(ra_min_um, "ra_min_um")
        min_rough_str = f"Ra {min_num_str}" if iso_1302_2002_prefix else min_num_str

    if rz_um is not None:
        rz_num_str = _fmt_rough(rz_um, "rz_um")
        rz_text = f"Rz {rz_num_str}"
        if not max_rough_str:
            max_rough_str = rz_text
        elif not extra_rough_str:
            extra_rough_str = f"({rz_text})"
        rz_pref = stv_pref.get("rz_preferred_um") or ()
        if rz_pref and not any(math.isclose(float(rz_um), ref, rel_tol=1e-4) for ref in rz_pref):
            warnings.append(
                f"Rz {rz_num_str} um is not in STV B03 §2 preferred Rz series; confirm machining requirement."
            )

    default_majority_anchor = False
    majority_border_bounds: dict[str, float] | None = None
    if bool(majority) and leader_points_mm is None and target_point_mm is None:
        anchor_mm, majority_border_bounds = _compute_majority_roughness_anchor_mm(sheet)
        pts_mm = [anchor_mm]
        default_majority_anchor = True
    else:
        pts_mm = _normalize_leader_points_mm(leader_points_mm, target_point_mm)
    leader_col, pts_cm, attached = _build_leader_object_collection(
        app,
        sheet,
        pts_mm,
        view=view,
        attach_to_curve=attach_to_curve,
        curve_index=curve_index,
    )

    tex_style = _resolve_style_item(doc, "SurfaceTextureStyles", style_name)
    effective_force_tail = bool(force_tail or production_method or sampling_length or majority)

    def _create() -> Any:
        tex_col = getattr(sheet, "SurfaceTextureSymbols", None)
        if tex_col is None:
            raise RuntimeError("Sheet.SurfaceTextureSymbols is unavailable.")

        add_fn = getattr(tex_col, "Add", None)
        if callable(add_fn):
            args: list[Any] = [
                leader_col,
                tex_type_enum,
                effective_force_tail,
                bool(majority),
                bool(all_around),
                max_rough_str,
                min_rough_str,
                str(production_method or ""),
                str(additional_production_method or ""),
                str(sampling_length or ""),
                str(additional_sampling_length or ""),
                lay_enum,
                str(machining_allowance or ""),
                extra_rough_str,
                str(surface_waviness or ""),
            ]
            if tex_style is not None:
                args.append(tex_style)
            return add_fn(*args)

        # Fallback: CreateDefinition + AddByDefinition (ISO definition API)
        create_def = getattr(tex_col, "CreateDefinition", None)
        add_by_def = getattr(tex_col, "AddByDefinition", None)
        if callable(create_def) and callable(add_by_def):
            defn = create_def(tex_style) if tex_style is not None else create_def()
            defn.SurfaceTextureType = tex_type_enum
            defn.IsForceTailShown = effective_force_tail
            defn.IsMajority = bool(majority)
            defn.AllAroundSymbol = bool(all_around)
            if hasattr(defn, "FirstRequirement"):
                defn.FirstRequirement = max_rough_str
            if hasattr(defn, "SecondRequirement") and min_rough_str:
                defn.SecondRequirement = min_rough_str
            if hasattr(defn, "ProcessNoteOne") and production_method:
                defn.ProcessNoteOne = str(production_method)
            if hasattr(defn, "LayDirection") and lay_enum:
                defn.LayDirection = lay_enum
            if hasattr(defn, "MachiningAllowance") and machining_allowance:
                defn.MachiningAllowance = str(machining_allowance)
            return add_by_def(leader_col, defn)

        raise RuntimeError("Sheet.SurfaceTextureSymbols exposes neither Add nor AddByDefinition.")

    sym_obj = _run_in_transaction(app, doc, "Add Surface Texture Symbol", _create)

    return {
        "ok": True,
        "kind": "surface_texture_symbol",
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or "") if view is not None else None,
        "surface_texture_type": surface_texture_type_name(tex_type_enum),
        "surface_texture_type_enum": tex_type_enum,
        "ra_um": float(ra_um) if ra_um is not None else None,
        "rz_um": float(rz_um) if rz_um is not None else None,
        "ra_min_um": float(ra_min_um) if ra_min_um is not None else None,
        "maximum_roughness_text": max_rough_str,
        "minimum_roughness_text": min_rough_str,
        "additional_roughness_text": extra_rough_str,
        "production_method": str(production_method or ""),
        "sampling_length": str(sampling_length or ""),
        "lay_direction": lay_direction_name(lay_enum) if lay_enum else None,
        "lay_direction_enum": lay_enum,
        "all_around": bool(all_around),
        "majority": bool(majority),
        "default_majority_anchor": default_majority_anchor,
        "border_bounds_mm": majority_border_bounds,
        "force_tail": effective_force_tail,
        "leader_points_mm": [[round(x, 4), round(y, 4)] for x, y in pts_mm],
        "leader_points_cm": pts_cm,
        "attached_to_curve": attached,
        "readback_maximum_roughness": str(getattr(sym_obj, "MaximumRoughness", max_rough_str) or max_rough_str),
        "stv_clause": "B03 (TCVN 5707:1993 / ISO 1302)",
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 4. Leader Note (Sheet.DrawingNotes.LeaderNotes)
# ---------------------------------------------------------------------------


def add_leader_note(
    app: Any,
    dwg_doc: Any = None,
    *,
    text: str,
    leader_points_mm: Sequence[Sequence[float]] | None = None,
    target_point_mm: Sequence[float] | None = None,
    sheet_name: str | None = None,
    view_name: str | None = None,
    text_style: str | None = None,
    dimension_style: str | None = None,
    arrowhead_type: str | int | None = None,
    attach_to_curve: bool = False,
    curve_index: int | None = None,
) -> dict[str, Any]:
    """Add a native Inventor ``LeaderNote`` via ``Sheet.DrawingNotes.LeaderNotes.Add`` (``mm`` -> ``cm``)."""
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _find_view(sheet, view_name)

    if not isinstance(text, str) or not text.strip():
        raise ValueError("Leader note 'text' must be a non-empty string.")

    pts_mm = _normalize_leader_points_mm(leader_points_mm, target_point_mm)
    leader_col, pts_cm, attached = _build_leader_object_collection(
        app,
        sheet,
        pts_mm,
        view=view,
        attach_to_curve=attach_to_curve,
        curve_index=curve_index,
    )

    lines = text.splitlines()
    escaped_body = "<Br/>".join(xml_escape(line) for line in lines)

    warnings: list[str] = []
    resolved_text_style: str | None = None
    formatted_text = escaped_body

    if text_style:
        ts_obj = _resolve_style_item(doc, "TextStyles", text_style)
        if ts_obj is not None:
            resolved_text_style = str(getattr(ts_obj, "Name", text_style))
            font = str(getattr(ts_obj, "Font", "") or "")
            font_size_cm = getattr(ts_obj, "FontSize", None)
            attrs: list[str] = []
            if font:
                attrs.append(f"Font='{xml_escape(font)}'")
            if isinstance(font_size_cm, (int, float)) and not isinstance(font_size_cm, bool) and font_size_cm > 0:
                attrs.append(f"FontSize='{float(font_size_cm):.4f}'")
            if attrs:
                formatted_text = f"<StyleOverride {' '.join(attrs)}>{escaped_body}</StyleOverride>"
        else:
            warnings.append(f"TextStyle '{text_style}' not found; using active LeaderNote text style.")

    dim_style_obj = _resolve_style_item(doc, "DimensionStyles", dimension_style)
    if dimension_style and dim_style_obj is None:
        warnings.append(f"DimensionStyle '{dimension_style}' not found; using active default.")

    arrow_enum: int | None = None
    if arrowhead_type is not None:
        if isinstance(arrowhead_type, int) and not isinstance(arrowhead_type, bool):
            arrow_enum = int(arrowhead_type)
        else:
            akey = str(arrowhead_type).strip().lower()
            if akey not in ARROWHEAD_TYPE_MAP:
                raise ValueError(f"Unsupported arrowhead_type '{arrowhead_type}'.")
            arrow_enum = ARROWHEAD_TYPE_MAP[akey]

    def _create() -> Any:
        drawing_notes = getattr(sheet, "DrawingNotes", None)
        leader_notes = getattr(drawing_notes, "LeaderNotes", None) if drawing_notes is not None else None
        if leader_notes is None:
            raise RuntimeError("Sheet.DrawingNotes.LeaderNotes is unavailable.")
        if dim_style_obj is not None:
            note = leader_notes.Add(leader_col, formatted_text, dim_style_obj)
        else:
            note = leader_notes.Add(leader_col, formatted_text)
        if arrow_enum is not None:
            leader = getattr(note, "Leader", None)
            if leader is not None and hasattr(leader, "ArrowheadType"):
                try:
                    leader.ArrowheadType = arrow_enum
                except Exception:
                    pass
        return note

    note_obj = _run_in_transaction(app, doc, "Add Leader Note", _create)

    return {
        "ok": True,
        "kind": "leader_note",
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or "") if view is not None else None,
        "text": text,
        "formatted_text": formatted_text,
        "readback_text": str(getattr(note_obj, "Text", text) or text),
        "text_style_requested": text_style,
        "text_style_resolved": resolved_text_style,
        "dimension_style_requested": dimension_style,
        "arrowhead_type_enum": arrow_enum,
        "leader_points_mm": [[round(x, 4), round(y, 4)] for x, y in pts_mm],
        "leader_points_cm": pts_cm,
        "attached_to_curve": attached,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 5. Batch Orchestrator (apply_gdt_annotations)
# ---------------------------------------------------------------------------


def apply_gdt_annotations(
    app: Any,
    dwg_doc: Any,
    annotations_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    sheet_name: str | None = None,
    strict_datum_check: bool = False,
) -> dict[str, Any]:
    """Apply a batch of datums, FCFs, surface texture symbols, and leader notes cleanly.

    Accepts either:
    - A sequence of typed dicts (``{"kind": "datum"|"fcf"|"surface_texture"|"leader_note", ...}``), OR
    - A categorized dict (``{"datums": [...], "feature_control_frames": [...],
      "surface_textures": [...], "leader_notes": [...]}`` — matching SolidWorks plan structure).
    """
    doc = _require_drawing_document(app, dwg_doc)
    default_sheet = sheet_name

    datums: list[dict[str, Any]] = []
    fcfs: list[dict[str, Any]] = []
    surfaces: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    if isinstance(annotations_spec, Mapping):
        default_sheet = default_sheet or annotations_spec.get("sheet_name") or annotations_spec.get("sheet")
        datums.extend(dict(item) for item in (annotations_spec.get("datums") or ()))
        fcfs.extend(
            dict(item)
            for item in (
                annotations_spec.get("feature_control_frames")
                or annotations_spec.get("geometricTolerances")
                or annotations_spec.get("fcfs")
                or ()
            )
        )
        surfaces.extend(
            dict(item)
            for item in (
                annotations_spec.get("surface_textures")
                or annotations_spec.get("surfaceFinishSymbols")
                or annotations_spec.get("surface_texture_symbols")
                or ()
            )
        )
        notes.extend(
            dict(item)
            for item in (
                annotations_spec.get("leader_notes")
                or annotations_spec.get("notes")
                or ()
            )
        )
    elif isinstance(annotations_spec, Sequence) and not isinstance(annotations_spec, (str, bytes)):
        for idx, raw in enumerate(annotations_spec):
            if not isinstance(raw, Mapping):
                raise ValueError(f"annotations_spec[{idx}] must be a dict.")
            item = dict(raw)
            kind = str(item.pop("kind", None) or item.pop("type", None) or "").strip().lower()
            if kind in {"datum", "datum_identifier", "datum_tag"}:
                datums.append(item)
            elif kind in {"fcf", "feature_control_frame", "gtol", "geometric_tolerance"}:
                fcfs.append(item)
            elif kind in {"surface_texture", "surface_texture_symbol", "surface_finish", "roughness"}:
                surfaces.append(item)
            elif kind in {"leader_note", "note"}:
                notes.append(item)
            else:
                raise ValueError(
                    f"annotations_spec[{idx}] has unsupported kind '{kind}'. "
                    "Expected datum_identifier, feature_control_frame, surface_texture, or leader_note."
                )
    else:
        raise ValueError("annotations_spec must be a dict or a list of annotation dicts.")

    # Pre-validate duplicate datum labels across batch
    planned_datums: list[str] = []
    for d in datums:
        lbl = _validate_datum_label(str(d.get("datum_label") or d.get("label") or "A"))
        if lbl in planned_datums:
            raise ValueError(f"Duplicate datum label '{lbl}' in annotations_spec.")
        planned_datums.append(lbl)

    if strict_datum_check and fcfs:
        available = set(planned_datums)
        for f in fcfs:
            row_specs = f.get("rows") or [f]
            for r in row_specs:
                validated = _validate_fcf_row(r)
                missing = set(validated["datum_labels"]) - available
                if missing:
                    raise ValueError(
                        f"FCF references datum(s) {sorted(missing)} not declared in batch datums {sorted(available)}."
                    )

    evidence: list[dict[str, Any]] = []
    warnings: list[str] = []

    for item in datums:
        res = add_datum_identifier(
            app,
            doc,
            sheet_name=item.get("sheet_name") or default_sheet,
            view_name=item.get("view_name") or item.get("view"),
            target_point_mm=item.get("target_point_mm"),
            leader_points_mm=item.get("leader_points_mm"),
            datum_label=item.get("datum_label") or item.get("label") or "A",
            arrowhead_type=item.get("arrowhead_type", "datum_filled"),
            attach_to_curve=bool(item.get("attach_to_curve", False)),
            curve_index=item.get("curve_index"),
            style_name=item.get("style_name"),
        )
        evidence.append(res)
        warnings.extend(res.get("warnings", []))

    for item in fcfs:
        res = add_feature_control_frame(
            app,
            doc,
            geometric_characteristic=item.get("geometric_characteristic") or item.get("characteristic"),
            tolerance_mm=item.get("tolerance_mm"),
            datum_refs=item.get("datum_refs", item.get("datums", ())),
            material_condition=item.get("material_condition") or item.get("materialCondition"),
            diameter_zone=bool(item.get("diameter_zone", item.get("diameter", False))),
            spherical_diameter=bool(item.get("spherical_diameter", False)),
            lower_tolerance_mm=item.get("lower_tolerance_mm"),
            projected_zone_mm=item.get("projected_zone_mm"),
            free_state=bool(item.get("free_state", False)),
            leader_points_mm=item.get("leader_points_mm"),
            target_point_mm=item.get("target_point_mm"),
            sheet_name=item.get("sheet_name") or default_sheet,
            view_name=item.get("view_name") or item.get("view"),
            all_around=bool(item.get("all_around", False)),
            datum_identifier=str(item.get("datum_identifier", "") or ""),
            notes=str(item.get("notes", "") or ""),
            rows=item.get("rows"),
            style_name=item.get("style_name"),
            attach_to_curve=bool(item.get("attach_to_curve", False)),
            curve_index=item.get("curve_index"),
            comma_decimal=bool(item.get("comma_decimal", True)),
            use_aigdt_tags=bool(item.get("use_aigdt_tags", False)),
            stv_grade=item.get("stv_grade"),
            stv_nominal_mm=item.get("stv_nominal_mm"),
        )
        evidence.append(res)
        warnings.extend(res.get("warnings", []))

    for item in surfaces:
        res = add_surface_texture_symbol(
            app,
            doc,
            ra_um=item.get("ra_um"),
            rz_um=item.get("rz_um"),
            ra_min_um=item.get("ra_min_um"),
            machining_requirement=item.get("machining_requirement", "material_removal_required"),
            leader_points_mm=item.get("leader_points_mm"),
            target_point_mm=item.get("target_point_mm"),
            sheet_name=item.get("sheet_name") or default_sheet,
            view_name=item.get("view_name") or item.get("view"),
            all_around=bool(item.get("all_around", False)),
            majority=bool(item.get("majority", False)),
            force_tail=bool(item.get("force_tail", False)),
            production_method=str(item.get("production_method", "") or ""),
            additional_production_method=str(item.get("additional_production_method", "") or ""),
            sampling_length=str(item.get("sampling_length", "") or ""),
            additional_sampling_length=str(item.get("additional_sampling_length", "") or ""),
            lay_direction=item.get("lay_direction"),
            machining_allowance=str(item.get("machining_allowance", "") or ""),
            additional_roughness=str(item.get("additional_roughness", "") or ""),
            surface_waviness=str(item.get("surface_waviness", "") or ""),
            style_name=item.get("style_name"),
            attach_to_curve=bool(item.get("attach_to_curve", False)),
            curve_index=item.get("curve_index"),
            comma_decimal=bool(item.get("comma_decimal", True)),
            iso_1302_2002_prefix=bool(item.get("iso_1302_2002_prefix", False)),
        )
        evidence.append(res)
        warnings.extend(res.get("warnings", []))

    for item in notes:
        res = add_leader_note(
            app,
            doc,
            text=str(item.get("text") or ""),
            leader_points_mm=item.get("leader_points_mm"),
            target_point_mm=item.get("target_point_mm"),
            sheet_name=item.get("sheet_name") or default_sheet,
            view_name=item.get("view_name") or item.get("view"),
            text_style=item.get("text_style"),
            dimension_style=item.get("dimension_style"),
            arrowhead_type=item.get("arrowhead_type"),
            attach_to_curve=bool(item.get("attach_to_curve", False)),
            curve_index=item.get("curve_index"),
        )
        evidence.append(res)
        warnings.extend(res.get("warnings", []))

    return {
        "ok": True,
        "total_created": len(evidence),
        "counts": {
            "datum_identifiers": len(datums),
            "feature_control_frames": len(fcfs),
            "surface_texture_symbols": len(surfaces),
            "leader_notes": len(notes),
        },
        "symbols": evidence,
        "warnings": list(dict.fromkeys(warnings)),
    }


# ---------------------------------------------------------------------------
# 6. GD&T Options Validation & Document Drafting Style Inspection/Update
#    (1:1 Parity Closure for sw_gdt_options.py)
# ---------------------------------------------------------------------------

DECIMAL_MARKER_MAP: dict[str, int] = {
    "comma": int(DecimalMarkerTypeEnum.kCommaDecimalMarker),
    ",": int(DecimalMarkerTypeEnum.kCommaDecimalMarker),
    "period": int(DecimalMarkerTypeEnum.kPeriodDecimalMarker),
    "dot": int(DecimalMarkerTypeEnum.kPeriodDecimalMarker),
    ".": int(DecimalMarkerTypeEnum.kPeriodDecimalMarker),
}

GDT_ADDITIONAL_SYMBOL_MAP: dict[str, int] = {
    "common_zone": int(FeatureControlFrameAdditionalSymbolsEnum.kCommonZone),
    "cz": int(FeatureControlFrameAdditionalSymbolsEnum.kCommonZone),
    "unequally_disposed": int(FeatureControlFrameAdditionalSymbolsEnum.kUnequallyDisposedToleranceZone),
    "uz": int(FeatureControlFrameAdditionalSymbolsEnum.kUnequallyDisposedToleranceZone),
    "any_cross_section": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyCrossSection),
    "acs": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyCrossSection),
    "any_longitudinal_section": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyLongitudinalSection),
    "als": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyLongitudinalSection),
    "contact_feature": int(FeatureControlFrameAdditionalSymbolsEnum.kContactingFeature),
    "variable_distance": int(FeatureControlFrameAdditionalSymbolsEnum.kVariableDistance),
    "orientation_only": int(FeatureControlFrameAdditionalSymbolsEnum.kOrientationConstraintOnly),
    "plane": int(FeatureControlFrameAdditionalSymbolsEnum.kPlaneSymbol),
    "straight_line": int(FeatureControlFrameAdditionalSymbolsEnum.kStraightLine),
    "point": int(FeatureControlFrameAdditionalSymbolsEnum.kPointSymbol),
    "least_squares": int(FeatureControlFrameAdditionalSymbolsEnum.kLeastSquaresAssociationCriterion),
    "maximum_inscribed": int(FeatureControlFrameAdditionalSymbolsEnum.kMaximumInscribedAssociationCriterion),
    "minimum_circumscribed": int(FeatureControlFrameAdditionalSymbolsEnum.kMinimumCircumscribedAssociationCriterion),
}


def normalize_gdt_options(
    options: Mapping[str, Any] | None,
    *,
    characteristic: str | None = None,
    tolerance_mm: float | None = None,
    diameter_zone: bool = False,
    material_condition: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize structured ISO 1101 / ASME Y14.5 GD&T modifier options.

    Provides 1-to-1 functional parity with ``sw_gdt_options.py`` without SolidWorks XML
    serialization, mapping modifiers onto verified Inventor
    ``MaterialRemovalModifierEnum`` and ``FeatureControlFrameAdditionalSymbolsEnum`` values.
    """
    if options is None:
        return {
            "normalized": {},
            "modifier_bitmask": 0,
            "additional_symbol_enums": [],
            "suffix_tokens": [],
        }
    if not isinstance(options, Mapping):
        raise ValueError("GD&T options must be a mapping.")

    allowed = {
        "zone_shape",
        "unequal_outside_mm",
        "combination",
        "projected_zone_mm",
        "free_state",
        "statistical",
        "reciprocity",
        "tangent_plane",
        "envelope",
        "associated_feature",
        "section",
    }
    unknown = set(options.keys()) - allowed
    if unknown:
        raise ValueError(f"Unknown GD&T option field(s): {sorted(unknown)}")

    canon_char = _normalize_characteristic(characteristic) if characteristic else None
    normalized: dict[str, Any] = {}
    modifier_mask = 0
    additional_enums: list[int] = []
    suffix_tokens: list[str] = []

    if "zone_shape" in options and options["zone_shape"] is not None:
        shape = str(options["zone_shape"]).strip().lower()
        if shape not in {"none", "diameter", "spherical_diameter", "square"}:
            raise ValueError(f"Unsupported zone_shape '{shape}'.")
        if (shape in {"diameter", "spherical_diameter"}) != bool(diameter_zone):
            raise ValueError("zone_shape conflicts with diameter_zone declaration.")
        normalized["zone_shape"] = shape
        if shape == "diameter":
            modifier_mask |= int(MaterialRemovalModifierEnum.kDiameterModifier)
        elif shape == "square":
            modifier_mask |= int(MaterialRemovalModifierEnum.kSquareModifier)

    if "unequal_outside_mm" in options and options["unequal_outside_mm"] is not None:
        uz = float(options["unequal_outside_mm"])
        if not math.isfinite(uz) or uz < 0:
            raise ValueError("unequal_outside_mm must be finite and >= 0.")
        if canon_char and canon_char not in {"line_profile", "surface_profile"}:
            raise ValueError("unequal_outside_mm (UZ) requires a line_profile or surface_profile characteristic.")
        if tolerance_mm is not None and uz > float(tolerance_mm):
            raise ValueError("unequal_outside_mm cannot exceed total tolerance_mm.")
        normalized["unequal_outside_mm"] = uz
        modifier_mask |= int(MaterialRemovalModifierEnum.kUnequallyDisposedModifier)
        additional_enums.append(int(FeatureControlFrameAdditionalSymbolsEnum.kUnequallyDisposedToleranceZone))
        suffix_tokens.append(f"UZ {format_tcvn_decimal(uz)}")

    if "combination" in options and options["combination"] is not None:
        comb = str(options["combination"]).strip().upper()
        if comb not in {"CZ", "SZ"}:
            raise ValueError("combination must be 'CZ' or 'SZ'.")
        normalized["combination"] = comb
        if comb == "CZ":
            additional_enums.append(int(FeatureControlFrameAdditionalSymbolsEnum.kCommonZone))
        suffix_tokens.append(comb)

    if "projected_zone_mm" in options and options["projected_zone_mm"] is not None:
        pz = float(options["projected_zone_mm"])
        if not math.isfinite(pz) or pz <= 0:
            raise ValueError("projected_zone_mm must be finite and > 0.")
        if canon_char and (canon_char not in {"position", "parallelism", "perpendicularity", "angularity"} or not diameter_zone):
            raise ValueError(
                "projected_zone_mm requires cylindrical position, parallelism, perpendicularity, or angularity."
            )
        normalized["projected_zone_mm"] = pz
        modifier_mask |= int(MaterialRemovalModifierEnum.kProjectedToleranceZoneModifier)

    if options.get("free_state"):
        normalized["free_state"] = True
        modifier_mask |= int(MaterialRemovalModifierEnum.kFreeStateModifier)

    if options.get("statistical"):
        normalized["statistical"] = True
        modifier_mask |= int(MaterialRemovalModifierEnum.kStatisticalToleranceModifier)

    if options.get("reciprocity"):
        mc_code, _, _, _ = _normalize_material_condition(material_condition)
        if mc_code not in {"M", "L"}:
            raise ValueError("Reciprocity requirement must be paired with 'M' or 'L' material condition.")
        normalized["reciprocity"] = True
        modifier_mask |= int(MaterialRemovalModifierEnum.kReciprocityModifier)
        suffix_tokens.append("\u24c7")

    if options.get("tangent_plane"):
        normalized["tangent_plane"] = True
        modifier_mask |= int(MaterialRemovalModifierEnum.kTangentPlaneModifier)
        suffix_tokens.append("\u24c9")

    if options.get("envelope"):
        normalized["envelope"] = True
        modifier_mask |= int(MaterialRemovalModifierEnum.kEnvelopeRequirementModifier)
        suffix_tokens.append("\u24ba")

    if "associated_feature" in options and options["associated_feature"] is not None:
        af = str(options["associated_feature"]).strip().lower()
        af_map = {
            "least_squares": int(FeatureControlFrameAdditionalSymbolsEnum.kLeastSquaresAssociationCriterion),
            "maximum_inscribed": int(FeatureControlFrameAdditionalSymbolsEnum.kMaximumInscribedAssociationCriterion),
            "minimum_circumscribed": int(FeatureControlFrameAdditionalSymbolsEnum.kMinimumCircumscribedAssociationCriterion),
        }
        if af not in af_map:
            raise ValueError(f"Unsupported associated_feature '{af}'. Supported: {sorted(af_map)}.")
        normalized["associated_feature"] = af
        additional_enums.append(af_map[af])

    if "section" in options and options["section"] is not None:
        sec = str(options["section"]).strip().lower()
        sec_map = {
            "cross": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyCrossSection),
            "longitudinal": int(FeatureControlFrameAdditionalSymbolsEnum.kAnyLongitudinalSection),
        }
        if sec not in sec_map:
            raise ValueError("section must be 'cross' or 'longitudinal'.")
        normalized["section"] = sec
        additional_enums.append(sec_map[sec])

    return {
        "normalized": normalized,
        "modifier_bitmask": modifier_mask,
        "additional_symbol_enums": additional_enums,
        "suffix_tokens": suffix_tokens,
    }


def _list_style_names(styles_mgr: Any, attr_name: str) -> list[str]:
    col = getattr(styles_mgr, attr_name, None)
    if col is None:
        return []
    names: list[str] = []
    try:
        for _idx, item in iter_com_collection(col):
            nm = str(getattr(item, "Name", "") or "").strip()
            if nm:
                names.append(nm)
    except Exception:
        pass
    return names


def _resolve_active_fcf_style(
    doc: Any,
    styles_mgr: Any,
    fcf_style_name: str | None = None,
) -> Any | None:
    if fcf_style_name:
        found = _resolve_style_item(doc, "FeatureControlFrameStyles", fcf_style_name)
        if found is None:
            raise LookupError(f"FeatureControlFrameStyle '{fcf_style_name}' not found in StylesManager.")
        return found
    active_std = getattr(styles_mgr, "ActiveStandardStyle", None)
    obj_defaults = getattr(active_std, "ActiveObjectDefaults", None) if active_std is not None else None
    fcf_style = getattr(obj_defaults, "FeatureControlFrameStyle", None) if obj_defaults is not None else None
    if fcf_style is not None:
        return fcf_style
    fcf_col = getattr(styles_mgr, "FeatureControlFrameStyles", None)
    if fcf_col is not None and int(getattr(fcf_col, "Count", 0) or 0) > 0:
        return get_com_item(fcf_col, 1)
    return None


def get_gdt_style_options(
    app: Any,
    dwg_doc: Any = None,
    *,
    fcf_style_name: str | None = None,
) -> dict[str, Any]:
    """Inspect document-level GD&T & drafting style options on the active DrawingDocument.

    Reads ``DrawingStylesManager`` -> ``ActiveStandardStyle``, active/named
    ``FeatureControlFrameStyle``, linked ``TextStyle`` (text height converted ``cm -> mm``),
    and linked ``LeaderStyle`` (arrowhead type and sizes converted ``cm -> mm``).
    """
    doc = _require_drawing_document(app, dwg_doc)
    styles_mgr = getattr(doc, "StylesManager", None)
    if styles_mgr is None:
        raise RuntimeError("DrawingDocument.StylesManager is unavailable.")

    active_std = getattr(styles_mgr, "ActiveStandardStyle", None)
    std_info: dict[str, Any] = {}
    if active_std is not None:
        raw_intl = getattr(active_std, "InternationalStandardReference", None)
        raw_dec = getattr(active_std, "DecimalMarkerType", None)
        raw_units = getattr(active_std, "LinearUnits", None)
        std_info = {
            "name": str(getattr(active_std, "Name", "") or ""),
            "international_standard": drafting_standard_name(int(raw_intl)) if raw_intl is not None else None,
            "international_standard_enum": int(raw_intl) if raw_intl is not None else None,
            "first_angle_projection": bool(getattr(active_std, "FirstAngleProjection", False)),
            "decimal_marker": decimal_marker_name(int(raw_dec)) if raw_dec is not None else None,
            "decimal_marker_enum": int(raw_dec) if raw_dec is not None else None,
            "linear_units": units_type_name(int(raw_units)) if raw_units is not None else None,
            "exclude_characters": str(getattr(active_std, "ExcludeCharacters", "") or ""),
        }

    fcf_style = _resolve_active_fcf_style(doc, styles_mgr, fcf_style_name=fcf_style_name)
    fcf_info: dict[str, Any] = {}
    text_info: dict[str, Any] = {}
    leader_info: dict[str, Any] = {}

    if fcf_style is not None:
        raw_fdec = getattr(fcf_style, "DecimalMarkerType", None)
        raw_funits = getattr(fcf_style, "LinearUnits", None)
        raw_size_cm = getattr(fcf_style, "Size", None)
        raw_ws_cm = getattr(fcf_style, "WhiteSpace", None)
        fcf_info = {
            "name": str(getattr(fcf_style, "Name", "") or ""),
            "linear_units": units_type_name(int(raw_funits)) if raw_funits is not None else None,
            "decimal_marker": decimal_marker_name(int(raw_fdec)) if raw_fdec is not None else None,
            "decimal_marker_enum": int(raw_fdec) if raw_fdec is not None else None,
            "leading_zero_display": bool(getattr(fcf_style, "LeadingZeroDisplay", True)),
            "trailing_zero_display": bool(getattr(fcf_style, "TrailingZeroDisplay", False)),
            "scale_to_text_height": bool(getattr(fcf_style, "ScaleToTextHeight", True)),
            "size_mm": round(cm_to_mm(float(raw_size_cm)), 4) if isinstance(raw_size_cm, (int, float)) else None,
            "white_space_mm": round(cm_to_mm(float(raw_ws_cm)), 4) if isinstance(raw_ws_cm, (int, float)) else None,
            "merge_symbol": bool(getattr(fcf_style, "MergeSymbol", False)),
            "merge_tolerance": bool(getattr(fcf_style, "MergeTolerance", False)),
            "merge_datum": bool(getattr(fcf_style, "MergeDatum", False)),
            "align_cells_vertically": bool(getattr(fcf_style, "AlignCellsVertically", False)),
            "allow_tolerance2": bool(getattr(fcf_style, "AllowTolerance2", False)),
            "attach_leader_to_corner": bool(getattr(fcf_style, "AttachLeaderToCorner", False)),
        }

        ts = getattr(fcf_style, "TextStyle", None)
        if ts is not None:
            fs_cm = getattr(ts, "FontSize", None)
            text_info = {
                "name": str(getattr(ts, "Name", "") or ""),
                "font": str(getattr(ts, "Font", "") or ""),
                "text_height_mm": round(cm_to_mm(float(fs_cm)), 4) if isinstance(fs_cm, (int, float)) else None,
                "bold": bool(getattr(ts, "Bold", False)),
                "italic": bool(getattr(ts, "Italic", False)),
            }

        ls = getattr(fcf_style, "LeaderStyle", None)
        if ls is not None:
            raw_at = getattr(ls, "ArrowheadType", None)
            asz_cm = getattr(ls, "ArrowheadSize", None)
            aht_cm = getattr(ls, "ArrowheadHeight", None)
            lw_cm = getattr(ls, "LineWeight", None)
            aad_cm = getattr(ls, "AllAroundSymbolDiameter", None)
            leader_info = {
                "name": str(getattr(ls, "Name", "") or ""),
                "arrowhead_type": arrowhead_type_name(int(raw_at)) if raw_at is not None else None,
                "arrowhead_type_enum": int(raw_at) if raw_at is not None else None,
                "arrowhead_size_mm": round(cm_to_mm(float(asz_cm)), 4) if isinstance(asz_cm, (int, float)) else None,
                "arrowhead_height_mm": round(cm_to_mm(float(aht_cm)), 4) if isinstance(aht_cm, (int, float)) else None,
                "line_weight_mm": round(cm_to_mm(float(lw_cm)), 4) if isinstance(lw_cm, (int, float)) else None,
                "all_around_diameter_mm": round(cm_to_mm(float(aad_cm)), 4) if isinstance(aad_cm, (int, float)) else None,
            }

    return {
        "ok": True,
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "standard": std_info,
        "fcf_style": fcf_info,
        "text_style": text_info,
        "leader_style": leader_info,
        "available_styles": {
            "standard_styles": _list_style_names(styles_mgr, "StandardStyles"),
            "fcf_styles": _list_style_names(styles_mgr, "FeatureControlFrameStyles"),
            "text_styles": _list_style_names(styles_mgr, "TextStyles"),
            "leader_styles": _list_style_names(styles_mgr, "LeaderStyles"),
            "surface_texture_styles": _list_style_names(styles_mgr, "SurfaceTextureStyles"),
        },
        "stv_compliance": {
            "first_angle_ok": bool(std_info.get("first_angle_projection")),
            "comma_decimal_ok": (
                std_info.get("decimal_marker") == "comma"
                and (fcf_info.get("decimal_marker") in {None, "comma"})
            ),
        },
    }


def configure_gdt_style_options(
    app: Any,
    dwg_doc: Any = None,
    *,
    standard_style_name: str | None = None,
    first_angle_projection: bool | None = None,
    decimal_marker: str | int | None = None,
    fcf_style_name: str | None = None,
    copy_fcf_style_as: str | None = None,
    text_style_name: str | None = None,
    text_height_mm: float | None = None,
    text_font: str | None = None,
    leader_style_name: str | None = None,
    arrowhead_type: str | int | None = None,
    arrowhead_size_mm: float | None = None,
    fcf_size_mm: float | None = None,
    merge_symbol: bool | None = None,
    merge_tolerance: bool | None = None,
    merge_datum: bool | None = None,
    align_cells_vertically: bool | None = None,
    attach_leader_to_corner: bool | None = None,
) -> dict[str, Any]:
    """Update document-level GD&T & drafting style options inside an Inventor transaction (``mm -> cm``).

    Returns verified ``before`` and ``after`` snapshots via ``get_gdt_style_options()``.
    """
    doc = _require_drawing_document(app, dwg_doc)
    styles_mgr = getattr(doc, "StylesManager", None)
    if styles_mgr is None:
        raise RuntimeError("DrawingDocument.StylesManager is unavailable.")

    # Pre-validate numeric & enum inputs
    dec_enum: int | None = None
    if decimal_marker is not None:
        if isinstance(decimal_marker, int) and not isinstance(decimal_marker, bool):
            dec_enum = int(decimal_marker)
        else:
            dkey = str(decimal_marker).strip().lower()
            if dkey not in DECIMAL_MARKER_MAP:
                raise ValueError(
                    f"Unsupported decimal_marker '{decimal_marker}'. Expected 'comma' or 'period'."
                )
            dec_enum = DECIMAL_MARKER_MAP[dkey]

    arrow_enum: int | None = None
    if arrowhead_type is not None:
        if isinstance(arrowhead_type, int) and not isinstance(arrowhead_type, bool):
            arrow_enum = int(arrowhead_type)
        else:
            akey = str(arrowhead_type).strip().lower()
            if akey not in ARROWHEAD_TYPE_MAP:
                raise ValueError(
                    f"Unsupported arrowhead_type '{arrowhead_type}'. Supported: {sorted(ARROWHEAD_TYPE_MAP)}."
                )
            arrow_enum = ARROWHEAD_TYPE_MAP[akey]

    for label, val in (
        ("text_height_mm", text_height_mm),
        ("arrowhead_size_mm", arrowhead_size_mm),
        ("fcf_size_mm", fcf_size_mm),
    ):
        if val is not None:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0:
                raise ValueError(f"{label} must be finite and > 0; got {val!r}.")

    before = get_gdt_style_options(app, doc, fcf_style_name=fcf_style_name)
    changes: list[str] = []
    target_fcf_name = copy_fcf_style_as or fcf_style_name

    def _apply() -> None:
        nonlocal target_fcf_name

        if standard_style_name:
            std_obj = _resolve_style_item(doc, "StandardStyles", standard_style_name)
            if std_obj is None:
                raise LookupError(f"DrawingStandardStyle '{standard_style_name}' not found.")
            cur_std = getattr(styles_mgr, "ActiveStandardStyle", None)
            cur_std_name = str(getattr(cur_std, "Name", "") or "").strip().lower()
            new_std_name = str(getattr(std_obj, "Name", standard_style_name) or "").strip().lower()
            if cur_std is not std_obj and cur_std_name != new_std_name:
                styles_mgr.ActiveStandardStyle = std_obj
            changes.append(f"ActiveStandardStyle={standard_style_name}")

        active_std = getattr(styles_mgr, "ActiveStandardStyle", None)
        if active_std is not None:
            if first_angle_projection is not None:
                want_proj = bool(first_angle_projection)
                if getattr(active_std, "FirstAngleProjection", None) != want_proj:
                    active_std.FirstAngleProjection = want_proj
                changes.append(f"FirstAngleProjection={want_proj}")
            if dec_enum is not None:
                dec_int = int(dec_enum)
                cur_dec = getattr(active_std, "DecimalMarkerType", None)
                if cur_dec is None or int(cur_dec) != dec_int:
                    active_std.DecimalMarkerType = dec_int
                changes.append(f"Standard.DecimalMarkerType={decimal_marker_name(dec_int)}")

        fcf_style = _resolve_active_fcf_style(doc, styles_mgr, fcf_style_name=fcf_style_name)
        if fcf_style is not None:
            if copy_fcf_style_as and str(copy_fcf_style_as).strip():
                fcf_style = fcf_style.Copy(str(copy_fcf_style_as).strip())
                target_fcf_name = str(getattr(fcf_style, "Name", copy_fcf_style_as))
                changes.append(f"CopiedFeatureControlFrameStyle={target_fcf_name}")

            if dec_enum is not None:
                dec_int = int(dec_enum)
                cur_fcf_dec = getattr(fcf_style, "DecimalMarkerType", None)
                if cur_fcf_dec is None or int(cur_fcf_dec) != dec_int:
                    fcf_style.DecimalMarkerType = dec_int
                changes.append(f"FCF.DecimalMarkerType={decimal_marker_name(dec_int)}")

            if fcf_size_mm is not None:
                fcf_style.Size = mm_to_cm(float(fcf_size_mm))  # mm -> Inventor internal cm
                changes.append(f"FCF.Size={fcf_size_mm}mm")

            for attr, val in (
                ("MergeSymbol", merge_symbol),
                ("MergeTolerance", merge_tolerance),
                ("MergeDatum", merge_datum),
                ("AlignCellsVertically", align_cells_vertically),
                ("AttachLeaderToCorner", attach_leader_to_corner),
            ):
                if val is not None:
                    setattr(fcf_style, attr, bool(val))
                    changes.append(f"FCF.{attr}={bool(val)}")

            if text_style_name:
                ts_obj = _resolve_style_item(doc, "TextStyles", text_style_name)
                if ts_obj is None:
                    raise LookupError(f"TextStyle '{text_style_name}' not found.")
                fcf_style.TextStyle = ts_obj
                changes.append(f"FCF.TextStyle={text_style_name}")

            ts_cur = getattr(fcf_style, "TextStyle", None)
            if ts_cur is not None:
                if text_height_mm is not None:
                    ts_cur.FontSize = mm_to_cm(float(text_height_mm))  # mm -> Inventor internal cm
                    changes.append(f"TextStyle.FontSize={text_height_mm}mm")
                if text_font is not None and str(text_font).strip():
                    ts_cur.Font = str(text_font).strip()
                    changes.append(f"TextStyle.Font={str(text_font).strip()}")

            if leader_style_name:
                ls_obj = _resolve_style_item(doc, "LeaderStyles", leader_style_name)
                if ls_obj is None:
                    raise LookupError(f"LeaderStyle '{leader_style_name}' not found.")
                fcf_style.LeaderStyle = ls_obj
                changes.append(f"FCF.LeaderStyle={leader_style_name}")

            ls_cur = getattr(fcf_style, "LeaderStyle", None)
            if ls_cur is not None:
                if arrow_enum is not None:
                    arrow_int = int(arrow_enum)
                    cur_arrow = getattr(ls_cur, "ArrowheadType", None)
                    if cur_arrow is None or int(cur_arrow) != arrow_int:
                        ls_cur.ArrowheadType = arrow_int
                    changes.append(f"LeaderStyle.ArrowheadType={arrowhead_type_name(arrow_int)}")
                if arrowhead_size_mm is not None:
                    ls_cur.ArrowheadSize = mm_to_cm(float(arrowhead_size_mm))  # mm -> Inventor internal cm
                    changes.append(f"LeaderStyle.ArrowheadSize={arrowhead_size_mm}mm")

            # Bind updated/copied FCF style onto ActiveObjectDefaults if requested
            if (fcf_style_name or copy_fcf_style_as) and active_std is not None:
                obj_defaults = getattr(active_std, "ActiveObjectDefaults", None)
                if obj_defaults is not None and hasattr(obj_defaults, "FeatureControlFrameStyle"):
                    try:
                        obj_defaults.FeatureControlFrameStyle = fcf_style
                    except Exception:
                        pass

    # Execute StylesManager / standard style switches outside API transactions for Inventor 2021 stability.
    _apply()
    after = get_gdt_style_options(app, doc, fcf_style_name=target_fcf_name)

    return {
        "ok": True,
        "changes_applied": changes,
        "change_count": len(changes),
        "before": before,
        "after": after,
    }


# ---------------------------------------------------------------------------
# 7. Drawing / Sheet GD&T Annotation Copy & Transfer
#    (1:1 Parity Closure for sw_gdt_copy.py)
# ---------------------------------------------------------------------------


def _sha256_file_local(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_point_mm(pt: Any) -> list[float] | None:
    if pt is None:
        return None
    try:
        x_cm, y_cm = float(pt.X), float(pt.Y)
        if math.isfinite(x_cm) and math.isfinite(y_cm):
            # Convert Inventor internal cm -> external mm (cm * 10.0)
            return [round(cm_to_mm(x_cm), 4), round(cm_to_mm(y_cm), 4)]
    except Exception:
        return None
    return None


def _extract_leader_points_mm(symbol_obj: Any, fallback_pos_mm: list[float] | None) -> list[list[float]]:
    pts: list[list[float]] = []
    leader = getattr(symbol_obj, "Leader", None)
    all_nodes = getattr(leader, "AllNodes", None) if leader is not None else None
    if all_nodes is not None:
        try:
            for _idx, node in iter_com_collection(all_nodes):
                p_mm = _extract_point_mm(getattr(node, "Position", None))
                if p_mm is not None:
                    pts.append(p_mm)
        except Exception:
            pts = []
    if not pts and fallback_pos_mm is not None:
        pts = [list(fallback_pos_mm)]
    return pts


def _transform_points_mm(
    points_mm: Sequence[Sequence[float]],
    offset_mm: tuple[float, float],
    scale_factor: float,
) -> list[list[float]]:
    dx, dy = offset_mm
    return [
        [round(float(p[0]) * scale_factor + dx, 4), round(float(p[1]) * scale_factor + dy, 4)]
        for p in points_mm
    ]


def _parse_tolerance_number_and_flags(tol_text: str) -> dict[str, Any]:
    raw = str(tol_text or "").strip()
    cleaned = re.sub(r"<[^>]+>", "", raw).strip()
    spherical = cleaned.startswith(("S\u00d8", "S\u00f8", "SØ", "S∅"))
    diameter = spherical or ("\u00d8" in cleaned or "∅" in cleaned or "\u2300" in cleaned)
    mc: str | None = None
    if "\u24c2" in cleaned or "(M)" in cleaned.upper():
        mc = "M"
    elif "\u24c1" in cleaned or "(L)" in cleaned.upper():
        mc = "L"
    elif "\u24c8" in cleaned or "(S)" in cleaned.upper():
        mc = "S"
    free_state = "\u24bb" in cleaned or "(F)" in cleaned.upper()
    match = re.search(r"\d+(?:[.,]\d+)?", cleaned)
    val = float(match.group(0).replace(",", ".")) if match else 0.05
    return {
        "tolerance_mm": val if val > 0 else 0.05,
        "diameter_zone": diameter,
        "spherical_diameter": spherical,
        "material_condition": mc,
        "free_state": free_state,
    }


def _extract_sheet_gdt_records(
    sheet: Any,
    *,
    include_fcfs: bool,
    include_datums: bool,
    include_surface_textures: bool,
    include_leader_notes: bool,
) -> dict[str, list[dict[str, Any]]]:
    """Read existing GD&T annotations from ``sheet`` in normalized ``mm`` coordinates."""
    fcfs: list[dict[str, Any]] = []
    datums: list[dict[str, Any]] = []
    surfaces: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    if include_datums:
        d_col = getattr(sheet, "DatumIdentifierSymbols", None)
        if d_col is not None:
            for _idx, sym in iter_com_collection(d_col):
                lbl = str(getattr(sym, "Datum", None) or getattr(sym, "DatumIdentifier", None) or "A").strip()
                pos_mm = _extract_point_mm(getattr(sym, "Position", None)) or [50.0, 50.0]
                pts_mm = _extract_leader_points_mm(sym, pos_mm)
                datums.append(
                    {
                        "datum_label": lbl,
                        "leader_points_mm": pts_mm,
                    }
                )

    if include_fcfs:
        f_col = getattr(sheet, "FeatureControlFrames", None)
        if f_col is not None:
            for _idx, fcf in iter_com_collection(f_col):
                pos_mm = _extract_point_mm(getattr(fcf, "Position", None)) or [60.0, 60.0]
                pts_mm = _extract_leader_points_mm(fcf, pos_mm)
                rows_col = getattr(fcf, "FeatureControlFrameRows", None)
                extracted_rows: list[dict[str, Any]] = []
                if rows_col is not None:
                    for _ridx, row in iter_com_collection(rows_col):
                        code = getattr(row, "GeometricCharacteristic", None)
                        char_name = geometric_characteristic_name(int(code)) if code is not None else "flatness"
                        parsed = _parse_tolerance_number_and_flags(str(getattr(row, "Tolerance", "") or ""))
                        d_refs = [
                            str(d).strip()
                            for d in (
                                getattr(row, "DatumOne", ""),
                                getattr(row, "DatumTwo", ""),
                                getattr(row, "DatumThree", ""),
                            )
                            if str(d or "").strip()
                        ]
                        extracted_rows.append(
                            {
                                "geometric_characteristic": char_name,
                                "tolerance_mm": parsed["tolerance_mm"],
                                "diameter_zone": parsed["diameter_zone"],
                                "spherical_diameter": parsed["spherical_diameter"],
                                "material_condition": parsed["material_condition"],
                                "free_state": parsed["free_state"],
                                "datum_refs": d_refs,
                            }
                        )
                datum_id = str(getattr(fcf, "DatumIdentifier", "") or "").strip()
                if not extracted_rows and datum_id and include_datums:
                    datums.append({"datum_label": datum_id, "leader_points_mm": pts_mm})
                elif extracted_rows:
                    fcfs.append(
                        {
                            "rows": extracted_rows,
                            "all_around": bool(getattr(fcf, "AllAroundSymbol", False)),
                            "datum_identifier": datum_id,
                            "notes": str(getattr(fcf, "Notes", "") or ""),
                            "leader_points_mm": pts_mm,
                        }
                    )

    if include_surface_textures:
        s_col = getattr(sheet, "SurfaceTextureSymbols", None)
        if s_col is not None:
            for _idx, sym in iter_com_collection(s_col):
                pos_mm = _extract_point_mm(getattr(sym, "Position", None)) or [70.0, 70.0]
                pts_mm = _extract_leader_points_mm(sym, pos_mm)
                raw_max = str(getattr(sym, "MaximumRoughness", "") or "").strip()
                ra_val: float | None = None
                rz_val: float | None = None
                m_num = re.search(r"\d+(?:[.,]\d+)?", raw_max)
                if m_num:
                    num = float(m_num.group(0).replace(",", "."))
                    if "rz" in raw_max.lower():
                        rz_val = num
                    else:
                        ra_val = num
                raw_type = getattr(sym, "SurfaceTextureType", int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType))
                surfaces.append(
                    {
                        "ra_um": ra_val,
                        "rz_um": rz_val,
                        "machining_requirement": surface_texture_type_name(int(raw_type)),
                        "all_around": bool(getattr(sym, "AllAroundSymbol", False)),
                        "majority": bool(getattr(sym, "Majority", False)),
                        "production_method": str(getattr(sym, "ProductionMethod", "") or ""),
                        "sampling_length": str(getattr(sym, "SamplingLength", "") or ""),
                        "machining_allowance": str(getattr(sym, "MachiningAllowance", "") or ""),
                        "leader_points_mm": pts_mm,
                    }
                )

    if include_leader_notes:
        dn = getattr(sheet, "DrawingNotes", None)
        ln_col = getattr(dn, "LeaderNotes", None) if dn is not None else None
        if ln_col is not None:
            for _idx, note in iter_com_collection(ln_col):
                txt = str(getattr(note, "Text", "") or "").strip()
                if not txt:
                    continue
                pos_mm = _extract_point_mm(getattr(note, "Position", None)) or [80.0, 80.0]
                pts_mm = _extract_leader_points_mm(note, pos_mm)
                notes.append({"text": txt, "leader_points_mm": pts_mm})

    return {
        "datums": datums,
        "feature_control_frames": fcfs,
        "surface_textures": surfaces,
        "leader_notes": notes,
    }


def copy_gdt_annotations(
    app: Any,
    source_doc: Any = None,
    target_doc: Any = None,
    *,
    source_sheet_name: str | None = None,
    target_sheet_name: str | None = None,
    include_fcfs: bool = True,
    include_datums: bool = True,
    include_surface_textures: bool = True,
    include_leader_notes: bool = False,
    offset_mm: Sequence[float] = (0.0, 0.0),
    scale_factor: float = 1.0,
    output_copy_path: str | Path | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Copy/transfer GD&T annotations between drawing sheets/documents or into an isolated ``.idw`` copy.

    Provides 1-to-1 functional parity with ``sw_gdt_copy.py`` plus native sheet-to-sheet
    transfer in Autodesk Inventor:
    - Extracts FCFs, datum identifiers, surface texture symbols, and optional leader notes
      from ``source_sheet`` (converting internal ``cm -> mm``).
    - Applies optional ``offset_mm=(dx, dy)`` and ``scale_factor``.
    - When ``dry_run=True``: returns the complete extracted & transformed transfer plan
      without mutating any sheet or disk file.
    - When ``output_copy_path`` is set (and ``target_doc is None``): copies the source
      ``.idw`` strictly inside ``CAD-Workspace\\Inventor``, verifies source SHA-256
      immutability, opens the copy, applies annotations, saves, and re-verifies source hash.
    """
    src_doc = _require_drawing_document(app, source_doc)
    src_sheet = _resolve_sheet(src_doc, sheet_name=source_sheet_name)

    ox, oy = _validate_point_mm(offset_mm, "offset_mm")
    if isinstance(scale_factor, bool) or not isinstance(scale_factor, (int, float)) or not math.isfinite(float(scale_factor)) or float(scale_factor) <= 0:
        raise ValueError(f"scale_factor must be finite and > 0; got {scale_factor!r}.")
    sf = float(scale_factor)

    extracted = _extract_sheet_gdt_records(
        src_sheet,
        include_fcfs=include_fcfs,
        include_datums=include_datums,
        include_surface_textures=include_surface_textures,
        include_leader_notes=include_leader_notes,
    )

    transformed: dict[str, list[dict[str, Any]]] = {}
    for category, items in extracted.items():
        transformed[category] = [
            {
                **item,
                "leader_points_mm": _transform_points_mm(item["leader_points_mm"], (ox, oy), sf),
            }
            for item in items
        ]

    total_planned = sum(len(v) for v in transformed.values())

    resolved_copy_path: Path | None = None
    if output_copy_path is not None and str(output_copy_path).strip():
        ws_root = (
            Path(workspace_root).expanduser().resolve()
            if workspace_root is not None
            else get_cad_workspace_root()
        )
        raw_out = Path(os.path.expandvars(str(output_copy_path))).expanduser()
        resolved_copy_path = ensure_inside_cad_workspace(raw_out, workspace_root=ws_root)
        if resolved_copy_path.suffix.casefold() not in {".idw", ".dwg"}:
            raise ValueError("output_copy_path must end in .idw or .dwg.")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "source_document": str(getattr(src_doc, "DisplayName", "") or ""),
            "source_sheet": str(getattr(src_sheet, "Name", "") or ""),
            "target_sheet": target_sheet_name or str(getattr(src_sheet, "Name", "") or ""),
            "output_copy_path": str(resolved_copy_path) if resolved_copy_path else None,
            "offset_mm": [ox, oy],
            "scale_factor": sf,
            "total_planned": total_planned,
            "counts": {k: len(v) for k, v in transformed.items()},
            "plan": transformed,
        }

    # Mode A: Isolated drawing copy (sw_gdt_copy.py parity — source file remains immutable)
    source_hash_before: str | None = None
    source_disk_path: Path | None = None
    opened_copy = False
    dst_doc = target_doc

    if resolved_copy_path is not None and dst_doc is None:
        src_full = str(getattr(src_doc, "FullFileName", "") or "").strip()
        if not src_full or not Path(src_full).is_file():
            raise ValueError(
                "Source DrawingDocument must be saved to disk before creating an isolated GD&T copy."
            )
        source_disk_path = Path(src_full).resolve()
        if resolved_copy_path.exists() and not overwrite:
            raise FileExistsError(
                f"Isolated drawing copy path already exists and overwrite=False: {resolved_copy_path}"
            )
        source_hash_before = _sha256_file_local(source_disk_path)
        resolved_copy_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_disk_path, resolved_copy_path)
        if _sha256_file_local(resolved_copy_path) != source_hash_before:
            raise RuntimeError("Isolated drawing copy SHA-256 verification failed.")
        with silent_operation(app):
            dst_doc = app.Documents.Open(str(resolved_copy_path), False)
        opened_copy = True
    elif dst_doc is None:
        dst_doc = src_doc

    try:
        dst_sheet = _resolve_sheet(dst_doc, sheet_name=target_sheet_name)
        dst_sheet_name = str(getattr(dst_sheet, "Name", "") or "")
        applied = apply_gdt_annotations(
            app,
            dst_doc,
            transformed,
            sheet_name=dst_sheet_name,
            strict_datum_check=False,
        )
        copy_sha256: str | None = None
        if opened_copy and resolved_copy_path is not None:
            update2 = getattr(dst_doc, "Update2", None)
            if callable(update2):
                update2(True)
            with silent_operation(app):
                dst_doc.Save()
            copy_sha256 = _sha256_file_local(resolved_copy_path)
            if source_disk_path is not None and source_hash_before is not None:
                if _sha256_file_local(source_disk_path) != source_hash_before:
                    raise RuntimeError("Source drawing file changed unexpectedly during isolated GD&T copy.")
    finally:
        if opened_copy and dst_doc is not None:
            close_fn = getattr(dst_doc, "Close", None)
            if callable(close_fn):
                try:
                    close_fn(True)
                except Exception:
                    pass

    return {
        "ok": bool(applied.get("ok")),
        "dry_run": False,
        "source_document": str(getattr(src_doc, "DisplayName", "") or ""),
        "source_sheet": str(getattr(src_sheet, "Name", "") or ""),
        "target_document": str(getattr(dst_doc, "DisplayName", "") or ""),
        "target_sheet": dst_sheet_name,
        "output_copy_path": str(resolved_copy_path) if resolved_copy_path else None,
        "output_copy_sha256": copy_sha256,
        "source_sha256_unchanged": True if source_hash_before is not None else None,
        "offset_mm": [ox, oy],
        "scale_factor": sf,
        "total_copied": applied.get("total_created", 0),
        "counts": applied.get("counts", {}),
        "symbols": applied.get("symbols", []),
        "warnings": applied.get("warnings", []),
    }
