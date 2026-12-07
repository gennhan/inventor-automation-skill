"""Autodesk Inventor B-Rep metrology, mass properties, hole inspection, and interference analysis.

1-to-1 enterprise port of ``sw_measure.py`` (plus B-Rep hole inspection and distance/angle
metrology) adapted to Autodesk Inventor (2021-2027, Major 25-31):
- Internal Inventor COM database units verified against TypeLib
  ``{D98A091D-3A0F-4C3E-B36E-61F62068D488}``:
  * Length: ``cm`` -> normalized to ``mm`` (``cm_to_mm``)
  * Area: ``cm^2`` -> normalized to ``mm^2`` (``* 100.0``)
  * Volume: ``cm^3`` -> exposed as both ``cm^3`` and ``mm^3`` (``* 1000.0``)
  * Angle: ``rad`` -> normalized to ``deg`` (``rad_to_deg``)
  * Mass: ``kg`` -> exposed as both ``kg`` and ``g`` (``* 1000.0``)
  * Moments of inertia: ``kg*cm^2`` -> exposed as ``kg*mm^2`` (``* 100.0``) and ``kg*cm^2``
- All COM collections are strictly 1-based via ``iter_com_collection()`` / ``get_com_item()``.
- Reuses ``inv_entity_reference`` for B-Rep cylindrical face analysis and ``inv_edge_select`` /
  ``inv_session`` for entity resolution in distance and angle measurements.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        get_com_item,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
    )
    from inv_edge_select import (
        filter_edges,
        filter_faces,
        iter_model_edges,
        iter_model_faces,
        select_edges,
        select_faces,
    )
    from inv_entity_reference import describe_face
    from inv_enums import (
        AssetValueTypeEnum,
        DocumentTypeEnum,
        InferredTypeEnum,
        MassPropertiesAccuracyEnum,
        SurfaceTypeEnum,
        document_type_name,
        mass_accuracy_name,
    )
    from inv_session import get_active_part_document, resolve_work_plane
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        get_com_item,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
    )
    from .inv_edge_select import (  # type: ignore[no-redef]
        filter_edges,
        filter_faces,
        iter_model_edges,
        iter_model_faces,
        select_edges,
        select_faces,
    )
    from .inv_entity_reference import describe_face  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        AssetValueTypeEnum,
        DocumentTypeEnum,
        InferredTypeEnum,
        MassPropertiesAccuracyEnum,
        SurfaceTypeEnum,
        document_type_name,
        mass_accuracy_name,
    )
    from .inv_session import get_active_part_document, resolve_work_plane  # type: ignore[no-redef]


_CM_TO_MM = cm_to_mm(1.0)  # 10.0
_CM2_TO_MM2 = _CM_TO_MM ** 2  # 100.0
_CM3_TO_MM3 = _CM_TO_MM ** 3  # 1000.0
_CM4_TO_MM4 = _CM_TO_MM ** 4  # 10000.0
_CM3_TO_M3 = 1e-6
_KG_TO_G = 1000.0
_KGCM2_TO_KGMM2 = _CM_TO_MM ** 2  # 100.0

_ACCURACY_MAP: dict[str, int] = {
    "low": int(MassPropertiesAccuracyEnum.k_Low),
    "medium": int(MassPropertiesAccuracyEnum.k_Medium),
    "high": int(MassPropertiesAccuracyEnum.k_High),
    "very_high": int(MassPropertiesAccuracyEnum.k_VeryHigh),
    "veryhigh": int(MassPropertiesAccuracyEnum.k_VeryHigh),
    "none": int(MassPropertiesAccuracyEnum.k_None),
}

_INFERRED_TYPE_MAP: dict[str, int] = {
    "none": int(InferredTypeEnum.kNoInference),
    "no_inference": int(InferredTypeEnum.kNoInference),
    "line": int(InferredTypeEnum.kInferredLine),
    "inferred_line": int(InferredTypeEnum.kInferredLine),
    "point": int(InferredTypeEnum.kInferredPoint),
    "inferred_point": int(InferredTypeEnum.kInferredPoint),
}


def _round(value: Any, digits: int = 6) -> float | None:
    """Safely round a finite real number; return None for None or non-finite values."""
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


def _require_vec3(name: str, values: Any) -> list[float]:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError(f"{name} must be a 3-element sequence [x, y, z]; got {values!r}")
    out: list[float] = []
    for item in values:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{name} elements must be finite numbers; got {values!r}")
        num = float(item)
        if not math.isfinite(num):
            raise ValueError(f"{name} elements must be finite; got {values!r}")
        out.append(num)
    return out


def _unit_vec(vec: Sequence[float]) -> list[float] | None:
    mag = math.sqrt(sum(float(v) * float(v) for v in vec))
    if not math.isfinite(mag) or mag < 1e-12:
        return None
    return [float(v) / mag for v in vec]


def _point_to_mm(point: Any) -> list[float] | None:
    if point is None:
        return None
    if isinstance(point, (list, tuple)) and len(point) >= 3:
        vals = [float(point[0]), float(point[1]), float(point[2])]
    else:
        try:
            vals = [float(point.X), float(point.Y), float(point.Z)]
        except Exception:
            return None
    if not all(math.isfinite(v) for v in vals):
        return None
    return [_round(cm_to_mm(v), 6) or 0.0 for v in vals]


def _box_to_metrics_mm(box: Any) -> dict[str, Any] | None:
    if box is None:
        return None
    lo = _point_to_mm(getattr(box, "MinPoint", None))
    hi = _point_to_mm(getattr(box, "MaxPoint", None))
    if lo is None or hi is None:
        return None
    size = [_round(abs(hi[i] - lo[i]), 6) or 0.0 for i in range(3)]
    diag = _round(math.sqrt(sum(v * v for v in size)), 6)
    return {
        "min_mm": lo,
        "max_mm": hi,
        "size_mm": size,
        "size_x_mm": size[0],
        "size_y_mm": size[1],
        "size_z_mm": size[2],
        "diagonal_mm": diag,
    }


def _extract_material_and_density(doc: Any, comp_def: Any) -> dict[str, Any]:
    """Read ActiveMaterial display name and physical density (kg/m^3, g/cm^3) without mutating doc."""
    material_name: str | None = None
    material_internal_name: str | None = None
    density_kg_m3: float | None = None
    is_generic = False

    active_mat = getattr(doc, "ActiveMaterial", None)
    if active_mat is not None:
        try:
            dn = getattr(active_mat, "DisplayName", None)
            nm = getattr(active_mat, "Name", None)
            material_name = str(dn or nm or "").strip() or None
            material_internal_name = str(nm or "").strip() or None
        except Exception:
            pass

        phys = getattr(active_mat, "PhysicalPropertiesAsset", None)
        if phys is not None:
            density_kg_m3 = _extract_density_from_physical_asset(phys)

    if material_name is None and comp_def is not None:
        legacy_mat = getattr(comp_def, "Material", None)
        if legacy_mat is not None:
            try:
                nm = getattr(legacy_mat, "Name", None)
                material_name = str(nm or "").strip() or None
                if density_kg_m3 is None:
                    raw_d = getattr(legacy_mat, "Density", None)
                    if raw_d is not None and math.isfinite(float(raw_d)) and float(raw_d) > 0:
                        # Legacy Inventor Material.Density is in g/cm^3 (1 g/cm^3 = 1000 kg/m^3)
                        density_kg_m3 = _round(float(raw_d) * 1000.0, 6)
            except Exception:
                pass

    if material_name:
        is_generic = material_name.strip().lower() in {"generic", "default", "none"}

    return {
        "material": material_name,
        "material_internal_name": material_internal_name,
        "material_assigned": bool(material_name) and not is_generic,
        "is_generic": is_generic,
        "density_kg_m3": density_kg_m3,
        "density_g_cm3": _round(density_kg_m3 / 1000.0, 6) if density_kg_m3 is not None else None,
    }


def _extract_density_from_physical_asset(phys_asset: Any) -> float | None:
    """Extract density in kg/m^3 from an Inventor PhysicalPropertiesAsset."""
    candidates = ("structural_Density", "physmat_Density", "Density")
    item_fn = getattr(phys_asset, "Item", None)

    def _parse_density_value(asset_val: Any) -> float | None:
        if asset_val is None:
            return None
        try:
            raw = float(getattr(asset_val, "Value", None))
        except (TypeError, ValueError):
            return None
        if not math.isfinite(raw) or raw <= 0:
            return None
        units_str = str(getattr(asset_val, "Units", "") or "").strip().lower().replace(" ", "")
        if "g/cm" in units_str or "g/cc" in units_str or "kg/dm" in units_str:
            return _round(raw * 1000.0, 6)
        if "kg/m" in units_str:
            return _round(raw, 6)
        if "lb/in" in units_str or "lbm/in" in units_str:
            return _round(raw * 27679.9047, 6)
        if "lb/ft" in units_str or "lbm/ft" in units_str:
            return _round(raw * 16.018463, 6)
        # Heuristic: Inventor physical density values are typically in g/cm^3 (0.05..25)
        # or kg/m^3 (50..25000).
        return _round(raw * 1000.0, 6) if raw < 30.0 else _round(raw, 6)

    if callable(item_fn):
        for key in candidates:
            try:
                val_obj = item_fn(key)
                parsed = _parse_density_value(val_obj)
                if parsed is not None:
                    return parsed
            except Exception:
                continue

    try:
        for _idx, val_obj in iter_com_collection(phys_asset):
            vname = str(getattr(val_obj, "Name", "") or "").lower()
            if "density" in vname:
                vtype = getattr(val_obj, "ValueType", None)
                if vtype is None or int(vtype) == int(AssetValueTypeEnum.kAssetValueTypeFloat):
                    parsed = _parse_density_value(val_obj)
                    if parsed is not None:
                        return parsed
    except Exception:
        pass

    return None


def _call_out_doubles(obj: Any, method_name: str, count: int) -> list[float] | None:
    """Invoke a COM method with ``count`` [out] double parameters (supports tuple-return and BYREF)."""
    method = getattr(obj, method_name, None)
    if not callable(method):
        return None
    # Pattern 1: pywin32 / Python mock returning a tuple directly with no args
    try:
        res = method()
        if isinstance(res, (list, tuple)) and len(res) >= count:
            vals = [float(res[i]) for i in range(count)]
            if all(math.isfinite(v) for v in vals):
                return vals
    except TypeError:
        pass
    except Exception:
        pass

    # Pattern 2: pywin32 late-binding with dummy float arguments returning tuple
    try:
        res = method(*([0.0] * count))
        if isinstance(res, (list, tuple)) and len(res) >= count:
            vals = [float(res[i]) for i in range(count)]
            if all(math.isfinite(v) for v in vals):
                return vals
    except Exception:
        pass

    # Pattern 3: Explicit pythoncom VT_BYREF | VT_R8 VARIANT arguments
    try:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client as win32  # type: ignore[import-untyped]

        refs = [win32.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_R8, 0.0) for _ in range(count)]
        res = method(*refs)
        if isinstance(res, (list, tuple)) and len(res) >= count:
            vals = [float(res[i]) for i in range(count)]
        else:
            vals = [float(r.value) for r in refs]
        if all(math.isfinite(v) for v in vals):
            return vals
    except Exception:
        return None

    return None


# ---------------------------------------------------------------------------
# 1. Bounding Box & Solid/Surface Body Counting
# ---------------------------------------------------------------------------


def collect_bounding_box(
    doc: Any,
    *,
    body_index: int | None = None,
    include_bodies: bool = True,
    include_surface_bodies: bool = False,
) -> dict[str, Any]:
    """Read overall and per-body Bounding Box in millimeters via Inventor ``RangeBox``.

    Works on both ``PartDocument`` (via ``SurfaceBodies``) and ``AssemblyDocument``
    (via ``AssemblyComponentDefinition.RangeBox`` / ``SurfaceBodies``).
    Internal Inventor COM coordinates are in ``cm`` and converted via ``cm_to_mm()``.
    """
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    result: dict[str, Any] = {
        "units": "mm",
        "document_type": document_type_name(doc_type),
        "min_mm": None,
        "max_mm": None,
        "min_corner_mm": None,
        "max_corner_mm": None,
        "size_mm": None,
        "size_x_mm": None,
        "size_y_mm": None,
        "size_z_mm": None,
        "diagonal_mm": None,
        "solid_body_count": 0,
        "surface_body_count": 0,
        "total_body_count": 0,
        "bodies": [],
        "errors": [],
    }

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        result["errors"].append("Document does not expose ComponentDefinition.")
        return result

    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    union_min: list[float] | None = None
    union_max: list[float] | None = None

    if bodies_col is not None:
        try:
            total = int(bodies_col.Count)
        except Exception as exc:
            result["errors"].append(f"Failed to read SurfaceBodies.Count: {exc}")
            total = 0

        if body_index is not None:
            if body_index < 1 or body_index > total:
                result["errors"].append(
                    f"body_index {body_index} is out of range for 1-based SurfaceBodies (Count={total})."
                )
                return result
            items = [(body_index, get_com_item(bodies_col, body_index))]
        else:
            items = list(iter_com_collection(bodies_col))

        for idx, body in items:
            is_solid = bool(getattr(body, "IsSolid", True))
            visible = bool(getattr(body, "Visible", True))
            if is_solid:
                result["solid_body_count"] += 1
            else:
                result["surface_body_count"] += 1
            result["total_body_count"] += 1

            rbox_metrics = None
            try:
                rbox_metrics = _box_to_metrics_mm(getattr(body, "RangeBox", None))
            except Exception as exc:
                result["errors"].append(f"Body {idx} failed to read RangeBox: {exc}")

            if include_bodies:
                result["bodies"].append(
                    {
                        "body_index": idx,
                        "name": str(getattr(body, "Name", f"Solid{idx}") or f"Solid{idx}"),
                        "is_solid": is_solid,
                        "visible": visible,
                        **(
                            rbox_metrics
                            if rbox_metrics is not None
                            else {
                                "min_mm": None,
                                "max_mm": None,
                                "size_mm": None,
                                "size_x_mm": None,
                                "size_y_mm": None,
                                "size_z_mm": None,
                                "diagonal_mm": None,
                            }
                        ),
                    }
                )

            if rbox_metrics is not None and (is_solid or include_surface_bodies or body_index is not None):
                lo = rbox_metrics["min_mm"]
                hi = rbox_metrics["max_mm"]
                if union_min is None:
                    union_min = list(lo)
                    union_max = list(hi)
                else:
                    assert union_max is not None
                    union_min = [min(union_min[i], lo[i]) for i in range(3)]
                    union_max = [max(union_max[i], hi[i]) for i in range(3)]

    # Fallback to ComponentDefinition.RangeBox (essential for AssemblyDocument)
    if union_min is None and body_index is None:
        try:
            comp_metrics = _box_to_metrics_mm(getattr(comp_def, "RangeBox", None))
            if comp_metrics is not None:
                union_min = comp_metrics["min_mm"]
                union_max = comp_metrics["max_mm"]
        except Exception as exc:
            result["errors"].append(f"Failed to read ComponentDefinition.RangeBox: {exc}")

    if union_min is None or union_max is None:
        if not result["errors"]:
            result["errors"].append("No measurable RangeBox found in active document.")
        return result

    size = [_round(abs(union_max[i] - union_min[i]), 6) or 0.0 for i in range(3)]
    diag = _round(math.sqrt(sum(v * v for v in size)), 6)
    min_rounded = [_round(v, 6) or 0.0 for v in union_min]
    max_rounded = [_round(v, 6) or 0.0 for v in union_max]

    result.update(
        {
            "min_mm": min_rounded,
            "max_mm": max_rounded,
            "min_corner_mm": min_rounded,
            "max_corner_mm": max_rounded,
            "size_mm": size,
            "size_x_mm": size[0],
            "size_y_mm": size[1],
            "size_z_mm": size[2],
            "diagonal_mm": diag,
        }
    )
    return result


# ---------------------------------------------------------------------------
# 2. Mass Properties (Verified Inventor Database Units -> MMGS)
# ---------------------------------------------------------------------------


def collect_mass_properties(
    doc: Any,
    *,
    density_kg_m3: float | None = None,
    accuracy: str = "high",
    include_cosmetic_welds: bool = False,
) -> dict[str, Any]:
    """Read mass, volume, surface area, center of mass, and moments of inertia.

    Verified Autodesk Inventor COM ``MassProperties`` database units:
    - ``Mass``: ``kg`` -> ``mass_kg`` (kg) and ``mass_g`` (g, ``* 1000``)
    - ``Volume``: ``cm^3`` -> ``volume_cm3`` (cm^3) and ``volume_mm3`` (mm^3, ``* 1000``)
    - ``Area``: ``cm^2`` -> ``surface_area_cm2`` (cm^2) and ``surface_area_mm2`` (mm^2, ``* 100``)
    - ``CenterOfMass``: ``Point`` in ``cm`` -> ``center_of_mass_mm`` (mm, ``* 10``)
    - ``XYZMomentsOfInertia`` / ``PrincipalMomentsOfInertia``: ``kg*cm^2`` ->
      ``kg*mm^2`` (``* 100``) and native ``kg*cm^2``
    - ``RadiusOfGyration``: ``cm`` -> ``mm`` (``* 10``)

    When ``density_kg_m3`` is supplied, mass and inertia are scaled analytically from
    measured B-Rep volume without mutating the Inventor document's material assignment.
    """
    if density_kg_m3 is not None:
        if isinstance(density_kg_m3, bool) or not isinstance(density_kg_m3, (int, float)):
            raise ValueError(f"density_kg_m3 must be a positive number; got {density_kg_m3!r}")
        if not math.isfinite(float(density_kg_m3)) or float(density_kg_m3) <= 0.0:
            raise ValueError(f"density_kg_m3 must be > 0 and finite; got {density_kg_m3!r}")

    acc_key = str(accuracy or "high").strip().lower()
    if acc_key not in _ACCURACY_MAP:
        raise ValueError(
            f"Unsupported accuracy '{accuracy}'. Expected one of: low, medium, high, very_high."
        )

    result: dict[str, Any] = {
        "units": {
            "mass_kg": "kg",
            "mass_g": "g",
            "length": "mm",
            "area": "mm2",
            "area_native": "cm2",
            "volume_cm3": "cm3",
            "volume_mm3": "mm3",
            "inertia": "kg*mm2",
            "inertia_native": "kg*cm2",
            "density": "kg/m3",
            "density_g_cm3": "g/cm3",
        },
        "mass_kg": None,
        "mass_g": None,
        "volume_cm3": None,
        "volume_mm3": None,
        "surface_area_cm2": None,
        "surface_area_mm2": None,
        "center_of_mass_mm": None,
        "moment_of_inertia_kg_mm2": None,
        "xyz_moments_of_inertia_kg_mm2": None,
        "xyz_moments_of_inertia_kg_cm2": None,
        "principal_moments_of_inertia_kg_mm2": None,
        "principal_moments_of_inertia_kg_cm2": None,
        "radius_of_gyration_mm": None,
        "density_kg_m3": None,
        "density_g_cm3": None,
        "implied_density_kg_m3": None,
        "material": None,
        "material_assigned": False,
        "density_overridden": False,
        "mass_overridden_in_doc": None,
        "volume_overridden_in_doc": None,
        "accuracy": acc_key,
        "warnings": [],
        "errors": [],
    }

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        result["errors"].append("Document does not expose ComponentDefinition.")
        return result

    mat_info = _extract_material_and_density(doc, comp_def)
    result["material"] = mat_info["material"]
    result["material_assigned"] = mat_info["material_assigned"]
    if not mat_info["material_assigned"]:
        result["warnings"].append(
            "Document material is unassigned or 'Generic' (default density ~1000 kg/m^3). "
            "Assign an engineering material via inv_set_material or pass density_kg_m3 before "
            "using mass for engineering calculations."
        )

    mp = getattr(comp_def, "MassProperties", None)
    if mp is None:
        result["errors"].append("ComponentDefinition.MassProperties is unavailable.")
        return result

    # Configure computation accuracy safely
    try:
        mp.Accuracy = _ACCURACY_MAP[acc_key]
    except Exception:
        pass
    try:
        if include_cosmetic_welds:
            mp.IncludeCosmeticWelds = True
    except Exception:
        pass

    try:
        actual_acc = getattr(mp, "Accuracy", None)
        if actual_acc is not None:
            result["accuracy"] = mass_accuracy_name(int(actual_acc))
    except Exception:
        pass

    try:
        result["mass_overridden_in_doc"] = bool(getattr(mp, "MassOverridden", False))
        result["volume_overridden_in_doc"] = bool(getattr(mp, "VolumeOverridden", False))
    except Exception:
        pass

    raw_mass_kg: float | None = None
    try:
        val = getattr(mp, "Mass", None)
        if val is not None and math.isfinite(float(val)):
            raw_mass_kg = float(val)
    except Exception as exc:
        result["errors"].append(f"Failed to read MassProperties.Mass: {exc}")

    raw_vol_cm3: float | None = None
    try:
        val = getattr(mp, "Volume", None)
        if val is not None and math.isfinite(float(val)):
            raw_vol_cm3 = float(val)
    except Exception as exc:
        result["errors"].append(f"Failed to read MassProperties.Volume: {exc}")

    raw_area_cm2: float | None = None
    try:
        val = getattr(mp, "Area", None)
        if val is not None and math.isfinite(float(val)):
            raw_area_cm2 = float(val)
    except Exception as exc:
        result["errors"].append(f"Failed to read MassProperties.Area: {exc}")

    if raw_vol_cm3 is not None:
        result["volume_cm3"] = _round(raw_vol_cm3, 6)
        result["volume_mm3"] = _round(raw_vol_cm3 * _CM3_TO_MM3, 6)

    if raw_area_cm2 is not None:
        result["surface_area_cm2"] = _round(raw_area_cm2, 6)
        result["surface_area_mm2"] = _round(raw_area_cm2 * _CM2_TO_MM2, 6)

    implied_density_kg_m3: float | None = None
    if raw_mass_kg is not None and raw_vol_cm3 is not None and raw_vol_cm3 > 0.0:
        implied_density_kg_m3 = _round(raw_mass_kg / (raw_vol_cm3 * _CM3_TO_M3), 6)
    result["implied_density_kg_m3"] = implied_density_kg_m3

    # Apply optional non-destructive density override
    scale_factor = 1.0
    if density_kg_m3 is not None:
        req_density = float(density_kg_m3)
        result["density_overridden"] = True
        result["density_kg_m3"] = _round(req_density, 6)
        result["density_g_cm3"] = _round(req_density / 1000.0, 6)
        if raw_mass_kg is not None:
            result["document_mass_kg"] = _round(raw_mass_kg, 6)
            result["document_mass_g"] = _round(raw_mass_kg * _KG_TO_G, 6)
        if raw_vol_cm3 is not None:
            eff_mass_kg = raw_vol_cm3 * _CM3_TO_M3 * req_density
            result["mass_kg"] = _round(eff_mass_kg, 6)
            result["mass_g"] = _round(eff_mass_kg * _KG_TO_G, 6)
            if implied_density_kg_m3 and implied_density_kg_m3 > 0.0:
                scale_factor = req_density / implied_density_kg_m3
        elif raw_mass_kg is not None:
            result["mass_kg"] = _round(raw_mass_kg, 6)
            result["mass_g"] = _round(raw_mass_kg * _KG_TO_G, 6)
            result["warnings"].append(
                "Volume was unavailable; density_kg_m3 override could not rescale mass."
            )
    else:
        if raw_mass_kg is not None:
            result["mass_kg"] = _round(raw_mass_kg, 6)
            result["mass_g"] = _round(raw_mass_kg * _KG_TO_G, 6)
        effective_density = mat_info["density_kg_m3"] or implied_density_kg_m3
        result["density_kg_m3"] = effective_density
        result["density_g_cm3"] = (
            _round(effective_density / 1000.0, 6) if effective_density is not None else None
        )

    # CenterOfMass (Point in cm -> mm)
    try:
        com_pt = getattr(mp, "CenterOfMass", None)
        com_mm = _point_to_mm(com_pt)
        if com_mm is not None:
            result["center_of_mass_mm"] = com_mm
    except Exception as exc:
        result["errors"].append(f"Failed to read MassProperties.CenterOfMass: {exc}")

    # XYZMomentsOfInertia (Ixx, Iyy, Izz, Ixy, Iyz, Ixz in kg*cm^2)
    xyz_raw = _call_out_doubles(mp, "XYZMomentsOfInertia", 6)
    if xyz_raw is not None:
        xyz_cm2 = [_round(v * scale_factor, 6) or 0.0 for v in xyz_raw]
        xyz_mm2 = [_round(v * scale_factor * _KGCM2_TO_KGMM2, 6) or 0.0 for v in xyz_raw]
        ixx, iyy, izz, ixy, iyz, ixz = xyz_mm2
        result["xyz_moments_of_inertia_kg_cm2"] = {
            "Ixx": xyz_cm2[0],
            "Iyy": xyz_cm2[1],
            "Izz": xyz_cm2[2],
            "Ixy": xyz_cm2[3],
            "Iyz": xyz_cm2[4],
            "Ixz": xyz_cm2[5],
        }
        result["xyz_moments_of_inertia_kg_mm2"] = {
            "Ixx": ixx,
            "Iyy": iyy,
            "Izz": izz,
            "Ixy": ixy,
            "Iyz": iyz,
            "Ixz": ixz,
        }
        # 3x3 symmetric inertia tensor parity with sw_measure.py
        result["moment_of_inertia_kg_mm2"] = [
            [ixx, ixy, ixz],
            [ixy, iyy, iyz],
            [ixz, iyz, izz],
        ]

    # PrincipalMomentsOfInertia (I1, I2, I3 in kg*cm^2)
    princ_raw = _call_out_doubles(mp, "PrincipalMomentsOfInertia", 3)
    if princ_raw is not None:
        result["principal_moments_of_inertia_kg_cm2"] = [
            _round(v * scale_factor, 6) for v in princ_raw
        ]
        result["principal_moments_of_inertia_kg_mm2"] = [
            _round(v * scale_factor * _KGCM2_TO_KGMM2, 6) for v in princ_raw
        ]

    # RadiusOfGyration (Kx, Ky, Kz in cm -> mm)
    rog_raw = _call_out_doubles(mp, "RadiusOfGyration", 3)
    if rog_raw is not None:
        result["radius_of_gyration_mm"] = [_round(cm_to_mm(v), 6) for v in rog_raw]

    return result


# ---------------------------------------------------------------------------
# 3. Cylindrical Hole / Boss B-Rep Metrology & Hole Position Validation
# ---------------------------------------------------------------------------


def _axis_distance_mm(
    expected_point: Sequence[float],
    actual_point: Sequence[float],
    axis: Sequence[float],
) -> float:
    """Perpendicular distance (mm) from ``expected_point`` to the infinite hole axis."""
    if len(expected_point) < 3 or len(actual_point) < 3:
        return float("inf")
    diff = [float(expected_point[i]) - float(actual_point[i]) for i in range(3)]
    u = _unit_vec(axis) if len(axis) >= 3 else None
    if u is None:
        return math.sqrt(sum(c * c for c in diff))
    proj = sum(diff[i] * u[i] for i in range(3))
    perp = [diff[i] - proj * u[i] for i in range(3)]
    return math.sqrt(sum(c * c for c in perp))


def _is_owned_by_hole_feature(face: Any) -> bool:
    """Return True when *face* is created by a native Inventor ``HoleFeature``."""
    try:
        feat = getattr(face, "CreatedByFeature", None)
        if feat is None:
            return False
        ftype = getattr(feat, "Type", None)
        if ftype is not None:
            try:
                if int(ftype) in (83912192, 83958784):  # kHoleFeatureObject / kHoleFeatureProxyObject
                    return True
            except (TypeError, ValueError):
                pass
        if getattr(feat, "HoleDiameter", None) is not None or getattr(feat, "HoleType", None) is not None:
            return True
    except Exception:
        return False
    return False


def _probe_cylinder_internal_via_body(
    face: Any,
    point_mm: Sequence[float],
    r_unit: Sequence[float],
    radius_mm: float | None,
) -> bool | None:
    """Use ``SurfaceBody.IsPointInside`` to distinguish internal hole vs external boss.

    Stepping radially outward from ``PointOnFace`` along ``+r_unit`` enters solid material
    for an internal hole and leaves solid material for an external boss.
    """
    body = getattr(face, "Parent", None)
    is_inside_fn = getattr(body, "IsPointInside", None) if body is not None else None
    if not callable(is_inside_fn):
        return None
    eps_mm = min(float(radius_mm) * 0.1, 0.1) if (radius_mm and radius_mm > 0.0) else 0.05
    p_out_cm = [mm_to_cm(float(point_mm[i]) + eps_mm * float(r_unit[i])) for i in range(3)]
    p_in_cm = [mm_to_cm(float(point_mm[i]) - eps_mm * float(r_unit[i])) for i in range(3)]
    try:
        out_inside = bool(is_inside_fn(p_out_cm, False))
        in_inside = bool(is_inside_fn(p_in_cm, False))
    except Exception:
        try:
            out_inside = bool(is_inside_fn(p_out_cm))
            in_inside = bool(is_inside_fn(p_in_cm))
        except Exception:
            return None
    if out_inside and not in_inside:
        return True
    if in_inside and not out_inside:
        return False
    return None


def _classify_cylinder_internal(
    face: Any,
    face_desc: Mapping[str, Any],
) -> tuple[bool, str]:
    """Classify a cylindrical B-Rep face as internal hole vs external boss.

    Priority:
    1. Outward face normal vs radial vector from cylinder axis to PointOnFace:
       ``dot(normal, radial) < 0`` => normal points inward toward axis => internal hole.
       ``dot(normal, radial) > 0`` => normal points outward away from axis => external boss.
    2. Native ``HoleFeature`` ownership (``CreatedByFeature`` is ``kHoleFeatureObject``).
    3. ``SurfaceBody.IsPointInside`` radial offset probe at ``PointOnFace ± eps * r_unit``.
    4. Fallback to Inventor ``Face.IsParamReversed``.
    """
    normal = face_desc.get("normal")
    base = face_desc.get("base_point_mm")
    axis = face_desc.get("axis")
    point = face_desc.get("centroid_mm")
    radius_mm = face_desc.get("radius_mm")

    r_unit: list[float] | None = None
    if base is not None and axis is not None and point is not None:
        u = _unit_vec(axis)
        if u is not None:
            v = [float(point[i]) - float(base[i]) for i in range(3)]
            axial_proj = sum(v[i] * u[i] for i in range(3))
            radial = [v[i] - axial_proj * u[i] for i in range(3)]
            r_unit = _unit_vec(radial)

    if normal is not None and r_unit is not None:
        dot_val = sum(float(normal[i]) * r_unit[i] for i in range(3))
        if abs(dot_val) > 1e-4:
            return (dot_val < 0.0), "outward_normal_vs_radial"

    if _is_owned_by_hole_feature(face):
        return True, "hole_feature_owner"

    if point is not None and r_unit is not None:
        probe_res = _probe_cylinder_internal_via_body(face, point, r_unit, radius_mm)
        if probe_res is not None:
            return probe_res, "body_is_point_inside"

    is_rev = bool(getattr(face, "IsParamReversed", False))
    return is_rev, "is_param_reversed"


def _compute_cylinder_center_and_depth(
    face_desc: Mapping[str, Any],
) -> tuple[list[float] | None, float | None]:
    """Compute cylinder center coordinate along axis and axial depth/height in mm."""
    base = face_desc.get("base_point_mm")
    axis = face_desc.get("axis")
    rbox = face_desc.get("range_box_mm")
    diameter_mm = face_desc.get("diameter_mm")
    area_mm2 = face_desc.get("area_mm2")

    depth_mm: float | None = None
    if area_mm2 is not None and diameter_mm is not None and diameter_mm > 0.0:
        circumference = math.pi * float(diameter_mm)
        if circumference > 0.0:
            depth_mm = _round(float(area_mm2) / circumference, 6)

    center_mm = list(base) if base is not None else None
    u = _unit_vec(axis) if axis is not None else None

    if rbox is not None and u is not None:
        lo = rbox.get("min_mm")
        hi = rbox.get("max_mm")
        if lo is not None and hi is not None:
            box_mid = [(lo[i] + hi[i]) / 2.0 for i in range(3)]
            if base is not None:
                # Project box midpoint onto cylinder axis so center sits at mid-depth
                delta = [box_mid[i] - float(base[i]) for i in range(3)]
                t_mid = sum(delta[i] * u[i] for i in range(3))
                center_mm = [_round(float(base[i]) + t_mid * u[i], 6) or 0.0 for i in range(3)]
            else:
                center_mm = [_round(c, 6) or 0.0 for c in box_mid]

            # If area was missing, estimate axial span from bounding box projection along axis
            if depth_mm is None:
                span = sum(abs(hi[i] - lo[i]) * abs(u[i]) for i in range(3))
                if span > 0.0:
                    depth_mm = _round(span, 6)

    return center_mm, depth_mm


def validate_hole_positions(
    measurements: Mapping[str, Any],
    expected_holes: Sequence[Mapping[str, Any]],
    *,
    position_tolerance_mm: float = 0.1,
    diameter_tolerance_mm: float = 0.05,
) -> dict[str, Any]:
    """Validate expected hole diameters and axis positions against B-Rep hole measurements.

    1-to-1 port of ``validate_hole_positions`` from the SolidWorks reference.
    """
    actual = list(measurements.get("holes") or [])
    checks: list[dict[str, Any]] = []
    used: set[int] = set()

    for index, expected in enumerate(expected_holes):
        expected_position = expected.get("position_mm") or expected.get("center_mm") or []
        expected_diameter = float(expected.get("diameter_mm", 0.0))
        best: tuple[float, int, Mapping[str, Any], float, float] | None = None

        for actual_index, candidate in enumerate(actual):
            if actual_index in used or len(expected_position) < 3:
                continue
            cand_diam = float(candidate.get("diameter_mm") or 0.0)
            cand_pos = candidate.get("position_mm") or candidate.get("center_mm") or []
            cand_axis = candidate.get("axis") or []
            diameter_error = abs(cand_diam - expected_diameter)
            position_error = _axis_distance_mm(expected_position, cand_pos, cand_axis)
            score = diameter_error + position_error
            if best is None or score < best[0]:
                best = (score, actual_index, candidate, diameter_error, position_error)

        passed = bool(
            best is not None
            and best[3] <= float(diameter_tolerance_mm)
            and best[4] <= float(position_tolerance_mm)
        )
        if passed and best is not None:
            used.add(best[1])

        checks.append(
            {
                "id": expected.get("id") or f"hole-{index + 1}",
                "passed": passed,
                "expected_diameter_mm": _round(expected_diameter, 6),
                "expected_position_mm": [_round(float(v), 6) for v in expected_position],
                "actual_diameter_mm": best[2].get("diameter_mm") if best is not None else None,
                "actual_position_mm": best[2].get("position_mm") if best is not None else None,
                "diameter_error_mm": _round(best[3], 6) if best is not None else None,
                "position_error_mm": _round(best[4], 6) if best is not None else None,
                "evidence_scope": "B-Rep cylinder diameter and axis position only",
            }
        )

    return {
        "status": "pass" if checks and all(item["passed"] for item in checks) else "fail",
        "position_tolerance_mm": float(position_tolerance_mm),
        "diameter_tolerance_mm": float(diameter_tolerance_mm),
        "checks": checks,
        "matched_count": len(used),
        "unmatched_actual_count": max(0, len(actual) - len(used)),
    }


def inspect_cylindrical_features(
    doc: Any,
    *,
    body_index: int | None = None,
    expected_holes: Sequence[Mapping[str, Any]] | None = None,
    position_tolerance_mm: float = 0.1,
    diameter_tolerance_mm: float = 0.05,
) -> dict[str, Any]:
    """Inspect all cylindrical B-Rep faces on a PartDocument, classifying internal holes vs bosses.

    Reuses ``inv_entity_reference.describe_face()`` to extract diameter (mm), radius (mm),
    axis vector, center coordinates (mm), axial depth/height (mm), and internal-hole vs
    external-boss classification.
    """
    part_doc, comp_def = get_active_part_document(None, doc=doc)
    result: dict[str, Any] = {
        "ok": True,
        "units": "mm",
        "document_name": str(getattr(part_doc, "DisplayName", "") or ""),
        "measurement_source": "Inventor B-Rep cylindrical faces via inv_entity_reference",
        "hole_count": 0,
        "boss_count": 0,
        "slot_arc_count": 0,
        "cylindrical_face_count": 0,
        "holes": [],
        "bosses": [],
        "slot_arc_candidates": [],
        "cylindrical_faces": [],
        "position_checks": None,
        "errors": [],
    }

    bodies_col = getattr(comp_def, "SurfaceBodies", None)
    if bodies_col is None:
        result["ok"] = False
        result["errors"].append("PartComponentDefinition does not expose SurfaceBodies.")
        return result

    total_bodies = int(getattr(bodies_col, "Count", 0))
    if body_index is not None:
        if body_index < 1 or body_index > total_bodies:
            result["ok"] = False
            result["errors"].append(
                f"body_index {body_index} out of range for 1-based SurfaceBodies (Count={total_bodies})."
            )
            return result
        body_items = [(body_index, get_com_item(bodies_col, body_index))]
    else:
        body_items = list(iter_com_collection(bodies_col))

    for b_idx, body in body_items:
        faces_col = getattr(body, "Faces", None)
        if faces_col is None:
            continue
        for f_idx, face in iter_com_collection(faces_col):
            raw_st = getattr(face, "SurfaceType", int(SurfaceTypeEnum.kUnknownSurface))
            try:
                st_code = int(raw_st)
            except (TypeError, ValueError):
                continue
            if st_code != int(SurfaceTypeEnum.kCylinderSurface):
                continue

            desc = describe_face(face, body_index=b_idx, face_index=f_idx)
            internal, method_used = _classify_cylinder_internal(face, desc)
            center_mm, depth_mm = _compute_cylinder_center_and_depth(desc)

            classification = "internal_hole" if internal else "external_boss"
            edge_count = int(desc.get("edge_count") or 0)
            entry: dict[str, Any] = {
                "entity_id": desc["entity_id"],
                "body_index": b_idx,
                "face_index": f_idx,
                "transient_key": desc["transient_key"],
                "feature_name": desc["feature_name"],
                "classification": classification,
                "internal": internal,
                "classification_method": method_used,
                "diameter_mm": desc["diameter_mm"],
                "radius_mm": desc["radius_mm"],
                "axis": desc["axis"],
                "center_mm": center_mm,
                "position_mm": center_mm,
                "base_point_mm": desc["base_point_mm"],
                "depth_mm": depth_mm,
                "axial_length_mm": depth_mm,
                "area_mm2": desc["area_mm2"],
                "edge_count": edge_count,
                "geometry_signature": desc["geometry_signature"],
            }
            result["cylindrical_faces"].append(entry)

            if internal:
                if edge_count > 2:
                    slot_entry = dict(entry)
                    slot_entry["classification_reason"] = (
                        "Internal cylinder has more than two boundary edges (slot/partial arc candidate)."
                    )
                    result["slot_arc_candidates"].append(slot_entry)
                else:
                    result["holes"].append(entry)
            else:
                result["bosses"].append(entry)

    result["hole_count"] = len(result["holes"])
    result["boss_count"] = len(result["bosses"])
    result["slot_arc_count"] = len(result["slot_arc_candidates"])
    result["cylindrical_face_count"] = len(result["cylindrical_faces"])

    if expected_holes:
        checks = validate_hole_positions(
            result,
            expected_holes,
            position_tolerance_mm=position_tolerance_mm,
            diameter_tolerance_mm=diameter_tolerance_mm,
        )
        result["position_checks"] = checks
        if checks["status"] != "pass":
            result["ok"] = False

    return result


inspect_holes = inspect_cylindrical_features


# ---------------------------------------------------------------------------
# 4. Combined Part Metrology Summary
# ---------------------------------------------------------------------------


def measure_part(
    doc: Any,
    *,
    density_kg_m3: float | None = None,
    accuracy: str = "high",
    include_holes: bool = True,
    body_index: int | None = None,
) -> dict[str, Any]:
    """Run full B-Rep metrology: Bounding Box, solid/surface body count, mass properties, and holes."""
    bbox = collect_bounding_box(doc, body_index=body_index, include_bodies=True)
    mass = collect_mass_properties(doc, density_kg_m3=density_kg_m3, accuracy=accuracy)
    holes_info: dict[str, Any] | None = None

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if include_holes and doc_type == int(DocumentTypeEnum.kPartDocumentObject):
        try:
            holes_info = inspect_cylindrical_features(doc, body_index=body_index)
        except Exception as exc:
            holes_info = {"ok": False, "holes": [], "bosses": [], "errors": [str(exc)]}

    errors = list(bbox.get("errors") or []) + list(mass.get("errors") or [])
    if holes_info is not None:
        errors.extend(holes_info.get("errors") or [])

    return {
        "ok": len(errors) == 0,
        "status": "pass" if not errors else "warn",
        "document_name": str(getattr(doc, "DisplayName", "") or ""),
        "document_type": document_type_name(doc_type),
        "solid_body_count": bbox["solid_body_count"],
        "surface_body_count": bbox["surface_body_count"],
        "bounding_box": bbox,
        "mass_properties": mass,
        "cylindrical_features": holes_info,
        "warnings": list(mass.get("warnings") or []),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 5. Point-to-Point & Entity-to-Entity Distance / Angle Metrology
# ---------------------------------------------------------------------------


def _resolve_measure_entity(
    doc: Any,
    *,
    entity: Any = None,
    face_spec: Mapping[str, Any] | None = None,
    edge_spec: Mapping[str, Any] | None = None,
    plane: str | int | None = None,
    point_mm: Sequence[float] | None = None,
    app: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Resolve a COM entity (Face, Edge, WorkPlane, or transient Point) plus descriptor metadata."""
    if entity is not None:
        return entity, {"source": "direct_entity"}

    if point_mm is not None:
        pt_mm = _require_vec3("point_mm", point_mm)
        tg = getattr(app, "TransientGeometry", None) if app is not None else None
        if tg is not None:
            pt_obj = tg.CreatePoint(mm_to_cm(pt_mm[0]), mm_to_cm(pt_mm[1]), mm_to_cm(pt_mm[2]))
            return pt_obj, {"source": "point_mm", "point_mm": pt_mm}
        return None, {"source": "point_mm", "point_mm": pt_mm}

    if face_spec is not None:
        descriptors, _errs = iter_model_faces(doc)
        matched, _rej = filter_faces(descriptors, **dict(face_spec))
        if not matched:
            raise LookupError(f"face_spec matched 0 faces: {face_spec!r}")
        first = matched[0]
        clean_desc = {k: v for k, v in first.items() if k not in {"face", "body"}}
        return first["face"], {
            "source": "face_spec",
            "descriptor": clean_desc,
            "matched_count": len(matched),
        }

    if edge_spec is not None:
        descriptors, _errs = iter_model_edges(doc)
        matched, _rej = filter_edges(descriptors, **dict(edge_spec))
        if not matched:
            raise LookupError(f"edge_spec matched 0 edges: {edge_spec!r}")
        first = matched[0]
        clean_desc = {k: v for k, v in first.items() if k not in {"edge", "body"}}
        return first["edge"], {
            "source": "edge_spec",
            "descriptor": clean_desc,
            "matched_count": len(matched),
        }

    if plane is not None:
        comp_def = getattr(doc, "ComponentDefinition", None)
        wp = resolve_work_plane(comp_def, plane)
        return wp, {"source": "work_plane", "name": str(getattr(wp, "Name", plane))}

    raise ValueError("Specify one of: entity, point_mm, face_spec, edge_spec, or plane.")


