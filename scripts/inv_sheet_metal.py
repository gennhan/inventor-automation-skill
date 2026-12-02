"""Autodesk Inventor Sheet Metal modeling, rule configuration, flat pattern & DXF export engine.

1-to-1 functional port of ``sw_sheet_metal.py`` extended to native Autodesk Inventor
Sheet Metal COM capabilities (2021-2027, Major 25-31):
- External API uses MMGS units (``mm``, ``deg``); every COM call converts lengths
  ``mm -> cm`` (``mm / 10.0``) and angles ``deg -> rad`` (``math.radians``) explicitly.
- Strict 1-based COM collection indexing via ``iter_com_collection()`` / ``get_com_item()``.
- Creates metric Sheet Metal ``.ipt`` from company ``Sheet Metal.ipt`` preset via
  ``inv_connect.resolve_material_part_template("sheet_metal", ...)`` or converts existing
  parts via ``PartDocument.SubType = "{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}"``.
- Configures ``SheetMetalStyle`` / ``UnfoldMethod`` / ``SheetMetalComponentDefinition``
  rule parameters: thickness (mm), bend radius (mm), K-factor, bend relief shape/width/depth,
  gap size, and corner relief.
- Native sheet metal features verified against Inventor 2021 (Major 25) TypeLib:
  ``FaceFeatures``, ``FlangeFeatures``, ``ContourFlangeFeatures``, ``CutFeatures``,
  ``HemFeatures``, ``FoldFeatures``, ``CornerFeatures``, ``CornerRoundFeatures``,
  ``CornerChamferFeatures``, ``UnfoldFeatures``, ``RefoldFeatures``.
- Flat pattern generation (``Unfold()`` / ``Unfold2(BaseFace)`` / ``FlatPattern`` extents
  in mm + ``FlatBendResults`` bend table summary), ``sheet_metal_evidence()`` audit readback,
  and clean flat-pattern DXF export via ``FlatPattern.DataIO.WriteDataToFile`` strictly
  inside ``CAD-Workspace\\Inventor``.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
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
        select_edges,
        select_faces,
    )
    from inv_enums import (
        BendLocationEnum,
        BendPositionEnum,
        BendReliefShapeEnum,
        CornerReliefShapeEnum,
        CornerTypeEnum,
        DocumentTypeEnum,
        HeightDatumTypeEnum,
        HemTypeEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        SHEET_METAL_SUBTYPE_GUID,
        bend_position_name,
        bend_relief_shape_name,
        corner_relief_shape_name,
        document_type_name,
        feature_object_type_name,
        health_status_name,
        hem_type_name,
    )
    from inv_part import (
        ensure_mmgs_units,
        resolve_sketch_plane,
        sketch_circle,
        sketch_polygon,
        sketch_rectangle,
        sketch_slot,
        update_and_verify_part,
    )
    from inv_session import get_active_part_document
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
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
        select_edges,
        select_faces,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        BendLocationEnum,
        BendPositionEnum,
        BendReliefShapeEnum,
        CornerReliefShapeEnum,
        CornerTypeEnum,
        DocumentTypeEnum,
        HeightDatumTypeEnum,
        HemTypeEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        SHEET_METAL_SUBTYPE_GUID,
        bend_position_name,
        bend_relief_shape_name,
        corner_relief_shape_name,
        document_type_name,
        feature_object_type_name,
        health_status_name,
        hem_type_name,
    )
    from .inv_part import (  # type: ignore[no-redef]
        ensure_mmgs_units,
        resolve_sketch_plane,
        sketch_circle,
        sketch_polygon,
        sketch_rectangle,
        sketch_slot,
        update_and_verify_part,
    )
    from .inv_session import get_active_part_document  # type: ignore[no-redef]


_CM2_TO_MM2 = 100.0

_DIRECTION_MAP: dict[str, int] = {
    "positive": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "normal": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "+": int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    "negative": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "reverse": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "-": int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
    "symmetric": int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
    "midplane": int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection),
}

_BEND_POSITION_MAP: dict[str, int] = {
    "outside_base_face": int(BendPositionEnum.kBendPositionOutsideBaseFace),
    "outside": int(BendPositionEnum.kBendPositionOutsideBaseFace),
    "adjacent_face": int(BendPositionEnum.kBendPositionAdjacentFace),
    "adjacent": int(BendPositionEnum.kBendPositionAdjacentFace),
    "inside_bend_face": int(BendPositionEnum.kBendPositionInsideBendFace),
    "inside": int(BendPositionEnum.kBendPositionInsideBendFace),
    "tangent_to_side_face": int(BendPositionEnum.kBendPositionTangentToSideFace),
    "tangent": int(BendPositionEnum.kBendPositionTangentToSideFace),
    "inner_edge_offset": int(BendPositionEnum.kBendPositionInnerEdgeOffset),
    "outer_edge_offset": int(BendPositionEnum.kBendPositionOuterEdgeOffset),
    "inside_reference_plane": int(BendPositionEnum.kBendPositionInsideReferencePlane),
    "outside_reference_plane": int(BendPositionEnum.kBendPositionOutsideReferencePlane),
}

_HEIGHT_DATUM_MAP: dict[str, int] = {
    "outer": int(HeightDatumTypeEnum.kHeightDatumOuter),
    "inner": int(HeightDatumTypeEnum.kHeightDatumInner),
    "tangent": int(HeightDatumTypeEnum.kHeightDatumTangent),
    "outer_ortho": int(HeightDatumTypeEnum.kHeightDatumOuterOrtho),
    "inner_ortho": int(HeightDatumTypeEnum.kHeightDatumInnerOrtho),
}

_BEND_RELIEF_MAP: dict[str, int] = {
    "straight": int(BendReliefShapeEnum.kStraightBendReliefShape),
    "rectangular": int(BendReliefShapeEnum.kStraightBendReliefShape),
    "round": int(BendReliefShapeEnum.kRoundBendReliefShape),
    "obround": int(BendReliefShapeEnum.kRoundBendReliefShape),
    "default": int(BendReliefShapeEnum.kDefaultBendReliefShape),
    "tear": int(BendReliefShapeEnum.kTearBendReliefShape),
}

_CORNER_RELIEF_MAP: dict[str, int] = {
    "round": int(CornerReliefShapeEnum.kRoundCornerReliefShape),
    "square": int(CornerReliefShapeEnum.kSquareCornerReliefShape),
    "tear": int(CornerReliefShapeEnum.kTearCornerReliefShape),
    "trim_to_bend": int(CornerReliefShapeEnum.kTrimToBendReliefShape),
    "linear_weld": int(CornerReliefShapeEnum.kLinearWeldReliefShape),
    "default": int(CornerReliefShapeEnum.kDefaultCornerReliefShape),
    "arc_weld": int(CornerReliefShapeEnum.kArcWeldCornerReliefShape),
    "no_replacement": int(CornerReliefShapeEnum.kNoReplacementCornerReliefShape),
    "intersection": int(CornerReliefShapeEnum.kIntersectionCornerReliefShape),
    "full_round": int(CornerReliefShapeEnum.kFullRoundCornerReliefShape),
    "round_with_radius": int(CornerReliefShapeEnum.kRoundWithRadiusCornerReliefShape),
    "laser_weld": int(CornerReliefShapeEnum.kLaserWeldReliefShape),
}

_CORNER_TYPE_MAP: dict[str, int] = {
    "overlap": int(CornerTypeEnum.kCornerOverlap),
    "no_overlap": int(CornerTypeEnum.kCornerNoOverlap),
    "symmetric_gap": int(CornerTypeEnum.kCornerNoOverlap),
    "reverse_overlap": int(CornerTypeEnum.kCornerReverseOverlap),
}

_HEM_TYPE_MAP: dict[str, int] = {
    "single": int(HemTypeEnum.kSingleHemType),
    "teardrop": int(HemTypeEnum.kTeardropHemType),
    "rolled": int(HemTypeEnum.kRolledHemType),
    "double": int(HemTypeEnum.kDoubleHemType),
}

_BEND_LOCATION_MAP: dict[str, int] = {
    "centerline": int(BendLocationEnum.kCenterlineOfBend),
    "start": int(BendLocationEnum.kStartOfBend),
    "end": int(BendLocationEnum.kEndOfBend),
}

_VALID_ACAD_VERSIONS: frozenset[str] = frozenset(
    {"2018", "2013", "2010", "2007", "2004", "2000", "R12"}
)


# ---------------------------------------------------------------------------
# Spec Dataclass & Validation Helpers (1:1 parity with sw_sheet_metal.BaseFlangeSpec)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SheetMetalRuleSpec:
    """Manufacturable sheet metal rule parameters in MMGS millimeters."""

    thickness_mm: float
    bend_radius_mm: float
    k_factor: float = 0.42
    bend_relief_shape: str = "straight"
    bend_relief_width_mm: float | None = None
    bend_relief_depth_mm: float | None = None
    minimum_remnant_mm: float | None = None
    gap_size_mm: float | None = None
    corner_relief_shape: str | None = None
    corner_relief_size_mm: float | None = None

    def validate(self) -> None:
        """Reject invalid sheet metal parameters before entering COM."""
        if not math.isfinite(self.thickness_mm) or self.thickness_mm <= 0.0:
            raise ValueError(f"Sheet metal thickness_mm must be > 0; got {self.thickness_mm!r}")
        if not math.isfinite(self.bend_radius_mm) or self.bend_radius_mm < 0.0:
            raise ValueError(f"Sheet metal bend_radius_mm must be >= 0; got {self.bend_radius_mm!r}")
        if not math.isfinite(self.k_factor) or not (0.0 < self.k_factor < 1.0):
            raise ValueError(f"Sheet metal k_factor must be strictly between 0 and 1; got {self.k_factor!r}")
        if str(self.bend_relief_shape).strip().lower() not in _BEND_RELIEF_MAP:
            raise ValueError(
                f"Unsupported bend_relief_shape '{self.bend_relief_shape}'. Expected: {sorted(_BEND_RELIEF_MAP)}"
            )
        if self.bend_relief_width_mm is not None and (
            not math.isfinite(self.bend_relief_width_mm) or self.bend_relief_width_mm <= 0.0
        ):
            raise ValueError(f"bend_relief_width_mm must be > 0; got {self.bend_relief_width_mm!r}")
        if self.bend_relief_depth_mm is not None and (
            not math.isfinite(self.bend_relief_depth_mm) or self.bend_relief_depth_mm < 0.0
        ):
            raise ValueError(f"bend_relief_depth_mm must be >= 0; got {self.bend_relief_depth_mm!r}")
        if self.minimum_remnant_mm is not None and (
            not math.isfinite(self.minimum_remnant_mm) or self.minimum_remnant_mm <= 0.0
        ):
            raise ValueError(f"minimum_remnant_mm must be > 0; got {self.minimum_remnant_mm!r}")
        if self.gap_size_mm is not None and (
            not math.isfinite(self.gap_size_mm) or self.gap_size_mm < 0.0
        ):
            raise ValueError(f"gap_size_mm must be >= 0; got {self.gap_size_mm!r}")
        if self.corner_relief_shape is not None and (
            str(self.corner_relief_shape).strip().lower() not in _CORNER_RELIEF_MAP
        ):
            raise ValueError(
                f"Unsupported corner_relief_shape '{self.corner_relief_shape}'. Expected: {sorted(_CORNER_RELIEF_MAP)}"
            )
        if self.corner_relief_size_mm is not None and (
            not math.isfinite(self.corner_relief_size_mm) or self.corner_relief_size_mm <= 0.0
        ):
            raise ValueError(f"corner_relief_size_mm must be > 0; got {self.corner_relief_size_mm!r}")


def _round(value: Any, digits: int = 6) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    rounded = round(num, digits)
    return 0.0 if rounded == 0.0 else rounded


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
        raise ValueError(f"{name} must be > 0; got {num}")
    return num


def _resolve_direction(direction: str | int) -> int:
    if isinstance(direction, int) and not isinstance(direction, bool):
        return direction
    key = str(direction or "positive").strip().lower()
    if key not in _DIRECTION_MAP:
        raise ValueError(f"Unsupported direction '{direction}'. Expected: positive, negative, symmetric.")
    return _DIRECTION_MAP[key]


def _format_mm_expr(value_mm: float) -> str:
    return f"{float(value_mm):g} mm"


def _parse_expr_or_param_mm(param_obj: Any, expr_fallback: Any = None) -> float | None:
    """Read a length in mm from an Inventor Parameter (cm -> mm) or expression string."""
    if param_obj is not None:
        raw_val = getattr(param_obj, "Value", None)
        if raw_val is not None and not isinstance(raw_val, (bool, str)):
            try:
                num_cm = float(raw_val)
                if math.isfinite(num_cm):
                    # Internal Inventor Parameter.Value is in cm -> mm (cm * 10.0)
                    return _round(cm_to_mm(num_cm), 6)
            except (TypeError, ValueError):
                pass
    text = str(expr_fallback if expr_fallback is not None else (param_obj or "")).strip()
    if not text:
        return None
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m|in)?$", text, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "mm").lower()
    if unit == "cm":
        val = cm_to_mm(val)
    elif unit == "m":
        val *= 1000.0
    elif unit == "in":
        val *= 25.4
    return _round(val, 6)


def _parse_float_expr(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return _round(float(raw), 6)
    text = str(raw).strip()
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)", text)
    if not m:
        return None
    return _round(float(m.group(1)), 6)


def _set_feature_name(feat: Any, name: str | None) -> str:
    if feat is None:
        return ""
    if name and str(name).strip():
        try:
            feat.Name = str(name).strip()
        except Exception:
            pass
    try:
        return str(getattr(feat, "Name", "") or "")
    except Exception:
        return str(name or "")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_signature(path: Path) -> tuple[int, int] | None:
    if not path.is_file():
        return None
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _box_cm_to_mm(box: Any) -> dict[str, Any] | None:
    if box is None:
        return None
    lo = getattr(box, "MinPoint", None)
    hi = getattr(box, "MaxPoint", None)
    if lo is None or hi is None:
        return None
    try:
        # Internal Inventor Box coordinates are in cm -> mm (cm * 10.0)
        lo_mm = [_round(cm_to_mm(float(lo.X)), 6) or 0.0, _round(cm_to_mm(float(lo.Y)), 6) or 0.0, _round(cm_to_mm(float(lo.Z)), 6) or 0.0]
        hi_mm = [_round(cm_to_mm(float(hi.X)), 6) or 0.0, _round(cm_to_mm(float(hi.Y)), 6) or 0.0, _round(cm_to_mm(float(hi.Z)), 6) or 0.0]
    except Exception:
        return None
    size_mm = [_round(abs(hi_mm[i] - lo_mm[i]), 6) or 0.0 for i in range(3)]
    return {"min_mm": lo_mm, "max_mm": hi_mm, "size_mm": size_mm}


# ---------------------------------------------------------------------------
# 1. Sheet Metal Document Detection, Creation & Conversion
# ---------------------------------------------------------------------------


def get_document_subtype_id(doc: Any) -> str:
    """Read ``Document.DocumentSubType.DocumentSubTypeID`` or ``PartDocument.SubType``."""
    sub_obj = getattr(doc, "DocumentSubType", None)
    if sub_obj is not None:
        sid = getattr(sub_obj, "DocumentSubTypeID", None)
        if sid:
            return str(sid).strip().upper()
    raw_sub = getattr(doc, "SubType", None)
    if raw_sub:
        return str(raw_sub).strip().upper()
    return ""


def is_sheet_metal_document(doc: Any) -> bool:
    """Return True if ``doc`` is an Autodesk Inventor Sheet Metal PartDocument."""
    if doc is None:
        return False
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kPartDocumentObject):
        return False
    subtype = get_document_subtype_id(doc)
    if subtype == SHEET_METAL_SUBTYPE_GUID.upper():
        return True
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        return False
    cd_type = getattr(comp_def, "Type", None)
    if cd_type is not None and int(cd_type) == int(ObjectTypeEnum.kSheetMetalComponentDefinitionObject):
        return True
    return hasattr(comp_def, "SheetMetalStyles") and hasattr(comp_def, "HasFlatPattern")


def get_active_sheet_metal_document(
    app: Any,
    doc: Any = None,
) -> tuple[Any, Any]:
    """Return ``(part_doc, sheet_metal_comp_def)`` validating Sheet Metal subtype."""
    part_doc, comp_def = get_active_part_document(app, doc=doc)
    if not is_sheet_metal_document(part_doc):
        raise RuntimeError(
            f"Active PartDocument '{getattr(part_doc, 'DisplayName', '')}' is not a Sheet Metal part "
            f"(expected SubType {SHEET_METAL_SUBTYPE_GUID}). Use convert_to_sheet_metal() or "
            "new_sheet_metal_part() first."
        )
    return part_doc, comp_def


def convert_to_sheet_metal(
    app: Any,
    doc: Any = None,
) -> dict[str, Any]:
    """Convert an existing PartDocument (.ipt) to Sheet Metal via ``PartDocument.SubType``."""
    part_doc, _comp_def = get_active_part_document(app, doc=doc)
    already = is_sheet_metal_document(part_doc)
    if not already:
        # Document SubType conversion is a structural mutation; run outside API transactions.
        part_doc.SubType = SHEET_METAL_SUBTYPE_GUID
        update2 = getattr(part_doc, "Update2", None)
        if callable(update2):
            update2(True)

    confirmed = is_sheet_metal_document(part_doc)
    return {
        "ok": confirmed,
        "status": "pass" if confirmed else "fail",
        "already_sheet_metal": already,
        "converted": (not already) and confirmed,
        "display_name": str(getattr(part_doc, "DisplayName", "") or ""),
        "subtype_id": get_document_subtype_id(part_doc),
        "rule": get_sheet_metal_rule(part_doc) if confirmed else None,
    }


def new_sheet_metal_part(
    app: Any,
    *,
    template_path: str | Path | None = None,
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    bend_relief_shape: str | None = None,
    create_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a new Metric Sheet Metal ``.ipt`` via ``Sheet Metal.ipt`` preset and confirm MMGS."""
    preset_info: dict[str, Any] | None = None
    if template_path is not None and str(template_path).strip():
        resolved = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Requested sheet metal template does not exist: {resolved}")
        chosen_template = str(resolved)
    else:
        preset_info = resolve_material_part_template("sheet_metal", app=app)
        chosen = preset_info.get("template_path")
        if not chosen:
            tpl_info = resolve_metric_templates(app)
            chosen = (tpl_info.get("templates") or {}).get("sheet_metal")
        if not chosen:
            raise FileNotFoundError(
                "Sheet Metal template ('Sheet Metal.ipt' / 'Sheet Metal (mm).ipt') could not be resolved."
            )
        chosen_template = str(chosen)

    with silent_operation(app):
        doc = app.Documents.Add(
            int(DocumentTypeEnum.kPartDocumentObject),
            chosen_template,
            bool(create_visible),
        )

    if not is_sheet_metal_document(doc):
        # Document SubType conversion is a structural mutation; run outside API transactions.
        doc.SubType = SHEET_METAL_SUBTYPE_GUID

    units = ensure_mmgs_units(doc)
    rule_result: dict[str, Any] | None = None
    if any(v is not None for v in (thickness_mm, bend_radius_mm, k_factor, bend_relief_shape)):
        rule_result = configure_sheet_metal_rule(
            app,
            doc,
            thickness_mm=thickness_mm,
            bend_radius_mm=bend_radius_mm,
            k_factor=k_factor,
            bend_relief_shape=bend_relief_shape,
        )

    meta: dict[str, Any] = {
        "ok": is_sheet_metal_document(doc) and (rule_result is None or bool(rule_result.get("ok"))),
        "document_type": "Part",
        "sheet_metal": is_sheet_metal_document(doc),
        "subtype_id": get_document_subtype_id(doc),
        "display_name": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "template_path": chosen_template,
        "units": units,
        "rule": rule_result["rule"] if rule_result is not None else get_sheet_metal_rule(doc),
    }
    if preset_info is not None:
        meta["material_template"] = preset_info
    return doc, meta


