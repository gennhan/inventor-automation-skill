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

import math
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any
from xml.sax.saxutils import escape as xml_escape

try:
    from inv_connect import (
        cm_to_mm,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
    )
    from inv_drawing_spec import (
        format_tcvn_decimal,
        get_standards_root,
        query_stv_script,
    )
    from inv_enums import (
        ArrowheadTypeEnum,
        DocumentTypeEnum,
        GeometricCharacteristicEnum,
        LayDirectionTypeEnum,
        MaterialConditionEnum,
        PointIntentEnum,
        SurfaceTextureTypeEnum,
        geometric_characteristic_name,
        lay_direction_name,
        surface_texture_type_name,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        format_tcvn_decimal,
        get_standards_root,
        query_stv_script,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        ArrowheadTypeEnum,
        DocumentTypeEnum,
        GeometricCharacteristicEnum,
        LayDirectionTypeEnum,
        MaterialConditionEnum,
        PointIntentEnum,
        SurfaceTextureTypeEnum,
        geometric_characteristic_name,
        lay_direction_name,
        surface_texture_type_name,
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


def _normalize_leader_points_mm(
    leader_points_mm: Sequence[Sequence[float]] | None,
    target_point_mm: Sequence[float] | None = None,
    *,
    default_offset_mm: tuple[float, float] = (15.0, 12.0),
) -> list[tuple[float, float]]:
    """Normalize leader polyline points in mm: [symbol_anchor_mm, ..., target_tip_mm]."""
    points: list[tuple[float, float]] = []
    if leader_points_mm is not None:
        for idx, pt in enumerate(leader_points_mm):
            points.append(_validate_point_mm(pt, f"leader_points_mm[{idx}]"))

    if target_point_mm is not None:
        target = _validate_point_mm(target_point_mm, "target_point_mm")
        if not points:
            ox, oy = default_offset_mm
            points = [(target[0] + ox, target[1] + oy), target]
        else:
            last = points[-1]
            if not (math.isclose(last[0], target[0], abs_tol=1e-6) and math.isclose(last[1], target[1], abs_tol=1e-6)):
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


def _resolve_nearest_curve_intent(
    sheet: Any,
    view: Any,
    target_x_cm: float,
    target_y_cm: float,
    *,
    curve_index: int | None = None,
) -> Any | None:
    """Resolve a ``GeometryIntent`` on ``view`` by explicit 1-based index or nearest curve midpoint."""
    curves = getattr(view, "DrawingCurves", None)
    if curves is None or int(getattr(curves, "Count", 0)) == 0:
        return None

    chosen_curve = None
    if curve_index is not None:
        chosen_curve = get_com_item(curves, int(curve_index))
    else:
        best_dist = float("inf")
        for _idx, curve in iter_com_collection(curves):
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

    def _create() -> Any:
        nonlocal method_used, capability_notice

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
            note = leader_notes.Add(leader_col, formatted)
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