def _analytical_distance_mm(meta_a: Mapping[str, Any], meta_b: Mapping[str, Any]) -> float | None:
    """Compute exact analytical distance in mm when COM MeasureTools is unavailable."""
    pa = meta_a.get("point_mm")
    pb = meta_b.get("point_mm")
    if pa is not None and pb is not None:
        return math.sqrt(sum((pb[i] - pa[i]) ** 2 for i in range(3)))

    da = meta_a.get("descriptor") or {}
    db = meta_b.get("descriptor") or {}
    # Parallel planar faces -> perpendicular plane-to-plane distance
    if da.get("surface_type") == "plane" and db.get("surface_type") == "plane":
        na = _unit_vec(da.get("normal") or [])
        nb = _unit_vec(db.get("normal") or [])
        ca = da.get("centroid_mm")
        cb = db.get("centroid_mm")
        if na is not None and nb is not None and ca is not None and cb is not None:
            if abs(sum(na[i] * nb[i] for i in range(3))) > 0.9999:
                diff = [cb[i] - ca[i] for i in range(3)]
                return abs(sum(diff[i] * na[i] for i in range(3)))

    ca = pa or da.get("centroid_mm") or da.get("mid_point_mm")
    cb = pb or db.get("centroid_mm") or db.get("mid_point_mm")
    if ca is not None and cb is not None:
        return math.sqrt(sum((cb[i] - ca[i]) ** 2 for i in range(3)))
    return None