# ---------------------------------------------------------------------------
# 2. Sheet Metal Rule / Style Configuration (Thickness, Bend Radius, K-Factor, Relief)
# ---------------------------------------------------------------------------


def get_sheet_metal_rule(doc: Any) -> dict[str, Any]:
    """Read active Sheet Metal rule/style parameters converted to MMGS millimeters."""
    part_doc, sm_def = get_active_sheet_metal_document(None, doc=doc)
    style = getattr(sm_def, "ActiveSheetMetalStyle", None)
    unfold = getattr(style, "UnfoldMethod", None) if style is not None else None
    if unfold is None:
        unfold = getattr(sm_def, "UnfoldMethod", None)

    thickness_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "Thickness", None),
        getattr(style, "Thickness", None) if style is not None else None,
    )
    bend_radius_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "BendRadius", None),
        getattr(style, "BendRadius", None) if style is not None else None,
    )
    relief_width_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "BendReliefWidth", None),
        getattr(style, "BendReliefWidth", None) if style is not None else None,
    )
    relief_depth_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "BendReliefDepth", None),
        getattr(style, "BendReliefDepth", None) if style is not None else None,
    )
    min_remnant_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "MinimumRemnant", None),
        getattr(style, "MinimumRemnant", None) if style is not None else None,
    )
    gap_size_mm = _parse_expr_or_param_mm(
        getattr(sm_def, "GapSize", None),
        getattr(style, "GapSize", None) if style is not None else None,
    )
    corner_relief_size_mm = (
        _parse_expr_or_param_mm(None, getattr(style, "CornerReliefSize", None))
        if style is not None
        else None
    )

    k_factor = _parse_float_expr(getattr(unfold, "kFactor", None)) if unfold is not None else None
    relief_shape_code = getattr(style, "BendReliefShape", None) if style is not None else None
    corner_relief_code = getattr(style, "CornerReliefShape", None) if style is not None else None

    return {
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "style_name": str(getattr(style, "Name", "") or "") if style is not None else None,
        "unfold_method_name": str(getattr(unfold, "Name", "") or "") if unfold is not None else None,
        "use_style_thickness": bool(getattr(sm_def, "UseSheetMetalStyleThickness", True)),
        "thickness_mm": thickness_mm,
        "bend_radius_mm": bend_radius_mm,
        "k_factor": k_factor,
        "bend_relief_shape": (
            bend_relief_shape_name(int(relief_shape_code)) if relief_shape_code is not None else None
        ),
        "bend_relief_width_mm": relief_width_mm,
        "bend_relief_depth_mm": relief_depth_mm,
        "minimum_remnant_mm": min_remnant_mm,
        "gap_size_mm": gap_size_mm,
        "corner_relief_shape": (
            corner_relief_shape_name(int(corner_relief_code)) if corner_relief_code is not None else None
        ),
        "corner_relief_size_mm": corner_relief_size_mm,
    }


def _find_style_by_name(styles_col: Any, name: str) -> Any | None:
    if styles_col is None:
        return None
    target = name.strip().lower()
    for _idx, st in iter_com_collection(styles_col):
        if str(getattr(st, "Name", "") or "").strip().lower() == target:
            return st
    return None


def _sync_param_mm(param_obj: Any, value_mm: float) -> None:
    """Set an Inventor length Parameter converting mm -> cm (mm / 10.0) on Value."""
    if param_obj is None:
        return
    # Internal Inventor Parameter.Value is in cm (mm / 10.0)
    value_cm = mm_to_cm(value_mm)
    try:
        param_obj.Value = value_cm
    except Exception:
        try:
            param_obj.Expression = _format_mm_expr(value_mm)
        except Exception:
            pass


def configure_sheet_metal_rule(
    app: Any,
    doc: Any = None,
    *,
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    bend_relief_shape: str | None = None,
    bend_relief_width_mm: float | None = None,
    bend_relief_depth_mm: float | None = None,
    minimum_remnant_mm: float | None = None,
    gap_size_mm: float | None = None,
    corner_relief_shape: str | None = None,
    corner_relief_size_mm: float | None = None,
    style_name: str | None = None,
    copy_to_new_style: bool = False,
) -> dict[str, Any]:
    """Configure Sheet Metal rule parameters (thickness, bend radius, K-factor, relief) in MMGS mm."""
    if thickness_mm is not None:
        _require_positive("thickness_mm", thickness_mm)
    if bend_radius_mm is not None:
        br = _require_finite("bend_radius_mm", bend_radius_mm)
        if br < 0.0:
            raise ValueError(f"bend_radius_mm must be >= 0; got {br}")
    if k_factor is not None:
        kf = _require_finite("k_factor", k_factor)
        if not (0.0 < kf < 1.0):
            raise ValueError(f"k_factor must be strictly between 0 and 1; got {kf}")
    if bend_relief_width_mm is not None:
        _require_positive("bend_relief_width_mm", bend_relief_width_mm)
    if bend_relief_depth_mm is not None:
        brd = _require_finite("bend_relief_depth_mm", bend_relief_depth_mm)
        if brd < 0.0:
            raise ValueError(f"bend_relief_depth_mm must be >= 0; got {brd}")
    if minimum_remnant_mm is not None:
        _require_positive("minimum_remnant_mm", minimum_remnant_mm)
    if gap_size_mm is not None:
        gs = _require_finite("gap_size_mm", gap_size_mm)
        if gs < 0.0:
            raise ValueError(f"gap_size_mm must be >= 0; got {gs}")
    if corner_relief_size_mm is not None:
        _require_positive("corner_relief_size_mm", corner_relief_size_mm)

    relief_enum: int | None = None
    if bend_relief_shape is not None:
        rkey = str(bend_relief_shape).strip().lower()
        if rkey not in _BEND_RELIEF_MAP:
            raise ValueError(
                f"Unsupported bend_relief_shape '{bend_relief_shape}'. Expected: {sorted(_BEND_RELIEF_MAP)}"
            )
        relief_enum = _BEND_RELIEF_MAP[rkey]

    corner_relief_enum: int | None = None
    if corner_relief_shape is not None:
        ckey = str(corner_relief_shape).strip().lower()
        if ckey not in _CORNER_RELIEF_MAP:
            raise ValueError(
                f"Unsupported corner_relief_shape '{corner_relief_shape}'. Expected: {sorted(_CORNER_RELIEF_MAP)}"
            )
        corner_relief_enum = _CORNER_RELIEF_MAP[ckey]

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)

    with inventor_transaction(app, part_doc, "Configure Sheet Metal Rule"):
        style = getattr(sm_def, "ActiveSheetMetalStyle", None)
        styles_col = getattr(sm_def, "SheetMetalStyles", None)

        if style_name and str(style_name).strip():
            req_name = str(style_name).strip()
            existing = _find_style_by_name(styles_col, req_name)
            if existing is not None and not copy_to_new_style:
                style = existing
                act_fn = getattr(style, "Activate", None)
                if callable(act_fn):
                    act_fn()
            elif style is not None and callable(getattr(style, "Copy", None)):
                style = style.Copy(req_name)
                act_fn = getattr(style, "Activate", None)
                if callable(act_fn):
                    act_fn()

        if thickness_mm is not None:
            if style is not None:
                style.Thickness = _format_mm_expr(thickness_mm)
                try:
                    sm_def.UseSheetMetalStyleThickness = True
                except Exception:
                    pass
            # Also synchronize Parameter.Value in internal cm (mm / 10.0) when writable
            _sync_param_mm(getattr(sm_def, "Thickness", None), thickness_mm)

        if bend_radius_mm is not None:
            if style is not None:
                style.BendRadius = _format_mm_expr(bend_radius_mm)
            _sync_param_mm(getattr(sm_def, "BendRadius", None), bend_radius_mm)

        if relief_enum is not None and style is not None:
            style.BendReliefShape = relief_enum

        if bend_relief_width_mm is not None:
            if style is not None:
                style.BendReliefWidth = _format_mm_expr(bend_relief_width_mm)
            _sync_param_mm(getattr(sm_def, "BendReliefWidth", None), bend_relief_width_mm)

        if bend_relief_depth_mm is not None:
            if style is not None:
                style.BendReliefDepth = _format_mm_expr(bend_relief_depth_mm)
            _sync_param_mm(getattr(sm_def, "BendReliefDepth", None), bend_relief_depth_mm)

        if minimum_remnant_mm is not None:
            if style is not None:
                style.MinimumRemnant = _format_mm_expr(minimum_remnant_mm)
            _sync_param_mm(getattr(sm_def, "MinimumRemnant", None), minimum_remnant_mm)

        if gap_size_mm is not None:
            if style is not None:
                style.GapSize = _format_mm_expr(gap_size_mm)
            _sync_param_mm(getattr(sm_def, "GapSize", None), gap_size_mm)

        if corner_relief_enum is not None and style is not None:
            style.CornerReliefShape = corner_relief_enum

        if corner_relief_size_mm is not None and style is not None:
            style.CornerReliefSize = _format_mm_expr(corner_relief_size_mm)

        if k_factor is not None:
            unfold = getattr(style, "UnfoldMethod", None) if style is not None else None
            if unfold is None:
                unfold = getattr(sm_def, "UnfoldMethod", None)
            if unfold is None:
                raise RuntimeError("SheetMetalStyle / SheetMetalComponentDefinition exposes no UnfoldMethod.")
            kf_expr = f"{float(k_factor):g}"
            try:
                unfold.kFactor = kf_expr
            except Exception:
                # Library-only UnfoldMethod fallback: copy locally and bind to style
                copied = unfold.Copy(f"{getattr(unfold, 'Name', 'Unfold')}_Custom")
                copied.kFactor = kf_expr
                if style is not None:
                    style.UnfoldMethod = copied
                else:
                    sm_def.UnfoldMethod = copied

    update2 = getattr(part_doc, "Update2", None)
    if callable(update2):
        update2(True)

    readback = get_sheet_metal_rule(part_doc)
    return {
        "ok": True,
        "status": "pass",
        "rule": readback,
    }