def measure_distance(
    app: Any = None,
    doc: Any = None,
    *,
    point_a_mm: Sequence[float] | None = None,
    point_b_mm: Sequence[float] | None = None,
    entity_one: Any = None,
    entity_two: Any = None,
    face_spec_a: Mapping[str, Any] | None = None,
    face_spec_b: Mapping[str, Any] | None = None,
    edge_spec_a: Mapping[str, Any] | None = None,
    edge_spec_b: Mapping[str, Any] | None = None,
    plane_a: str | int | None = None,
    plane_b: str | int | None = None,
    inferred_one: str = "none",
    inferred_two: str = "none",
) -> dict[str, Any]:
    """Measure point-to-point or entity-to-entity minimum distance in millimeters.

    Uses ``app.MeasureTools.GetMinimumDistance()`` (``cm -> mm``) when COM entities are
    resolved, with exact analytical point/plane fallback.
    """
    # Fast path: pure point-to-point distance
    if (
        point_a_mm is not None
        and point_b_mm is not None
        and entity_one is None
        and entity_two is None
        and face_spec_a is None
        and face_spec_b is None
        and edge_spec_a is None
        and edge_spec_b is None
        and plane_a is None
        and plane_b is None
    ):
        pa = _require_vec3("point_a_mm", point_a_mm)
        pb = _require_vec3("point_b_mm", point_b_mm)
        delta = [_round(pb[i] - pa[i], 6) or 0.0 for i in range(3)]
        dist = _round(math.sqrt(sum(c * c for c in delta)), 6)
        return {
            "ok": True,
            "units": "mm",
            "distance_mm": dist,
            "delta_mm": delta,
            "point_a_mm": pa,
            "point_b_mm": pb,
            "measurement_source": "analytical_point_to_point",
        }

    inf1_key = str(inferred_one or "none").strip().lower()
    inf2_key = str(inferred_two or "none").strip().lower()
    if inf1_key not in _INFERRED_TYPE_MAP:
        raise ValueError(f"Unsupported inferred_one '{inferred_one}'. Expected: none, line, point.")
    if inf2_key not in _INFERRED_TYPE_MAP:
        raise ValueError(f"Unsupported inferred_two '{inferred_two}'. Expected: none, line, point.")

    ent_a, meta_a = _resolve_measure_entity(
        doc,
        entity=entity_one,
        face_spec=face_spec_a,
        edge_spec=edge_spec_a,
        plane=plane_a,
        point_mm=point_a_mm,
        app=app,
    )
    ent_b, meta_b = _resolve_measure_entity(
        doc,
        entity=entity_two,
        face_spec=face_spec_b,
        edge_spec=edge_spec_b,
        plane=plane_b,
        point_mm=point_b_mm,
        app=app,
    )

    measure_tools = getattr(app, "MeasureTools", None) if app is not None else None
    if measure_tools is not None and ent_a is not None and ent_b is not None:
        raw_cm = float(
            measure_tools.GetMinimumDistance(
                ent_a,
                ent_b,
                _INFERRED_TYPE_MAP[inf1_key],
                _INFERRED_TYPE_MAP[inf2_key],
            )
        )
        return {
            "ok": True,
            "units": "mm",
            "distance_mm": _round(cm_to_mm(raw_cm), 6),
            "distance_cm": _round(raw_cm, 6),
            "entity_a": meta_a,
            "entity_b": meta_b,
            "measurement_source": "MeasureTools.GetMinimumDistance",
        }

    fallback = _analytical_distance_mm(meta_a, meta_b)
    if fallback is not None:
        return {
            "ok": True,
            "units": "mm",
            "distance_mm": _round(fallback, 6),
            "entity_a": meta_a,
            "entity_b": meta_b,
            "measurement_source": "analytical_brep_fallback",
        }

    raise RuntimeError(
        "Unable to measure distance: MeasureTools is unavailable and analytical fallback "
        "lacked coordinates for the resolved entities."
    )