# ---------------------------------------------------------------------------
# 3. Internal Sketch, Edge & Face Resolution Helpers
# ---------------------------------------------------------------------------


def _find_sketch_by_name(comp_def: Any, sketch_name: str) -> Any:
    sketches = getattr(comp_def, "Sketches", None)
    if sketches is None:
        raise RuntimeError("ComponentDefinition does not expose Sketches.")
    target = str(sketch_name or "").strip()
    available: list[str] = []
    for _idx, sk in iter_com_collection(sketches):
        sname = str(getattr(sk, "Name", "") or "")
        available.append(sname)
        if sname == target or sname.lower() == target.lower():
            return sk
    raise LookupError(f"PlanarSketch '{target}' not found. Available sketches: {available}")


def _create_closed_profile_sketch(
    app: Any,
    doc: Any,
    comp_def: Any,
    *,
    plane: str | int = "XY",
    face_spec: Mapping[str, Any] | None = None,
    shape: str = "rectangle",
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    width_mm: float | None = None,
    height_mm: float | None = None,
    radius_mm: float | None = None,
    slot_end_x_mm: float | None = None,
    slot_end_y_mm: float | None = None,
    sides: int = 6,
    points_mm: Sequence[Sequence[float]] | None = None,
    sketch_name: str | None = None,
) -> Any:
    """Create a PlanarSketch with a closed 2D profile (all inputs in mm -> converted to cm)."""
    planar_entity, _plane_label = resolve_sketch_plane(
        comp_def, plane=plane, face_spec=face_spec, doc=doc, app=app
    )
    sk = comp_def.Sketches.Add(planar_entity)
    if sketch_name:
        _set_feature_name(sk, sketch_name)

    shape_key = str(shape or "rectangle").strip().lower()
    if points_mm is not None and len(points_mm) >= 3:
        tg = app.TransientGeometry
        pts_cm = [
            tg.CreatePoint2d(mm_to_cm(float(p[0])), mm_to_cm(float(p[1])))
            for p in points_mm
        ]
        for idx in range(len(pts_cm)):
            p1 = pts_cm[idx]
            p2 = pts_cm[(idx + 1) % len(pts_cm)]
            sk.SketchLines.AddByTwoPoints(p1, p2)
        return sk

    if shape_key == "rectangle":
        if width_mm is None or height_mm is None:
            raise ValueError("shape='rectangle' requires width_mm and height_mm.")
        sketch_rectangle(app, sk, center_x_mm, center_y_mm, width_mm, height_mm)
    elif shape_key == "circle":
        if radius_mm is None:
            raise ValueError("shape='circle' requires radius_mm.")
        sketch_circle(app, sk, center_x_mm, center_y_mm, radius_mm)
    elif shape_key == "polygon":
        if radius_mm is None:
            raise ValueError("shape='polygon' requires radius_mm.")
        sketch_polygon(app, sk, center_x_mm, center_y_mm, radius_mm, sides=sides)
    elif shape_key == "slot":
        if radius_mm is None or slot_end_x_mm is None or slot_end_y_mm is None:
            raise ValueError("shape='slot' requires radius_mm, slot_end_x_mm, and slot_end_y_mm.")
        sketch_slot(app, sk, center_x_mm, center_y_mm, slot_end_x_mm, slot_end_y_mm, radius_mm)
    else:
        raise ValueError(
            f"Unsupported sheet metal profile shape '{shape}'. Expected: rectangle, circle, polygon, slot, or points_mm."
        )
    return sk


def _resolve_edges_for_sheet_metal(
    app: Any,
    doc: Any,
    *,
    edges: Any = None,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Any, int, list[dict[str, Any]]]:
    """Resolve an Inventor EdgeCollection from direct edges or geometric ``edge_spec``."""
    if edges is not None:
        if hasattr(edges, "Count") and hasattr(edges, "Item"):
            count = int(edges.Count)
            if count == 0:
                raise ValueError("Provided EdgeCollection is empty.")
            return edges, count, []
        if isinstance(edges, Sequence):
            edge_list = list(edges)
            if not edge_list:
                raise ValueError("Provided edges list is empty.")
            col = build_edge_collection(app, edge_list)
            return col, len(edge_list), []
        col = build_edge_collection(app, [edges])
        return col, 1, []

    if edge_spec is None:
        raise ValueError("Specify either 'edge_spec' or direct 'edges' to select sheet metal edges.")

    sel = select_edges(doc, edge_spec, app=app)
    count = int(sel.get("selected_count", 0) or 0)
    if count == 0:
        raise LookupError(
            f"No sheet metal edges matched edge_spec={edge_spec!r}. "
            f"Rejected sample: {sel.get('rejected_sample', [])[:5]}"
        )
    edge_col = sel.get("edge_collection")
    if edge_col is None:
        raise RuntimeError("select_edges returned no EdgeCollection; pass a valid Inventor app.")
    return edge_col, count, list(sel.get("selected", []))


def _resolve_single_face(
    app: Any,
    doc: Any,
    *,
    face: Any = None,
    face_spec: Mapping[str, Any] | None = None,
) -> Any:
    if face is not None:
        return face
    if face_spec is None:
        raise ValueError("Specify either 'stationary_face' or 'stationary_face_spec'.")
    spec = dict(face_spec)
    spec.setdefault("surface_type", "plane")
    sel = select_faces(doc, spec, app=app)
    count = int(sel.get("selected_count", 0) or 0)
    if count == 0:
        raise LookupError(f"No face matched face_spec={spec!r}.")
    if count > 1:
        raise ValueError(f"Ambiguous face_spec={spec!r}: matched {count} faces; narrow filters to 1 face.")
    face_col = sel.get("face_collection")
    return get_com_item(face_col, 1)


# ---------------------------------------------------------------------------
# 4. Native Sheet Metal Features (Face, Flange, ContourFlange, Cut, Hem, Corners, Fold, Unfold/Refold)
# ---------------------------------------------------------------------------