def measure_angle(
    app: Any = None,
    doc: Any = None,
    *,
    vector_a: Sequence[float] | None = None,
    vector_b: Sequence[float] | None = None,
    entity_one: Any = None,
    entity_two: Any = None,
    entity_three: Any = None,
    face_spec_a: Mapping[str, Any] | None = None,
    face_spec_b: Mapping[str, Any] | None = None,
    edge_spec_a: Mapping[str, Any] | None = None,
    edge_spec_b: Mapping[str, Any] | None = None,
    plane_a: str | int | None = None,
    plane_b: str | int | None = None,
) -> dict[str, Any]:
    """Measure angle in degrees (and radians) between vectors or B-Rep/WorkPlane entities."""
    if vector_a is not None and vector_b is not None:
        ua = _unit_vec(_require_vec3("vector_a", vector_a))
        ub = _unit_vec(_require_vec3("vector_b", vector_b))
        if ua is None or ub is None:
            raise ValueError("vector_a and vector_b must be non-zero vectors.")
        dot_val = max(-1.0, min(1.0, sum(ua[i] * ub[i] for i in range(3))))
        angle_rad = math.acos(dot_val)
        return {
            "ok": True,
            "units": "deg",
            "angle_deg": _round(rad_to_deg(angle_rad), 6),
            "angle_rad": _round(angle_rad, 6),
            "supplementary_deg": _round(180.0 - rad_to_deg(angle_rad), 6),
            "measurement_source": "analytical_vectors",
        }

    ent_a, meta_a = _resolve_measure_entity(
        doc, entity=entity_one, face_spec=face_spec_a, edge_spec=edge_spec_a, plane=plane_a, app=app
    )
    ent_b, meta_b = _resolve_measure_entity(
        doc, entity=entity_two, face_spec=face_spec_b, edge_spec=edge_spec_b, plane=plane_b, app=app
    )

    measure_tools = getattr(app, "MeasureTools", None) if app is not None else None
    if measure_tools is not None and ent_a is not None and ent_b is not None:
        if entity_three is not None:
            angle_rad = float(measure_tools.GetAngle(ent_a, ent_b, entity_three))
        else:
            angle_rad = float(measure_tools.GetAngle(ent_a, ent_b))
        deg_val = rad_to_deg(angle_rad)
        return {
            "ok": True,
            "units": "deg",
            "angle_deg": _round(deg_val, 6),
            "angle_rad": _round(angle_rad, 6),
            "entity_a": meta_a,
            "entity_b": meta_b,
            "measurement_source": "MeasureTools.GetAngle",
        }

    # Analytical fallback from face normals / edge directions
    da = meta_a.get("descriptor") or {}
    db = meta_b.get("descriptor") or {}
    va = da.get("normal") or da.get("direction") or da.get("axis")
    vb = db.get("normal") or db.get("direction") or db.get("axis")
    if va is not None and vb is not None:
        ua = _unit_vec(va)
        ub = _unit_vec(vb)
        if ua is not None and ub is not None:
            dot_val = max(-1.0, min(1.0, sum(ua[i] * ub[i] for i in range(3))))
            angle_rad = math.acos(dot_val)
            deg_val = rad_to_deg(angle_rad)
            return {
                "ok": True,
                "units": "deg",
                "angle_deg": _round(deg_val, 6),
                "angle_rad": _round(angle_rad, 6),
                "entity_a": meta_a,
                "entity_b": meta_b,
                "measurement_source": "analytical_brep_fallback",
            }

    raise RuntimeError(
        "Unable to measure angle: MeasureTools is unavailable and resolved entities lacked direction/normal vectors."
    )