def create_base_face(
    app: Any,
    doc: Any = None,
    *,
    sketch_name: str | None = None,
    plane: str | int = "XY",
    shape: str = "rectangle",
    width_mm: float | None = None,
    height_mm: float | None = None,
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    radius_mm: float | None = None,
    sides: int = 6,
    points_mm: Sequence[Sequence[float]] | None = None,
    thickness_mm: float | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float | None = None,
    direction: str | int = "positive",
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a Sheet Metal Base ``FaceFeature`` from a closed planar profile.

    1-to-1 Inventor equivalent of ``sw_sheet_metal.create_base_flange`` for closed profiles.
    """
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    dir_code = _resolve_direction(direction)

    if any(v is not None for v in (thickness_mm, bend_radius_mm, k_factor)):
        configure_sheet_metal_rule(
            app,
            part_doc,
            thickness_mm=thickness_mm,
            bend_radius_mm=bend_radius_mm,
            k_factor=k_factor,
        )

    with inventor_transaction(app, part_doc, feature_name or "Create Sheet Metal Base Face"):
        if sketch_name:
            sk = _find_sketch_by_name(sm_def, sketch_name)
        else:
            sk = _create_closed_profile_sketch(
                app,
                part_doc,
                sm_def,
                plane=plane,
                shape=shape,
                center_x_mm=center_x_mm,
                center_y_mm=center_y_mm,
                width_mm=width_mm,
                height_mm=height_mm,
                radius_mm=radius_mm,
                sides=sides,
                points_mm=points_mm,
            )
        profile = sk.Profiles.AddForSolid()
        face_feats = sm_def.Features.FaceFeatures
        defn = face_feats.CreateFaceFeatureDefinition(profile)
        defn.Direction = dir_code
        feat = face_feats.Add(defn)
        if feat is None:
            raise RuntimeError("FaceFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat, sketch_obj=sk)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "sheet_metal_face",
        "feature_name": actual_name,
        "sketch_name": str(getattr(sk, "Name", "") or ""),
        "rule": get_sheet_metal_rule(part_doc),
        "verification": verification,
    }


def add_edge_flange(
    app: Any,
    doc: Any = None,
    *,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    distance_mm: float = 20.0,
    angle_deg: float = 90.0,
    bend_position: str | int = "inside_bend_face",
    height_datum: str | int = "outer",
    direction: str | int = "positive",
    bend_radius_mm: float | None = None,
    width_type: str = "edge",
    width_mm: float | None = None,
    auto_miter: bool = True,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``FlangeFeature`` to geometrically selected edges (mm -> cm, deg -> rad)."""
    dist_mm = _require_positive("distance_mm", distance_mm)
    ang_deg = _require_finite("angle_deg", angle_deg)
    if not (0.0 < ang_deg < 180.0):
        raise ValueError(f"Flange angle_deg must be in (0, 180); got {ang_deg}")
    if bend_radius_mm is not None and _require_finite("bend_radius_mm", bend_radius_mm) < 0.0:
        raise ValueError(f"bend_radius_mm must be >= 0; got {bend_radius_mm}")

    if isinstance(bend_position, int) and not isinstance(bend_position, bool):
        bend_pos_code = bend_position
    else:
        bp_key = str(bend_position or "inside_bend_face").strip().lower()
        if bp_key not in _BEND_POSITION_MAP:
            raise ValueError(
                f"Unsupported bend_position '{bend_position}'. Expected: {sorted(_BEND_POSITION_MAP)}"
            )
        bend_pos_code = _BEND_POSITION_MAP[bp_key]

    if isinstance(height_datum, int) and not isinstance(height_datum, bool):
        datum_code = height_datum
    else:
        hd_key = str(height_datum or "outer").strip().lower()
        if hd_key not in _HEIGHT_DATUM_MAP:
            raise ValueError(
                f"Unsupported height_datum '{height_datum}'. Expected: {sorted(_HEIGHT_DATUM_MAP)}"
            )
        datum_code = _HEIGHT_DATUM_MAP[hd_key]

    dir_code = _resolve_direction(direction)
    wtype = str(width_type or "edge").strip().lower()
    if wtype not in {"edge", "centered"}:
        raise ValueError(f"Unsupported width_type '{width_type}'. Expected 'edge' or 'centered'.")
    if wtype == "centered":
        _require_positive("width_mm", width_mm)

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    edge_col, edge_count, _edge_descs = _resolve_edges_for_sheet_metal(
        app, part_doc, edges=edges, edge_spec=edge_spec
    )

    # Convert external MMGS mm -> cm (mm / 10.0) and deg -> rad (math.radians)
    dist_cm = mm_to_cm(dist_mm)
    angle_rad = deg_to_rad(ang_deg)

    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Edge Flange"):
        flange_feats = sm_def.Features.FlangeFeatures
        defn = flange_feats.CreateFlangeDefinition(edge_col, angle_rad, dist_cm)
        defn.SetDistanceHeightExtent(dist_cm, dir_code, datum_code)
        defn.BendPosition = bend_pos_code
        defn.ApplyAutoMitering = bool(auto_miter)
        if bend_radius_mm is not None:
            # Convert bend radius mm -> internal cm (mm / 10.0)
            defn.BendRadius = mm_to_cm(bend_radius_mm)
        if wtype == "centered" and width_mm is not None:
            # Convert centered flange width mm -> internal cm (mm / 10.0)
            defn.SetCenteredDefaultWidthExtent(mm_to_cm(width_mm))
        feat = flange_feats.Add(defn)
        if feat is None:
            raise RuntimeError("FlangeFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "flange",
        "feature_name": actual_name,
        "edge_count": edge_count,
        "distance_mm": _round(dist_mm, 6),
        "angle_deg": _round(ang_deg, 6),
        "bend_position": bend_position_name(bend_pos_code),
        "bend_radius_mm": _round(bend_radius_mm, 6) if bend_radius_mm is not None else None,
        "verification": verification,
    }


def add_contour_flange(
    app: Any,
    doc: Any = None,
    *,
    sketch_name: str | None = None,
    plane: str | int = "XY",
    points_mm: Sequence[Sequence[float]] | None = None,
    distance_mm: float = 50.0,
    direction: str | int = "positive",
    bend_radius_mm: float | None = None,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    thickness_mm: float | None = None,
    k_factor: float | None = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ``ContourFlangeFeature`` from an open polyline sketch (1:1 open-profile base flange parity)."""
    dist_mm = _require_positive("distance_mm", distance_mm)
    dir_code = _resolve_direction(direction)
    if bend_radius_mm is not None and _require_finite("bend_radius_mm", bend_radius_mm) < 0.0:
        raise ValueError(f"bend_radius_mm must be >= 0; got {bend_radius_mm}")

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    if any(v is not None for v in (thickness_mm, bend_radius_mm, k_factor)):
        configure_sheet_metal_rule(
            app,
            part_doc,
            thickness_mm=thickness_mm,
            bend_radius_mm=bend_radius_mm,
            k_factor=k_factor,
        )

    edge_col = None
    if edges is not None or edge_spec is not None:
        edge_col, _ecount, _edescs = _resolve_edges_for_sheet_metal(
            app, part_doc, edges=edges, edge_spec=edge_spec
        )

    # Convert extrusion distance mm -> internal cm (mm / 10.0)
    dist_cm = mm_to_cm(dist_mm)

    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Contour Flange"):
        if sketch_name:
            sk = _find_sketch_by_name(sm_def, sketch_name)
        else:
            if not points_mm or len(points_mm) < 2:
                raise ValueError("Contour flange requires either sketch_name or points_mm with >= 2 points.")
            planar_entity, _label = resolve_sketch_plane(sm_def, plane=plane, doc=part_doc, app=app)
            sk = sm_def.Sketches.Add(planar_entity)
            tg = app.TransientGeometry
            # Convert polyline coordinates mm -> internal cm (mm / 10.0)
            pts_cm = [tg.CreatePoint2d(mm_to_cm(float(p[0])), mm_to_cm(float(p[1]))) for p in points_mm]
            for idx in range(len(pts_cm) - 1):
                sk.SketchLines.AddByTwoPoints(pts_cm[idx], pts_cm[idx + 1])

        first_line = get_com_item(sk.SketchLines, 1)
        create_path = getattr(sm_def.Features, "CreatePath", None)
        path = create_path(first_line) if callable(create_path) else sk.Profiles.AddForSurface()

        cf_feats = sm_def.Features.ContourFlangeFeatures
        if edge_col is not None:
            defn = cf_feats.CreateContourFlangeDefinition(path, edge_col)
        else:
            defn = cf_feats.CreateContourFlangeDefinition(path)
        defn.SetDistanceExtent(dist_cm, dir_code)
        if bend_radius_mm is not None:
            defn.BendRadius = mm_to_cm(bend_radius_mm)
        feat = cf_feats.Add(defn)
        if feat is None:
            raise RuntimeError("ContourFlangeFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat, sketch_obj=sk)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "contour_flange",
        "feature_name": actual_name,
        "sketch_name": str(getattr(sk, "Name", "") or ""),
        "distance_mm": _round(dist_mm, 6),
        "bend_radius_mm": _round(bend_radius_mm, 6) if bend_radius_mm is not None else None,
        "verification": verification,
    }


def add_sheet_metal_cut(
    app: Any,
    doc: Any = None,
    *,
    sketch_name: str | None = None,
    plane: str | int = "XY",
    face_spec: Mapping[str, Any] | None = None,
    shape: str = "rectangle",
    center_x_mm: float = 0.0,
    center_y_mm: float = 0.0,
    width_mm: float | None = None,
    height_mm: float | None = None,
    radius_mm: float | None = None,
    slot_end_x_mm: float | None = None,
    slot_end_y_mm: float | None = None,
    sides: int = 6,
    points_mm: Sequence[Sequence[float]] | None = None,
    extent_type: str = "thickness",
    distance_mm: float | None = None,
    direction: str | int = "negative",
    cut_across_bends: bool = False,
    cut_normal_to_flat: bool = True,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a native Sheet Metal ``CutFeature`` normal across sheet thickness or bends."""
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    dir_code = _resolve_direction(direction)
    ext_key = str(extent_type or "thickness").strip().lower()
    if ext_key not in {"thickness", "through_all", "to_next", "distance"}:
        raise ValueError(
            f"Unsupported cut extent_type '{extent_type}'. Expected: thickness, through_all, to_next, distance."
        )

    eff_dist_mm: float | None = None
    if ext_key == "distance":
        eff_dist_mm = _require_positive("distance_mm", distance_mm)
    elif ext_key == "thickness":
        rule = get_sheet_metal_rule(part_doc)
        eff_dist_mm = rule.get("thickness_mm")
        if eff_dist_mm is None or eff_dist_mm <= 0.0:
            eff_dist_mm = _require_positive("distance_mm", distance_mm)

    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Cut"):
        if sketch_name:
            sk = _find_sketch_by_name(sm_def, sketch_name)
        else:
            sk = _create_closed_profile_sketch(
                app,
                part_doc,
                sm_def,
                plane=plane,
                face_spec=face_spec,
                shape=shape,
                center_x_mm=center_x_mm,
                center_y_mm=center_y_mm,
                width_mm=width_mm,
                height_mm=height_mm,
                radius_mm=radius_mm,
                slot_end_x_mm=slot_end_x_mm,
                slot_end_y_mm=slot_end_y_mm,
                sides=sides,
                points_mm=points_mm,
            )
        profile = sk.Profiles.AddForSolid()
        cut_feats = sm_def.Features.CutFeatures
        defn = cut_feats.CreateCutDefinition(profile)

        if cut_across_bends:
            # Convert cut depth mm -> internal cm (mm / 10.0)
            dist_cm = mm_to_cm(eff_dist_mm if eff_dist_mm is not None else 10.0)
            defn.SetCutAcrossBendsExtent(dist_cm)
        elif ext_key == "through_all":
            defn.SetThroughAllExtent(dir_code)
        elif ext_key == "to_next":
            defn.SetToNextExtent(dir_code)
        else:
            # thickness or explicit distance: convert mm -> internal cm (mm / 10.0)
            assert eff_dist_mm is not None
            defn.SetDistanceExtent(mm_to_cm(eff_dist_mm), dir_code)

        try:
            defn.CutNormalToFlat = bool(cut_normal_to_flat)
        except Exception:
            pass

        feat = cut_feats.Add(defn)
        if feat is None:
            raise RuntimeError("CutFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat, sketch_obj=sk)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "sheet_metal_cut",
        "feature_name": actual_name,
        "sketch_name": str(getattr(sk, "Name", "") or ""),
        "extent_type": ext_key,
        "distance_mm": _round(eff_dist_mm, 6) if eff_dist_mm is not None else None,
        "cut_across_bends": bool(cut_across_bends),
        "cut_normal_to_flat": bool(cut_normal_to_flat),
        "verification": verification,
    }


def add_hem(
    app: Any,
    doc: Any = None,
    *,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    hem_type: str = "single",
    gap_mm: float = 0.5,
    length_mm: float = 6.0,
    radius_mm: float = 2.0,
    angle_deg: float = 180.0,
    on_edge_side: bool = True,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``HemFeature`` (single, double, teardrop, or rolled) (mm -> cm, deg -> rad)."""
    hkey = str(hem_type or "single").strip().lower()
    if hkey not in _HEM_TYPE_MAP:
        raise ValueError(f"Unsupported hem_type '{hem_type}'. Expected: single, double, teardrop, rolled.")

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    edge_col, edge_count, _edescs = _resolve_edges_for_sheet_metal(
        app, part_doc, edges=edges, edge_spec=edge_spec
    )

    with inventor_transaction(app, part_doc, feature_name or f"Add Sheet Metal Hem ({hkey})"):
        hem_feats = sm_def.Features.HemFeatures
        defn = hem_feats.CreateHemDefinition(edge_col)
        if hkey == "single":
            # Convert gap/length mm -> internal cm (mm / 10.0)
            defn.SetSingleHemType(mm_to_cm(_require_positive("gap_mm", gap_mm)), mm_to_cm(_require_positive("length_mm", length_mm)))
        elif hkey == "double":
            defn.SetDoubleHemType(mm_to_cm(_require_positive("gap_mm", gap_mm)), mm_to_cm(_require_positive("length_mm", length_mm)))
        elif hkey == "teardrop":
            # Convert radius mm -> cm and angle deg -> rad
            defn.SetTeardropHemType(mm_to_cm(_require_positive("radius_mm", radius_mm)), deg_to_rad(_require_positive("angle_deg", angle_deg)))
        else:
            defn.SetRolledHemType(mm_to_cm(_require_positive("radius_mm", radius_mm)), deg_to_rad(_require_positive("angle_deg", angle_deg)))

        defn.IsOnEdgeSide = bool(on_edge_side)
        feat = hem_feats.Add(defn)
        if feat is None:
            raise RuntimeError("HemFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "hem",
        "feature_name": actual_name,
        "hem_type": hem_type_name(_HEM_TYPE_MAP[hkey]),
        "edge_count": edge_count,
        "verification": verification,
    }


def add_corner_round(
    app: Any,
    doc: Any = None,
    *,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    radius_mm: float = 2.0,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``CornerRoundFeature`` on selected corner edges (mm -> cm)."""
    rad_mm = _require_positive("radius_mm", radius_mm)
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    edge_col, edge_count, _edescs = _resolve_edges_for_sheet_metal(
        app, part_doc, edges=edges, edge_spec=edge_spec
    )

    # Convert corner round radius mm -> internal cm (mm / 10.0)
    rad_cm = mm_to_cm(rad_mm)
    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Corner Round"):
        cr_feats = sm_def.Features.CornerRoundFeatures
        defn = cr_feats.CreateCornerRoundDefinition(edge_col, rad_cm)
        feat = cr_feats.Add(defn)
        if feat is None:
            raise RuntimeError("CornerRoundFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "corner_round",
        "feature_name": actual_name,
        "radius_mm": _round(rad_mm, 6),
        "edge_count": edge_count,
        "verification": verification,
    }


def add_corner_chamfer(
    app: Any,
    doc: Any = None,
    *,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    distance_mm: float = 2.0,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``CornerChamferFeature`` on selected corner edges (mm -> cm)."""
    dist_mm = _require_positive("distance_mm", distance_mm)
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    edge_col, edge_count, _edescs = _resolve_edges_for_sheet_metal(
        app, part_doc, edges=edges, edge_spec=edge_spec
    )

    # Convert chamfer distance mm -> internal cm (mm / 10.0)
    dist_cm = mm_to_cm(dist_mm)
    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Corner Chamfer"):
        cc_feats = sm_def.Features.CornerChamferFeatures
        defn = cc_feats.CreateCornerChamferDefinition(edge_col, dist_cm)
        feat = cc_feats.Add(defn)
        if feat is None:
            raise RuntimeError("CornerChamferFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "corner_chamfer",
        "feature_name": actual_name,
        "distance_mm": _round(dist_mm, 6),
        "edge_count": edge_count,
        "verification": verification,
    }


def add_corner_seam(
    app: Any,
    doc: Any = None,
    *,
    edge_spec: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    edges: Any = None,
    gap_width_mm: float = 0.5,
    corner_type: str = "no_overlap",
    ripped_corner: bool = False,
    percent_overlap: float = 0.0,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``CornerFeature`` (corner seam / rip) on flange edges (mm -> cm)."""
    gap_mm = _require_finite("gap_width_mm", gap_width_mm)
    if gap_mm < 0.0:
        raise ValueError(f"gap_width_mm must be >= 0; got {gap_mm}")
    ct_key = str(corner_type or "no_overlap").strip().lower()
    if ct_key not in _CORNER_TYPE_MAP:
        raise ValueError(
            f"Unsupported corner_type '{corner_type}'. Expected: {sorted(_CORNER_TYPE_MAP)}"
        )

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    edge_col, edge_count, _edescs = _resolve_edges_for_sheet_metal(
        app, part_doc, edges=edges, edge_spec=edge_spec
    )

    # Convert corner gap width mm -> internal cm (mm / 10.0)
    gap_cm = mm_to_cm(gap_mm)
    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Corner Seam"):
        corner_feats = sm_def.Features.CornerFeatures
        defn = corner_feats.CreateCornerDefinition(edge_col, bool(ripped_corner))
        defn.GapWidth = gap_cm
        defn.CornerType = _CORNER_TYPE_MAP[ct_key]
        if percent_overlap > 0.0:
            defn.PercentOverlap = float(percent_overlap)
        feat = corner_feats.Add(defn)
        if feat is None:
            raise RuntimeError("CornerFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "corner_seam",
        "feature_name": actual_name,
        "gap_width_mm": _round(gap_mm, 6),
        "corner_type": ct_key,
        "ripped_corner": bool(ripped_corner),
        "edge_count": edge_count,
        "verification": verification,
    }


def add_fold(
    app: Any,
    doc: Any = None,
    *,
    sketch_name: str,
    line_index: int = 1,
    angle_deg: float = 90.0,
    bend_location: str = "centerline",
    bend_radius_mm: float | None = None,
    positive_direction: bool = True,
    positive_side: bool = True,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native Sheet Metal ``FoldFeature`` along a sketch bend line (deg -> rad, mm -> cm)."""
    ang_deg = _require_finite("angle_deg", angle_deg)
    if not (0.0 < ang_deg < 180.0):
        raise ValueError(f"Fold angle_deg must be in (0, 180); got {ang_deg}")
    loc_key = str(bend_location or "centerline").strip().lower()
    if loc_key not in _BEND_LOCATION_MAP:
        raise ValueError(f"Unsupported bend_location '{bend_location}'. Expected: centerline, start, end.")

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    sk = _find_sketch_by_name(sm_def, sketch_name)
    bend_line = get_com_item(sk.SketchLines, int(line_index))

    # Convert bend angle deg -> internal rad (math.radians)
    angle_rad = deg_to_rad(ang_deg)

    with inventor_transaction(app, part_doc, feature_name or "Add Sheet Metal Fold"):
        fold_feats = sm_def.Features.FoldFeatures
        defn = fold_feats.CreateFoldDefinition(bend_line, angle_rad)
        defn.BendLocation = _BEND_LOCATION_MAP[loc_key]
        defn.IsPositiveBendDirection = bool(positive_direction)
        defn.IsPositiveBendSide = bool(positive_side)
        if bend_radius_mm is not None:
            defn.BendRadius = mm_to_cm(_require_finite("bend_radius_mm", bend_radius_mm))
        feat = fold_feats.Add(defn)
        if feat is None:
            raise RuntimeError("FoldFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "fold",
        "feature_name": actual_name,
        "angle_deg": _round(ang_deg, 6),
        "bend_location": loc_key,
        "verification": verification,
    }


def unfold_bends(
    app: Any,
    doc: Any = None,
    *,
    stationary_face: Any = None,
    stationary_face_spec: Mapping[str, Any] | None = None,
    bends: Any = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native ``UnfoldFeature`` flattening all (or specified) bends relative to a stationary face."""
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    face_obj = _resolve_single_face(app, part_doc, face=stationary_face, face_spec=stationary_face_spec)

    with inventor_transaction(app, part_doc, feature_name or "Unfold Sheet Metal Bends"):
        unfold_feats = sm_def.Features.UnfoldFeatures
        feat = unfold_feats.Add(face_obj, bends) if bends is not None else unfold_feats.Add(face_obj)
        if feat is None:
            raise RuntimeError("UnfoldFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "unfold",
        "feature_name": actual_name,
        "verification": verification,
    }


def refold_bends(
    app: Any,
    doc: Any = None,
    *,
    stationary_face: Any = None,
    stationary_face_spec: Mapping[str, Any] | None = None,
    bends: Any = None,
    feature_name: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Add a native ``RefoldFeature`` refolding previously unfolded bends."""
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    face_obj = _resolve_single_face(app, part_doc, face=stationary_face, face_spec=stationary_face_spec)

    with inventor_transaction(app, part_doc, feature_name or "Refold Sheet Metal Bends"):
        refold_feats = sm_def.Features.RefoldFeatures
        feat = refold_feats.Add(face_obj, bends) if bends is not None else refold_feats.Add(face_obj)
        if feat is None:
            raise RuntimeError("RefoldFeatures.Add returned None.")
        actual_name = _set_feature_name(feat, feature_name)

    verification = update_and_verify_part(part_doc, feat)
    return feat, {
        "ok": bool(verification["ok"]),
        "status": verification["status"],
        "feature_type": "refold",
        "feature_name": actual_name,
        "verification": verification,
    }


# ---------------------------------------------------------------------------
# 5. Flat Pattern Extents, Bend Table Summary, Evidence & Flat-Pattern DXF Export
# ---------------------------------------------------------------------------


def _read_flat_pattern_summary(flat_pattern: Any) -> dict[str, Any]:
    """Read FlatPattern extents (cm -> mm) and FlatBendResults bend table (rad -> deg, cm -> mm)."""
    raw_len_cm = getattr(flat_pattern, "Length", None)
    raw_wid_cm = getattr(flat_pattern, "Width", None)
    # Convert FlatPattern Length/Width internal cm -> external MMGS mm (cm * 10.0)
    flat_length_mm = _round(cm_to_mm(float(raw_len_cm)), 6) if raw_len_cm is not None else None
    flat_width_mm = _round(cm_to_mm(float(raw_wid_cm)), 6) if raw_wid_cm is not None else None
    bbox_mm = _box_cm_to_mm(getattr(flat_pattern, "RangeBox", None))

    flat_area_mm2: float | None = None
    top_face = getattr(flat_pattern, "TopFace", None)
    if top_face is not None:
        ev = getattr(top_face, "Evaluator", None)
        raw_area = getattr(ev, "Area", None) if ev is not None else None
        if raw_area is not None:
            try:
                # Internal Inventor face area is cm^2 -> mm^2 (* 100.0)
                flat_area_mm2 = _round(float(raw_area) * _CM2_TO_MM2, 6)
            except (TypeError, ValueError):
                pass
    if flat_area_mm2 is None and flat_length_mm is not None and flat_width_mm is not None:
        flat_area_mm2 = _round(flat_length_mm * flat_width_mm, 6)

    bend_results_col = getattr(flat_pattern, "FlatBendResults", None)
    all_bend_rows: list[dict[str, Any]] = []
    if bend_results_col is not None:
        for idx, bres in iter_com_collection(bend_results_col):
            raw_angle_rad = getattr(bres, "Angle", None)
            raw_inner_r_cm = getattr(bres, "InnerRadius", None)
            raw_kf = getattr(bres, "kFactor", None)
            is_up = bool(getattr(bres, "IsDirectionUp", True))
            on_bottom = bool(getattr(bres, "IsOnBottomFace", False))
            all_bend_rows.append(
                {
                    "index": idx,
                    "internal_name": str(getattr(bres, "InternalName", f"Bend_{idx}") or f"Bend_{idx}"),
                    "direction": "up" if is_up else "down",
                    "angle_deg": _round(rad_to_deg(float(raw_angle_rad)), 4) if raw_angle_rad is not None else None,
                    "inner_radius_mm": _round(cm_to_mm(float(raw_inner_r_cm)), 6) if raw_inner_r_cm is not None else None,
                    "k_factor": _round(float(raw_kf), 6) if raw_kf is not None else None,
                    "on_bottom_face": on_bottom,
                }
            )

    # Inventor often emits paired top/bottom FlatBendResult entries per physical bend
    top_only = [row for row in all_bend_rows if not row["on_bottom_face"]]
    bend_table = top_only if top_only else all_bend_rows

    return {
        "flat_length_mm": flat_length_mm,
        "flat_width_mm": flat_width_mm,
        "flat_area_mm2": flat_area_mm2,
        "bounding_box_mm": bbox_mm,
        "bend_count": len(bend_table),
        "total_bend_result_entries": len(all_bend_rows),
        "bend_table": bend_table,
    }


def generate_flat_pattern(
    app: Any,
    doc: Any = None,
    *,
    base_face: Any = None,
    base_face_spec: Mapping[str, Any] | None = None,
    exit_flat_pattern_edit: bool = True,
) -> dict[str, Any]:
    """Generate (or read) the Sheet Metal ``FlatPattern`` with extents (mm) and bend table summary."""
    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)
    created_now = False

    if not bool(getattr(sm_def, "HasFlatPattern", False)):
        with silent_operation(app):
            if base_face is not None or base_face_spec is not None:
                face_obj = _resolve_single_face(app, part_doc, face=base_face, face_spec=base_face_spec)
                sm_def.Unfold2(face_obj)
            else:
                sm_def.Unfold()
        created_now = True

    fp = getattr(sm_def, "FlatPattern", None)
    if fp is None:
        raise RuntimeError(
            "SheetMetalComponentDefinition.FlatPattern is unavailable after Unfold(). "
            "Verify the sheet metal part has valid uniform thickness and non-overlapping flanges."
        )

    summary = _read_flat_pattern_summary(fp)

    if exit_flat_pattern_edit:
        exit_fn = getattr(fp, "ExitEdit", None)
        if callable(exit_fn):
            try:
                exit_fn()
            except Exception:
                pass

    return {
        "ok": True,
        "status": "pass",
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "has_flat_pattern": True,
        "created_now": created_now,
        "rule": get_sheet_metal_rule(part_doc),
        **summary,
    }


def export_flat_pattern_dxf(
    app: Any,
    doc: Any = None,
    output_path: str | Path = "",
    *,
    acad_version: str = "2018",
    include_bend_lines: bool = True,
    include_tangent_lines: bool = True,
    include_sketches: bool = False,
    merge_profiles_into_polyline: bool = True,
    simplify_splines: bool = True,
    spline_tolerance_mm: float = 0.01,
    outer_profile_layer: str = "IV_OUTER_PROFILE",
    interior_profiles_layer: str = "IV_INTERIOR_PROFILES",
    bend_up_layer: str = "IV_BEND",
    bend_down_layer: str = "IV_BEND_DOWN",
    exit_flat_pattern_edit: bool = True,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export a clean Sheet Metal Flat Pattern DXF via ``FlatPattern.DataIO.WriteDataToFile``.

    Enforces ``ensure_inside_cad_workspace()`` and verifies non-empty file size + SHA-256.
    Converts ``spline_tolerance_mm`` (mm) -> Inventor internal ``cm`` (``mm / 10.0``).
    """
    ver = str(acad_version or "2018").strip()
    if ver not in _VALID_ACAD_VERSIONS:
        raise ValueError(
            f"Unsupported acad_version '{acad_version}'. Expected one of: {sorted(_VALID_ACAD_VERSIONS)}"
        )
    tol_mm = _require_positive("spline_tolerance_mm", spline_tolerance_mm)
    if not str(output_path or "").strip():
        raise ValueError("output_path is required for flat-pattern DXF export.")

    part_doc, sm_def = get_active_sheet_metal_document(app, doc=doc)

    out = Path(os.path.expandvars(str(output_path))).expanduser()
    if out.suffix.lower() != ".dxf":
        out = out.with_suffix(".dxf")

    ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else get_cad_workspace_root()
    )
    resolved = ensure_inside_cad_workspace(out, workspace_root=ws_root)

    before_sig = _file_signature(resolved)
    if before_sig is not None and not overwrite:
        return {
            "ok": False,
            "success": False,
            "status": "blocked",
            "format": "FLAT_PATTERN_DXF",
            "output_path": str(resolved),
            "exists": True,
            "size_bytes": before_sig[0],
            "produced_this_run": False,
            "error": "Target DXF file already exists and overwrite=False.",
        }

    if not bool(getattr(sm_def, "HasFlatPattern", False)):
        with silent_operation(app):
            sm_def.Unfold()

    fp = getattr(sm_def, "FlatPattern", None)
    data_io = getattr(fp, "DataIO", None) if fp is not None else None
    if fp is None or data_io is None:
        raise RuntimeError(
            "FlatPattern.DataIO is unavailable on the active Sheet Metal document."
        )

    invisible_layers: list[str] = []
    if not include_bend_lines:
        invisible_layers.extend([bend_up_layer, bend_down_layer])
    if not include_tangent_lines:
        invisible_layers.append("IV_TANGENT")
    if not include_sketches:
        invisible_layers.append("IV_UNCONSUMED_SKETCHES")

    # Convert SplineTolerance mm -> Inventor internal cm (mm / 10.0)
    spline_tol_cm = mm_to_cm(tol_mm)
    format_parts = [
        f"FLAT PATTERN DXF?AcadVersion={ver}",
        f"OuterProfileLayer={outer_profile_layer}",
        f"InteriorProfilesLayer={interior_profiles_layer}",
        f"BendUpLayer={bend_up_layer}",
        f"BendDownLayer={bend_down_layer}",
        f"MergeProfilesIntoPolyline={'True' if merge_profiles_into_polyline else 'False'}",
        f"SimplifySplines={'True' if simplify_splines else 'False'}",
        f"SplineTolerance={spline_tol_cm:g}",
    ]
    if invisible_layers:
        format_parts.append("InvisibleLayers=" + ";".join(invisible_layers))
    data_io_spec = "&".join(format_parts)

    resolved.parent.mkdir(parents=True, exist_ok=True)
    with silent_operation(app):
        data_io.WriteDataToFile(data_io_spec, str(resolved))

    fp_summary = _read_flat_pattern_summary(fp)

    if exit_flat_pattern_edit:
        exit_fn = getattr(fp, "ExitEdit", None)
        if callable(exit_fn):
            try:
                exit_fn()
            except Exception:
                pass

    after_sig = _file_signature(resolved)
    exists = after_sig is not None
    size_bytes = after_sig[0] if after_sig is not None else 0
    produced = exists and size_bytes > 0 and (before_sig is None or after_sig != before_sig)
    sha256 = _sha256_file(resolved) if (exists and size_bytes > 0) else None

    return {
        "ok": produced,
        "success": produced,
        "status": "ok" if produced else "failed",
        "format": "FLAT_PATTERN_DXF",
        "output_path": str(resolved),
        "acad_version": ver,
        "data_io_format": data_io_spec,
        "exists": exists,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "produced_this_run": produced,
        "flat_pattern": fp_summary,
        **(
            {}
            if produced
            else {"error": f"FlatPattern.DataIO did not produce a non-empty DXF at '{resolved}'."}
        ),
    }


def sheet_metal_evidence(doc: Any) -> dict[str, Any]:
    """Read back native Sheet Metal subtype, rule, features, bodies, and flat pattern summary.

    1-to-1 audit parity with ``sw_sheet_metal.sheet_metal_evidence(model)``.
    """
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    is_sm = is_sheet_metal_document(part_doc)
    subtype_id = get_document_subtype_id(part_doc)

    feature_rows: list[dict[str, Any]] = []
    feats_col = getattr(comp_def, "Features", None)
    if feats_col is not None:
        for _idx, feat in iter_com_collection(feats_col):
            raw_t = getattr(feat, "Type", None)
            t_label = feature_object_type_name(int(raw_t)) if raw_t is not None else "feature"
            raw_h = getattr(feat, "HealthStatus", None)
            h_label = health_status_name(int(raw_h)) if raw_h is not None else "unknown"
            feature_rows.append(
                {
                    "name": str(getattr(feat, "Name", "") or ""),
                    "type": t_label,
                    "suppressed": bool(getattr(feat, "Suppressed", False)),
                    "health_status": h_label,
                }
            )

    body_rows: list[dict[str, Any]] = []
    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is not None:
        for _idx, body in iter_com_collection(bodies_col):
            is_solid = bool(getattr(body, "IsSolid", True))
            body_rows.append(
                {
                    "name": str(getattr(body, "Name", "") or ""),
                    "is_solid": is_solid,
                    "is_sheet_metal": is_sm and is_solid,
                }
            )

    rule = get_sheet_metal_rule(part_doc) if is_sm else None
    has_fp = bool(getattr(comp_def, "HasFlatPattern", False)) if is_sm else False
    fp_summary = (
        _read_flat_pattern_summary(comp_def.FlatPattern)
        if (has_fp and getattr(comp_def, "FlatPattern", None) is not None)
        else None
    )

    type_names = [row["type"] for row in feature_rows]
    solid_bodies = [row for row in body_rows if row["is_solid"]]
    return {
        "ok": is_sm,
        "document": str(getattr(part_doc, "DisplayName", "") or ""),
        "is_sheet_metal": is_sm,
        "subtype_id": subtype_id,
        "rule": rule,
        "features": feature_rows,
        "feature_types": type_names,
        "bodies": body_rows,
        "has_sheet_metal_feature": any(
            t in {"sheet_metal_face", "flange", "contour_flange", "hem", "fold", "bend", "corner_seam", "sheet_metal_cut"}
            for t in type_names
        ),
        "has_base_face": any(t in {"sheet_metal_face", "contour_flange"} for t in type_names),
        "has_flat_pattern": has_fp,
        "flat_pattern": fp_summary,
        "all_solid_bodies_are_sheet_metal": bool(solid_bodies) and all(
            row["is_sheet_metal"] for row in solid_bodies
        ),
    }


__all__ = [
    "SheetMetalRuleSpec",
    "add_contour_flange",
    "add_corner_chamfer",
    "add_corner_round",
    "add_corner_seam",
    "add_edge_flange",
    "add_fold",
    "add_hem",
    "add_sheet_metal_cut",
    "configure_sheet_metal_rule",
    "convert_to_sheet_metal",
    "create_base_face",
    "export_flat_pattern_dxf",
    "generate_flat_pattern",
    "get_active_sheet_metal_document",
    "get_document_subtype_id",
    "get_sheet_metal_rule",
    "is_sheet_metal_document",
    "new_sheet_metal_part",
    "refold_bends",
    "sheet_metal_evidence",
    "unfold_bends",
]