# ---------------------------------------------------------------------------
# 6. Assembly Interference Check (1-to-1 parity with sw_measure.inspect_interference)
# ---------------------------------------------------------------------------


def inspect_interference(
    asm_doc: Any,
    *,
    app: Any = None,
    occurrence_names: Sequence[str] | None = None,
    include_volume: bool = True,
) -> dict[str, Any]:
    """Run interference analysis on an Autodesk Inventor AssemblyDocument.

    Uses ``AssemblyComponentDefinition.AnalyzeInterference(Set1[, Set2])``.
    Converts interference volumes from ``cm^3`` to ``mm^3`` and centroids from ``cm`` to ``mm``.
    Always sets ``manual_review_required=True`` matching ``sw_measure.py`` governance.
    """
    result: dict[str, Any] = {
        "status": "blocked",
        "interference_count": None,
        "items": [],
        "severity": None,
        "max_volume_mm3": None,
        "manual_review_required": True,
        "errors": [],
    }

    doc_type = int(getattr(asm_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        result["errors"].append(
            f"Interference analysis requires an AssemblyDocument (.iam); got {document_type_name(doc_type)} ({doc_type})."
        )
        return result

    comp_def = getattr(asm_doc, "ComponentDefinition", None)
    if comp_def is None:
        result["errors"].append("AssemblyDocument does not expose ComponentDefinition.")
        return result

    resolved_app = app or getattr(asm_doc, "Parent", None) or getattr(comp_def, "Application", None)
    transient_objects = getattr(resolved_app, "TransientObjects", None) if resolved_app is not None else None
    if transient_objects is None:
        result["errors"].append("Application.TransientObjects is required to build occurrence ObjectCollection.")
        return result

    occurrences = getattr(comp_def, "Occurrences", None)
    if occurrences is None:
        result["errors"].append("AssemblyComponentDefinition does not expose Occurrences.")
        return result

    try:
        filter_set = {str(n).strip().lower() for n in (occurrence_names or []) if str(n).strip()}
        occ_col = transient_objects.CreateObjectCollection()
        included_count = 0
        for _idx, occ in iter_com_collection(occurrences):
            if bool(getattr(occ, "Suppressed", False)):
                continue
            occ_name = str(getattr(occ, "Name", "") or "")
            if filter_set and occ_name.lower() not in filter_set:
                continue
            occ_col.Add(occ)
            included_count += 1

        if included_count < 2:
            result["status"] = "pass"
            result["interference_count"] = 0
            result["severity"] = "none"
            return result

        raw_results = comp_def.AnalyzeInterference(occ_col)
        items: list[dict[str, Any]] = []
        volumes: list[float] = []

        if raw_results is not None:
            for idx, item in iter_com_collection(raw_results):
                entry: dict[str, Any] = {"index": idx}
                if include_volume:
                    raw_vol_cm3 = float(getattr(item, "Volume", 0.0))
                    if not math.isfinite(raw_vol_cm3) or raw_vol_cm3 < 0.0:
                        raise RuntimeError(f"Invalid interference volume: {raw_vol_cm3}")
                    vol_mm3 = _round(raw_vol_cm3 * _CM3_TO_MM3, 6) or 0.0
                    entry["volume_mm3"] = vol_mm3
                    entry["volume_cm3"] = _round(raw_vol_cm3, 6)
                    volumes.append(vol_mm3)

                entry["centroid_mm"] = _point_to_mm(getattr(item, "Centroid", None))
                occ1 = getattr(item, "OccurrenceOne", None)
                occ2 = getattr(item, "OccurrenceTwo", None)
                entry["components"] = [
                    {"name": str(getattr(occ1, "Name", "") or "")},
                    {"name": str(getattr(occ2, "Name", "") or "")},
                ]
                items.append(entry)

        count = len(items)
        if count == 0:
            severity = "none"
        elif volumes and max(volumes) < 1.0:
            severity = "negligible"
        elif volumes and max(volumes) < 100.0:
            severity = "minor"
        else:
            severity = "major"

        result["status"] = "pass" if count == 0 else "warn"
        result["interference_count"] = count
        result["items"] = items
        result["severity"] = severity
        result["max_volume_mm3"] = _round(max(volumes), 6) if volumes else None
        return result
    except Exception as exc:
        result["errors"].append(f"Failed to compute or read assembly interferences: {exc}")
        return result


# ---------------------------------------------------------------------------
# 7. Nominal Fit Screening (1-to-1 parity with sw_measure.check_tolerance_fit)
# ---------------------------------------------------------------------------


def check_tolerance_fit(
    shaft_mm: float,
    hole_mm: float,
    nominal_mm: float | None = None,
    fit: str = "clearance",
) -> dict[str, Any]:
    """Compute nominal clearance/interference between a shaft and hole (mm).

    Preserves exact ``sw_measure.check_tolerance_fit`` behavior with ISO 286 / TCVN 2244 note.
    """
    nominal = float(nominal_mm if nominal_mm is not None else hole_mm)
    clearance = float(hole_mm) - float(shaft_mm)

    if fit == "clearance":
        expected = clearance > 0
        verdict = "Clearance fit" if expected else "Not a clearance fit: hole is not larger than shaft"
    elif fit == "interference":
        expected = clearance < 0
        verdict = "Interference fit" if expected else "Not an interference fit: hole is not smaller than shaft"
    else:
        expected = True
        verdict = "Transition fit"

    return {
        "nominal_mm": _round(nominal, 6),
        "hole_mm": _round(float(hole_mm), 6),
        "shaft_mm": _round(float(shaft_mm), 6),
        "clearance_mm": _round(clearance, 6),
        "fit_requested": fit,
        "fit_satisfied": bool(expected),
        "verdict": verdict,
        "caveat": (
            "Nominal dimensions exclude tolerances; real fits must follow ISO 286 / TCVN 2244 "
            "tables (e.g. H7/g6) and tolerance stack-up analysis."
        ),
    }


# ---------------------------------------------------------------------------
# 8. Cross-Section Area & Principal Moments of Inertia (Headless VBA Port)
# ---------------------------------------------------------------------------


def _read_principal_moments_cm4(region_props: Any) -> list[float]:
    """Read PrincipalMomentsOfInertia (Ix, Iy, Iz) in cm^4 from Inventor RegionProperties."""
    raw = getattr(region_props, "PrincipalMomentsOfInertia", None)
    if raw is not None and not callable(raw) and isinstance(raw, (list, tuple)) and len(raw) >= 3:
        vals = [float(raw[0]), float(raw[1]), float(raw[2])]
        if all(math.isfinite(v) for v in vals):
            return vals

    vals = _call_out_doubles(region_props, "PrincipalMomentsOfInertia", 3)
    if vals is not None and len(vals) >= 3:
        return vals[:3]

    raise RuntimeError("Failed to read RegionProperties.PrincipalMomentsOfInertia from sketch profile.")


def measure_section_properties(
    app: Any,
    doc: Any,
    *,
    face_spec: Mapping[str, Any] | None = None,
    face: Any = None,
    write_custom_properties: bool = False,
) -> dict[str, Any]:
    """Measure cross-section area and principal moments of inertia on a planar B-Rep face.

    Headless port of ``find area moment of inertia.txt`` (no ``CommandManager.Pick``,
    no ``MsgBox``, no ``AppUndoCmd``):
    1. Resolves a single planar face via ``face`` or ``face_spec``.
    2. Creates a temporary ``PlanarSketch`` on that face (with ``UseFaceEdges=True`` or
       projected face edges), calls ``Profiles.AddForSolid()``, and reads
       ``RegionProperties.Area`` (``cm^2`` & ``mm^2``) plus ``PrincipalMomentsOfInertia``
       (``Ix``, ``Iy``, ``Iz`` in ``cm^4`` & ``mm^4``).
    3. Unconditionally cleans up the temporary sketch and aborts its measurement transaction
       inside ``finally`` so zero orphan sketches remain.
    4. AFTER cleanup, when ``write_custom_properties=True``, writes ``Section_Ix`` and
       ``Section_Iy`` (formatted ``"<val:.3f> cm^4"``) to ``Inventor User Defined Properties``
       via ``inv_document_data.set_custom_properties``.
    """
    part_doc, comp_def = get_active_part_document(app, doc=doc)

    target_face: Any = None
    face_meta: dict[str, Any] = {}
    if face is not None:
        target_face = face
        raw_surface_type = getattr(target_face, "SurfaceType", None)
        if raw_surface_type is not None and int(raw_surface_type) != int(SurfaceTypeEnum.kPlaneSurface):
            raise ValueError(
                f"Section properties require a planar B-Rep face; got SurfaceType={raw_surface_type}."
            )
        try:
            desc = describe_face(target_face)
            face_meta = {
                "source": "direct_face",
                "descriptor": {k: v for k, v in desc.items() if k not in {"face", "body"}},
            }
        except Exception:
            face_meta = {"source": "direct_face"}
    elif face_spec is not None:
        spec = dict(face_spec)
        spec.setdefault("surface_type", "plane")
        descriptors, _errs = iter_model_faces(part_doc)
        matched, _rej = filter_faces(descriptors, **spec)
        if not matched:
            raise LookupError(f"No planar B-Rep face matched face_spec={spec!r}.")
        if len(matched) > 1:
            raise ValueError(
                f"Ambiguous face_spec={spec!r}: matched {len(matched)} planar faces. "
                "Narrow normal/target_x/y/z_mm/area filters to select exactly one face."
            )
        first = matched[0]
        target_face = first["face"]
        face_meta = {
            "source": "face_spec",
            "descriptor": {k: v for k, v in first.items() if k not in {"face", "body"}},
        }
    else:
        raise ValueError("Specify either 'face' or 'face_spec' to resolve a planar face.")

    sketches_col = getattr(comp_def, "Sketches", None)
    if sketches_col is None:
        raise RuntimeError("PartComponentDefinition does not expose Sketches collection.")

    txn_mgr = getattr(app, "TransactionManager", None) if app is not None else None
    txn: Any = None
    temp_sketch: Any = None
    temp_sketch_deleted = False
    transaction_aborted = False
    used_face_edges = False
    projected_edge_count = 0

    try:
        if txn_mgr is not None:
            txn = txn_mgr.StartTransaction(part_doc, "Measure Section Properties (Temp)")

        try:
            temp_sketch = sketches_col.Add(target_face, True)
            used_face_edges = True
        except TypeError:
            temp_sketch = sketches_col.Add(target_face)
            used_face_edges = False

        if not used_face_edges:
            project_fn = getattr(temp_sketch, "AddByProjectingEntity", None)
            face_edges = getattr(target_face, "Edges", None)
            if callable(project_fn) and face_edges is not None:
                for _e_idx, edge in iter_com_collection(face_edges):
                    project_fn(edge)
                    projected_edge_count += 1

        profiles = getattr(temp_sketch, "Profiles", None)
        if profiles is None:
            raise RuntimeError("Temporary PlanarSketch does not expose Profiles collection.")

        profile = profiles.AddForSolid()
        region = getattr(profile, "RegionProperties", None)
        if region is None:
            raise RuntimeError("Sketch Profile does not expose RegionProperties.")

        area_cm2 = float(getattr(region, "Area"))
        if not math.isfinite(area_cm2) or area_cm2 < 0.0:
            raise RuntimeError(f"Invalid cross-section Area returned by RegionProperties: {area_cm2!r}")

        ix_cm4, iy_cm4, iz_cm4 = _read_principal_moments_cm4(region)
    finally:
        if temp_sketch is not None:
            delete_fn = getattr(temp_sketch, "Delete", None)
            if callable(delete_fn):
                try:
                    delete_fn()
                    temp_sketch_deleted = True
                except Exception:
                    pass
        if txn is not None:
            try:
                txn.Abort()
                transaction_aborted = True
            except Exception:
                pass

    area_mm2 = area_cm2 * _CM2_TO_MM2
    ix_mm4 = ix_cm4 * _CM4_TO_MM4
    iy_mm4 = iy_cm4 * _CM4_TO_MM4
    iz_mm4 = iz_cm4 * _CM4_TO_MM4

    custom_props_result: dict[str, Any] | None = None
    custom_props_written = False
    if write_custom_properties:
        try:
            from inv_document_data import set_custom_properties
        except ImportError:
            from .inv_document_data import set_custom_properties  # type: ignore[no-redef]

        custom_payload = {
            "Section_Ix": f"{ix_cm4:.3f} cm^4",
            "Section_Iy": f"{iy_cm4:.3f} cm^4",
        }
        custom_props_result = set_custom_properties(
            part_doc,
            custom_payload,
            app=app,
            property_set="Inventor User Defined Properties",
        )
        custom_props_written = bool(custom_props_result.get("ok"))

    overall_ok = (not write_custom_properties) or custom_props_written
    return {
        "ok": overall_ok,
        "status": "pass" if overall_ok else "warn",
        "document_name": str(getattr(part_doc, "DisplayName", "") or ""),
        "face": face_meta,
        "area_cm2": _round(area_cm2, 6),
        "area_mm2": _round(area_mm2, 6),
        "ix_cm4": _round(ix_cm4, 6),
        "iy_cm4": _round(iy_cm4, 6),
        "iz_cm4": _round(iz_cm4, 6),
        "ix_mm4": _round(ix_mm4, 6),
        "iy_mm4": _round(iy_mm4, 6),
        "iz_mm4": _round(iz_mm4, 6),
        "principal_moments_cm4": [_round(ix_cm4, 6), _round(iy_cm4, 6), _round(iz_cm4, 6)],
        "principal_moments_mm4": [_round(ix_mm4, 6), _round(iy_mm4, 6), _round(iz_mm4, 6)],
        "sketch_method": "use_face_edges" if used_face_edges else "projected_edges",
        "projected_edge_count": projected_edge_count,
        "cleanup": {
            "temp_sketch_deleted": temp_sketch_deleted,
            "transaction_aborted": transaction_aborted,
        },
        "write_custom_properties": bool(write_custom_properties),
        "custom_properties_written": custom_props_written,
        "custom_properties": custom_props_result,
    }


__all__ = [
    "check_tolerance_fit",
    "collect_bounding_box",
    "collect_mass_properties",
    "inspect_cylindrical_features",
    "inspect_holes",
    "inspect_interference",
    "measure_angle",
    "measure_distance",
    "measure_part",
    "measure_section_properties",
    "validate_hole_positions",
]
